"""VectorStore abstraction + SqliteVecStore implementation with RRF hybrid merge (Phase 5)."""

from __future__ import annotations

import math
import sqlite3
import struct
from abc import ABC, abstractmethod
from typing import Any, Callable, Dict, List, Optional


def pack_vector(vec: List[float]) -> bytes:
    return struct.pack(f"{len(vec)}f", *vec)


def unpack_vector(blob: bytes) -> List[float]:
    return list(struct.unpack(f"{len(blob) // 4}f", blob))


def cosine_similarity(a: List[float], b: List[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def reciprocal_rank_fusion(
    ranked_lists: List[List[Dict[str, Any]]],
    *,
    key_field: str = "item_id",
    k: int = 60,
    limit: int = 3,
) -> List[Dict[str, Any]]:
    """Merge multiple ranked result lists using Reciprocal Rank Fusion (BM25 + vector)."""
    scores: Dict[str, float] = {}
    items: Dict[str, Dict[str, Any]] = {}
    for rlist in ranked_lists:
        for rank, item in enumerate(rlist, start=1):
            key = str(item.get(key_field) or item.get("content", ""))
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
            if key not in items:
                items[key] = dict(item)
    merged = []
    for key, rrf_score in sorted(scores.items(), key=lambda p: p[1], reverse=True)[:limit]:
        entry = dict(items[key])
        entry["score"] = round(rrf_score, 5)
        merged.append(entry)
    return merged


class VectorStore(ABC):
    @abstractmethod
    def upsert(
        self,
        conn: sqlite3.Connection,
        item_type: str,
        item_id: str,
        source: str,
        content: str,
        vec: List[float],
        timestamp: str,
        meta: Optional[Dict[str, Any]] = None,
    ) -> None:
        pass

    @abstractmethod
    def search(
        self,
        conn: sqlite3.Connection,
        query_vec: List[float],
        k: int = 3,
        filters: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        pass

    @abstractmethod
    def delete(self, conn: sqlite3.Connection, item_id: str) -> None:
        pass


class SqliteVecStore(VectorStore):
    """Single-file SQLite + sqlite-vec vector store with host/type/model metadata."""

    def __init__(self, embedding_model: str = "nomic-embed-text"):
        self.embedding_model = embedding_model
        self.vec_loaded = False
        self.vec_dims: Optional[int] = None

    def load_extension(self, conn: sqlite3.Connection) -> bool:
        try:
            import sqlite_vec
            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            conn.enable_load_extension(False)
            self.vec_loaded = True
        except Exception:
            self.vec_loaded = False
        return self.vec_loaded

    def _ensure_vec_table(self, conn: sqlite3.Connection, dims: int) -> bool:
        if not self.vec_loaded:
            return False
        if self.vec_dims is not None and self.vec_dims != dims:
            return False
        try:
            conn.execute(
                f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_embeddings USING vec0(embedding float[{dims}])"
            )
            conn.execute(
                "INSERT OR REPLACE INTO vec_meta (key, value) VALUES ('dims', ?)",
                (str(dims),),
            )
            conn.execute(
                "INSERT OR REPLACE INTO vec_meta (key, value) VALUES ('embedding_model', ?)",
                (self.embedding_model,),
            )
            self.vec_dims = dims
            return True
        except Exception:
            return False

    def upsert(
        self,
        conn: sqlite3.Connection,
        item_type: str,
        item_id: str,
        source: str,
        content: str,
        vec: List[float],
        timestamp: str,
        meta: Optional[Dict[str, Any]] = None,
    ) -> None:
        m = meta or {}
        dims = len(vec)
        blob = pack_vector(vec)
        host = str(m.get("host", ""))
        content_hash = str(m.get("content_hash", ""))
        # Deduplicate by item_id
        conn.execute("DELETE FROM embeddings WHERE item_id = ?", (item_id,))
        cur = conn.execute(
            """
            INSERT INTO embeddings
            (item_type, item_id, source, content, vector_blob, dims, timestamp, host, embedding_model, content_hash)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (item_type, item_id, source, content, blob, dims, timestamp, host, self.embedding_model, content_hash),
        )
        rowid = cur.lastrowid
        if self._ensure_vec_table(conn, dims):
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO vec_embeddings (rowid, embedding) VALUES (?, ?)",
                    (rowid, blob),
                )
            except Exception:
                pass

    def _matches_filter(self, row: sqlite3.Row, filters: Optional[Dict[str, Any]]) -> bool:
        if not filters:
            return True
        if filters.get("host") and row["host"] and row["host"] != filters["host"]:
            return False
        if filters.get("host") and not row["host"]:
            return False
        if filters.get("item_type") and row["item_type"] != filters["item_type"]:
            return False
        return True

    def search(
        self,
        conn: sqlite3.Connection,
        query_vec: List[float],
        k: int = 3,
        filters: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        dims = len(query_vec)
        blob = pack_vector(query_vec)
        overfetch = max(k * 4, 12) if filters else k

        # 1. Preferred: sqlite-vec KNN
        if self.vec_loaded and self.vec_dims == dims:
            try:
                rows = conn.execute(
                    """
                    SELECT e.item_type, e.item_id, e.source, e.content, e.timestamp, e.host, v.distance
                    FROM vec_embeddings v
                    JOIN embeddings e ON e.id = v.rowid
                    WHERE v.embedding MATCH ? AND k = ?
                    ORDER BY v.distance ASC
                    """,
                    (blob, overfetch),
                ).fetchall()
                hits = []
                for r in rows:
                    if not self._matches_filter(r, filters):
                        continue
                    hits.append(
                        {
                            "item_type": r["item_type"],
                            "item_id": r["item_id"],
                            "source": r["source"],
                            "content": r["content"],
                            "timestamp": r["timestamp"],
                            "host": r["host"],
                            "score": round(1.0 / (1.0 + float(r["distance"])), 4),
                        }
                    )
                    if len(hits) >= k:
                        break
                if hits or not filters:
                    return hits
            except Exception:
                pass

        # 2. Pure-SQLite cosine fallback
        rows = conn.execute(
            "SELECT item_type, item_id, source, content, vector_blob, dims, timestamp, host FROM embeddings"
        ).fetchall()
        scored = []
        for r in rows:
            if r["dims"] != dims or not self._matches_filter(r, filters):
                continue
            sim = cosine_similarity(query_vec, unpack_vector(r["vector_blob"]))
            scored.append(
                (
                    sim,
                    {
                        "item_type": r["item_type"],
                        "item_id": r["item_id"],
                        "source": r["source"],
                        "content": r["content"],
                        "timestamp": r["timestamp"],
                        "host": r["host"],
                        "score": round(sim, 4),
                    },
                )
            )
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in scored[:k]]

    def delete(self, conn: sqlite3.Connection, item_id: str) -> None:
        rows = conn.execute("SELECT id FROM embeddings WHERE item_id = ?", (item_id,)).fetchall()
        conn.execute("DELETE FROM embeddings WHERE item_id = ?", (item_id,))
        if self.vec_loaded and self.vec_dims is not None:
            for r in rows:
                try:
                    conn.execute("DELETE FROM vec_embeddings WHERE rowid = ?", (r["id"],))
                except Exception:
                    pass

    def reindex(
        self,
        conn: sqlite3.Connection,
        embed_fn: Callable[[str], Optional[List[float]]],
        new_model: str,
    ) -> int:
        rows = conn.execute(
            "SELECT item_type, item_id, source, content, timestamp, host, content_hash FROM embeddings"
        ).fetchall()
        self.embedding_model = new_model
        self.vec_dims = None
        if self.vec_loaded:
            try:
                conn.execute("DROP TABLE IF EXISTS vec_embeddings")
            except Exception:
                pass
        conn.execute("DELETE FROM embeddings")
        count = 0
        for r in rows:
            vec = embed_fn(r["content"])
            if vec:
                self.upsert(
                    conn,
                    r["item_type"],
                    r["item_id"],
                    r["source"],
                    r["content"],
                    vec,
                    r["timestamp"],
                    {"host": r["host"], "content_hash": r["content_hash"]},
                )
                count += 1
        conn.commit()
        return count
