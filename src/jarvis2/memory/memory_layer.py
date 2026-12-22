"""SQLite + sqlite-vec MemoryLayer for Jarvis 2.0 (100% local)."""

from __future__ import annotations

import json
import math
import sqlite3
import struct
import threading
import time
import uuid
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from jarvis2.config import load_config, resolve_path

EmbedderFn = Callable[[str], List[float]]


def _pack_vector(vec: List[float]) -> bytes:
    return struct.pack(f"{len(vec)}f", *vec)


def _unpack_vector(blob: bytes) -> List[float]:
    count = len(blob) // 4
    return list(struct.unpack(f"{count}f", blob))


def _cosine_similarity(a: List[float], b: List[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class MemoryLayer:
    """
    Single local SQLite database supporting:
    - short-term conversation buffer & persisted interactions
    - exact-lookup preferences/patterns
    - task state & task action persistence
    - long-term memories & document chunks
    - filename index for SystemWorker
    - sqlite-vec vector search using local Ollama nomic-embed-text embeddings
    """

    def __init__(
        self,
        db_path: Optional[str | Path] = None,
        *,
        embedding_model: Optional[str] = None,
        ollama_host: Optional[str] = None,
        vector_search: Optional[bool] = None,
        embedder: Optional[EmbedderFn] = None,
    ):
        cfg = load_config()
        mem_cfg = cfg.get("memory", {})
        llm_cfg = cfg.get("llm", {})

        self.db_path = (
            Path(db_path).expanduser().resolve()
            if db_path is not None
            else resolve_path(mem_cfg.get("database", "logs/jarvis_memory.db"))
        )
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.embedding_model = embedding_model or mem_cfg.get("embedding_model", "nomic-embed-text")
        self.ollama_host = (ollama_host or llm_cfg.get("host", "http://127.0.0.1:11434")).rstrip("/")
        self.vector_search_enabled = (
            bool(mem_cfg.get("vector_search", True)) if vector_search is None else bool(vector_search)
        )
        self._embedder = embedder
        self._lock = threading.Lock()
        self.stm = deque(maxlen=50)
        self._sqlite_vec_loaded = False
        self._vec_dims: Optional[int] = None

        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        if self.vector_search_enabled:
            try:
                import sqlite_vec
                conn.enable_load_extension(True)
                sqlite_vec.load(conn)
                conn.enable_load_extension(False)
                self._sqlite_vec_loaded = True
            except Exception:
                self._sqlite_vec_loaded = False
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS interactions (
                        id TEXT PRIMARY KEY,
                        timestamp TEXT NOT NULL,
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        metadata_json TEXT NOT NULL DEFAULT '{}'
                    );

                    CREATE TABLE IF NOT EXISTS patterns (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL,
                        timestamp TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS tasks (
                        task_id TEXT PRIMARY KEY,
                        goal TEXT NOT NULL,
                        status TEXT NOT NULL,
                        completed_actions_json TEXT NOT NULL DEFAULT '[]',
                        last_observation TEXT,
                        failure_reason TEXT,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS task_actions (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        task_id TEXT NOT NULL,
                        action_name TEXT NOT NULL,
                        arguments_json TEXT NOT NULL DEFAULT '{}',
                        outcome TEXT NOT NULL,
                        duration_ms REAL,
                        error TEXT,
                        timestamp REAL NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS memories (
                        id TEXT PRIMARY KEY,
                        content TEXT NOT NULL,
                        source TEXT NOT NULL,
                        metadata_json TEXT NOT NULL DEFAULT '{}',
                        timestamp TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS document_chunks (
                        id TEXT PRIMARY KEY,
                        source_path TEXT NOT NULL,
                        chunk_index INTEGER NOT NULL,
                        content TEXT NOT NULL,
                        metadata_json TEXT NOT NULL DEFAULT '{}',
                        timestamp TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS filename_index (
                        path TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        directory TEXT NOT NULL,
                        size_bytes INTEGER NOT NULL,
                        mtime REAL NOT NULL,
                        updated_at REAL NOT NULL
                    );

                    CREATE INDEX IF NOT EXISTS idx_filename_name ON filename_index(name);

                    CREATE TABLE IF NOT EXISTS embeddings (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        item_type TEXT NOT NULL,
                        item_id TEXT NOT NULL,
                        source TEXT NOT NULL,
                        content TEXT NOT NULL,
                        vector_blob BLOB NOT NULL,
                        dims INTEGER NOT NULL,
                        timestamp TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS vec_meta (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );
                    """
                )
                row = conn.execute("SELECT value FROM vec_meta WHERE key = 'dims'").fetchone()
                if row:
                    self._vec_dims = int(row["value"])
                conn.commit()
            finally:
                conn.close()

    def _ensure_vec_table(self, conn: sqlite3.Connection, dims: int) -> bool:
        if not self._sqlite_vec_loaded:
            return False
        if self._vec_dims is not None and self._vec_dims != dims:
            return False
        try:
            conn.execute(
                f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_embeddings USING vec0(embedding float[{dims}])"
            )
            conn.execute(
                "INSERT OR REPLACE INTO vec_meta (key, value) VALUES ('dims', ?)",
                (str(dims),),
            )
            self._vec_dims = dims
            return True
        except Exception:
            return False

    def _embed_text(self, text: str) -> Optional[List[float]]:
        if not self.vector_search_enabled or not text.strip():
            return None
        if self._embedder is not None:
            vec = self._embedder(text)
            return [float(x) for x in vec] if vec else None
        try:
            import ollama
            client = ollama.Client(host=self.ollama_host, timeout=15.0)
            if hasattr(client, "embed"):
                res = client.embed(model=self.embedding_model, input=text)
                data = res.model_dump() if hasattr(res, "model_dump") else dict(res)
                embs = data.get("embeddings") or []
                return [float(x) for x in embs[0]] if embs else None
            res = client.embeddings(model=self.embedding_model, prompt=text)
            data = res.model_dump() if hasattr(res, "model_dump") else dict(res)
            emb = data.get("embedding") or []
            return [float(x) for x in emb] if emb else None
        except Exception:
            return None

    def _store_embedding(
        self,
        item_type: str,
        item_id: str,
        source: str,
        content: str,
        timestamp: str,
    ) -> bool:
        vec = self._embed_text(content)
        if not vec:
            return False
        dims = len(vec)
        blob = _pack_vector(vec)
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO embeddings (item_type, item_id, source, content, vector_blob, dims, timestamp)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (item_type, item_id, source, content, blob, dims, timestamp),
                )
                emb_rowid = cur.lastrowid
                if self._ensure_vec_table(conn, dims):
                    try:
                        conn.execute(
                            "INSERT OR REPLACE INTO vec_embeddings (rowid, embedding) VALUES (?, ?)",
                            (emb_rowid, blob),
                        )
                    except Exception:
                        pass
                conn.commit()
                return True
            finally:
                conn.close()

    # --- Interactions / STM ---

    def add_to_stm(self, role: str, content: str, metadata: Optional[dict] = None) -> None:
        ts = datetime.now().isoformat()
        meta = metadata or {}
        entry = {"timestamp": ts, "role": role, "content": content, "metadata": meta}
        self.stm.append(entry)

        item_id = str(uuid.uuid4())
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO interactions (id, timestamp, role, content, metadata_json) VALUES (?, ?, ?, ?, ?)",
                    (item_id, ts, role, content, json.dumps(meta)),
                )
                conn.commit()
            finally:
                conn.close()

        self._store_embedding("interaction", item_id, f"chat:{role}", content, ts)

    def get_context(self, limit: int = 10) -> List[Dict[str, Any]]:
        if len(self.stm) >= limit:
            return list(self.stm)[-limit:]
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT timestamp, role, content, metadata_json FROM interactions ORDER BY rowid DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            finally:
                conn.close()
        result = [
            {
                "timestamp": r["timestamp"],
                "role": r["role"],
                "content": r["content"],
                "metadata": json.loads(r["metadata_json"] or "{}"),
            }
            for r in reversed(rows)
        ]
        return result

    # --- Patterns / Exact preferences ---

    def store_pattern(self, key: str, value: str) -> None:
        ts = datetime.now().isoformat()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO patterns (key, value, timestamp) VALUES (?, ?, ?)",
                    (key, value, ts),
                )
                conn.commit()
            finally:
                conn.close()

    def get_pattern(self, key: str) -> Optional[str]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT value FROM patterns WHERE key = ?", (key,)).fetchone()
                return row["value"] if row else None
            finally:
                conn.close()

    # --- Long-term memories & documents ---

    def add_memory(
        self,
        content: str,
        source: str = "note",
        metadata: Optional[dict] = None,
    ) -> str:
        mem_id = str(uuid.uuid4())
        ts = datetime.now().isoformat()
        meta = metadata or {}
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO memories (id, content, source, metadata_json, timestamp) VALUES (?, ?, ?, ?, ?)",
                    (mem_id, content, source, json.dumps(meta), ts),
                )
                conn.commit()
            finally:
                conn.close()
        self._store_embedding("memory", mem_id, source, content, ts)
        return mem_id

    def index_document(
        self,
        source_path: str,
        text: str,
        chunk_size: int = 800,
        overlap: int = 100,
        metadata: Optional[dict] = None,
    ) -> int:
        ts = datetime.now().isoformat()
        meta = metadata or {}
        cleaned = text.strip()
        if not cleaned:
            return 0
        chunks: List[str] = []
        start = 0
        while start < len(cleaned):
            end = min(len(cleaned), start + chunk_size)
            chunks.append(cleaned[start:end])
            if end == len(cleaned):
                break
            start = max(end - overlap, start + 1)

        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM document_chunks WHERE source_path = ?", (source_path,))
                chunk_ids = []
                for idx, chunk in enumerate(chunks):
                    cid = str(uuid.uuid4())
                    conn.execute(
                        """
                        INSERT INTO document_chunks (id, source_path, chunk_index, content, metadata_json, timestamp)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (cid, source_path, idx, chunk, json.dumps(meta), ts),
                    )
                    chunk_ids.append((cid, chunk))
                conn.commit()
            finally:
                conn.close()

        for cid, chunk in chunk_ids:
            self._store_embedding("document_chunk", cid, source_path, chunk, ts)
        return len(chunks)

    def semantic_search_with_meta(self, query: str, n_results: int = 3) -> List[Dict[str, Any]]:
        """Retrieve relevant memories/chunks with source, timestamp, and similarity score."""
        q_vec = self._embed_text(query)
        if q_vec:
            q_blob = _pack_vector(q_vec)
            with self._lock:
                conn = self._connect()
                try:
                    # 1. Preferred path: sqlite-vec KNN query
                    if self._sqlite_vec_loaded and self._vec_dims == len(q_vec):
                        try:
                            rows = conn.execute(
                                """
                                SELECT e.item_type, e.item_id, e.source, e.content, e.timestamp, v.distance
                                FROM vec_embeddings v
                                JOIN embeddings e ON e.id = v.rowid
                                WHERE v.embedding MATCH ? AND k = ?
                                ORDER BY v.distance ASC
                                """,
                                (q_blob, n_results),
                            ).fetchall()
                            if rows:
                                return [
                                    {
                                        "item_type": r["item_type"],
                                        "item_id": r["item_id"],
                                        "source": r["source"],
                                        "content": r["content"],
                                        "timestamp": r["timestamp"],
                                        "score": round(1.0 / (1.0 + float(r["distance"])), 4),
                                    }
                                    for r in rows
                                ]
                        except Exception:
                            pass

                    # 2. Pure-SQLite cosine similarity fallback over stored embeddings
                    rows = conn.execute(
                        "SELECT item_type, item_id, source, content, vector_blob, dims, timestamp FROM embeddings"
                    ).fetchall()
                finally:
                    conn.close()

            scored: List[tuple[float, Dict[str, Any]]] = []
            for r in rows:
                if r["dims"] != len(q_vec):
                    continue
                vec = _unpack_vector(r["vector_blob"])
                sim = _cosine_similarity(q_vec, vec)
                scored.append(
                    (
                        sim,
                        {
                            "item_type": r["item_type"],
                            "item_id": r["item_id"],
                            "source": r["source"],
                            "content": r["content"],
                            "timestamp": r["timestamp"],
                            "score": round(sim, 4),
                        },
                    )
                )
            if scored:
                scored.sort(key=lambda pair: pair[0], reverse=True)
                return [item for _, item in scored[:n_results]]

        # 3. Keyword fallback when no embeddings are available offline
        terms = [t for t in query.lower().split() if len(t) > 2]
        if not terms:
            return []
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT 'memory' AS item_type, id AS item_id, source, content, timestamp FROM memories
                    UNION ALL
                    SELECT 'document_chunk', id, source_path, content, timestamp FROM document_chunks
                    UNION ALL
                    SELECT 'interaction', id, 'chat:' || role, content, timestamp FROM interactions
                    """
                ).fetchall()
            finally:
                conn.close()

        hits = []
        for r in rows:
            txt = r["content"].lower()
            score = sum(1 for t in terms if t in txt)
            if score > 0:
                hits.append(
                    (
                        score,
                        {
                            "item_type": r["item_type"],
                            "item_id": r["item_id"],
                            "source": r["source"],
                            "content": r["content"],
                            "timestamp": r["timestamp"],
                            "score": float(score),
                        },
                    )
                )
        hits.sort(key=lambda p: p[0], reverse=True)
        return [item for _, item in hits[:n_results]]

    def semantic_search(self, query: str, n_results: int = 3) -> List[str]:
        """Backwards-compatible wrapper returning content strings."""
        return [item["content"] for item in self.semantic_search_with_meta(query, n_results=n_results)]

    # --- Task state persistence ---

    def save_task(
        self,
        task_id: str,
        goal: str,
        status: str,
        completed_actions: Optional[List[Dict[str, Any]]] = None,
        last_observation: Optional[str] = None,
        failure_reason: Optional[str] = None,
    ) -> None:
        now = time.time()
        actions_json = json.dumps(completed_actions or [])
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT created_at FROM tasks WHERE task_id = ?", (task_id,)
                ).fetchone()
                created_at = existing["created_at"] if existing else now
                conn.execute(
                    """
                    INSERT OR REPLACE INTO tasks
                    (task_id, goal, status, completed_actions_json, last_observation, failure_reason, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        task_id,
                        goal,
                        status,
                        actions_json,
                        last_observation,
                        failure_reason,
                        created_at,
                        now,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def record_task_action(
        self,
        task_id: str,
        action_name: str,
        arguments: Dict[str, Any],
        outcome: str,
        duration_ms: Optional[float] = None,
        error: Optional[str] = None,
    ) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO task_actions
                    (task_id, action_name, arguments_json, outcome, duration_ms, error, timestamp)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (task_id, action_name, json.dumps(arguments), outcome, duration_ms, error, time.time()),
                )
                conn.commit()
            finally:
                conn.close()

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
                if not row:
                    return None
                return {
                    "task_id": row["task_id"],
                    "goal": row["goal"],
                    "status": row["status"],
                    "completed_actions": json.loads(row["completed_actions_json"] or "[]"),
                    "last_observation": row["last_observation"],
                    "failure_reason": row["failure_reason"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                }
            finally:
                conn.close()

    # --- Filename index for SystemWorker ---

    def upsert_filename_index(self, entries: List[Dict[str, Any]]) -> None:
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO filename_index (path, name, directory, size_bytes, mtime, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            e["path"],
                            e["name"].lower(),
                            e["directory"],
                            int(e.get("size_bytes", 0)),
                            float(e.get("mtime", 0.0)),
                            now,
                        )
                        for e in entries
                    ],
                )
                conn.commit()
            finally:
                conn.close()

    def search_filename_index(self, query: str, limit: int = 20) -> List[Dict[str, Any]]:
        q = f"%{query.lower()}%"
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT path, name, directory, size_bytes, mtime FROM filename_index WHERE name LIKE ? ORDER BY mtime DESC LIMIT ?",
                    (q, limit),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def delete_filename_index_entry(self, path: str) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM filename_index WHERE path = ?", (path,))
                conn.commit()
            finally:
                conn.close()
