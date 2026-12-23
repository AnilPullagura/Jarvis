"""SQLite + sqlite-vec + FTS5 Hybrid MemoryLayer for Jarvis 2.0 (Phase 5)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from jarvis2.config import load_config, resolve_path
from jarvis2.memory.vector_store import SqliteVecStore, VectorStore, reciprocal_rank_fusion

EmbedderFn = Callable[[str], List[float]]
MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def _content_hash(text: str) -> str:
    return hashlib.sha1((text or "").strip().encode("utf-8")).hexdigest()[:20]


class MemoryLayer:
    """
    Single local SQLite database with:
    - numbered idempotent SQL migrations
    - hierarchical task_nodes & write-ahead action_journal
    - courses / lessons state (plain SQL, never vectorized)
    - episodes & reusable site playbooks (promotion & decay)
    - FTS5 (BM25) + sqlite-vec hybrid retrieval via RRF
    - filename index for SystemWorker
    """

    def __init__(
        self,
        db_path: Optional[str | Path] = None,
        *,
        embedding_model: Optional[str] = None,
        ollama_host: Optional[str] = None,
        vector_search: Optional[bool] = None,
        hybrid: Optional[bool] = None,
        embedder: Optional[EmbedderFn] = None,
        vector_store: Optional[VectorStore] = None,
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
        self.hybrid_enabled = bool(mem_cfg.get("hybrid", True)) if hybrid is None else bool(hybrid)
        self._embedder = embedder
        self._lock = threading.Lock()
        self.stm = deque(maxlen=50)
        self._embed_sem = threading.Semaphore(1)
        self.vector_store: SqliteVecStore = (
            vector_store if isinstance(vector_store, SqliteVecStore) else SqliteVecStore(self.embedding_model)
        )
        self._sqlite_vec_loaded = False

        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        if self.vector_search_enabled:
            self._sqlite_vec_loaded = self.vector_store.load_extension(conn)
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS schema_version (
                        version TEXT PRIMARY KEY,
                        applied_at REAL NOT NULL
                    );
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
                        host TEXT NOT NULL DEFAULT '',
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
                        timestamp TEXT NOT NULL,
                        host TEXT NOT NULL DEFAULT '',
                        embedding_model TEXT NOT NULL DEFAULT '',
                        content_hash TEXT NOT NULL DEFAULT ''
                    );
                    CREATE TABLE IF NOT EXISTS vec_meta (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );
                    """
                )
                # Ensure newer columns exist on pre-existing DBs
                self._ensure_column(conn, "embeddings", "host", "TEXT NOT NULL DEFAULT ''")
                self._ensure_column(conn, "embeddings", "embedding_model", "TEXT NOT NULL DEFAULT ''")
                self._ensure_column(conn, "embeddings", "content_hash", "TEXT NOT NULL DEFAULT ''")
                self._ensure_column(conn, "memories", "host", "TEXT NOT NULL DEFAULT ''")

                # Apply numbered SQL migrations idempotently
                if MIGRATIONS_DIR.exists():
                    for sql_file in sorted(MIGRATIONS_DIR.glob("*.sql")):
                        ver = sql_file.name
                        already = conn.execute(
                            "SELECT 1 FROM schema_version WHERE version = ?", (ver,)
                        ).fetchone()
                        if not already:
                            conn.executescript(sql_file.read_text(encoding="utf-8"))
                            conn.execute(
                                "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)",
                                (ver, time.time()),
                            )

                row = conn.execute("SELECT value FROM vec_meta WHERE key = 'dims'").fetchone()
                if row:
                    self.vector_store.vec_dims = int(row["value"])
                conn.commit()
            finally:
                conn.close()

    def _ensure_column(self, conn: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
        cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if col not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")

    def _embed_text(self, text: str, *, is_query: bool = False) -> Optional[List[float]]:
        if not self.vector_search_enabled or not text.strip():
            return None
        # Add nomic-embed-text task prefix when using the real Ollama embedder
        with self._embed_sem:
            if self._embedder is not None:
                vec = self._embedder(text)
                return [float(x) for x in vec] if vec else None
            prefixed = f"search_query: {text}" if is_query else f"search_document: {text}"
            try:
                import ollama
                client = ollama.Client(host=self.ollama_host, timeout=15.0)
                if hasattr(client, "embed"):
                    res = client.embed(model=self.embedding_model, input=prefixed)
                    data = res.model_dump() if hasattr(res, "model_dump") else dict(res)
                    embs = data.get("embeddings") or []
                    return [float(x) for x in embs[0]] if embs else None
                res = client.embeddings(model=self.embedding_model, prompt=prefixed)
                data = res.model_dump() if hasattr(res, "model_dump") else dict(res)
                emb = data.get("embedding") or []
                return [float(x) for x in emb] if emb else None
            except Exception:
                return None

    def _index_fts(
        self,
        conn: sqlite3.Connection,
        item_id: str,
        content: str,
        source: str,
        item_type: str,
        host: str = "",
    ) -> None:
        try:
            conn.execute("DELETE FROM memory_fts WHERE item_id = ?", (item_id,))
            conn.execute(
                "INSERT INTO memory_fts (item_id, content, source, item_type, host) VALUES (?, ?, ?, ?, ?)",
                (item_id, content, source, item_type, host),
            )
        except Exception:
            pass

    def _store_embedding(
        self,
        item_type: str,
        item_id: str,
        source: str,
        content: str,
        timestamp: str,
        host: str = "",
    ) -> bool:
        c_hash = _content_hash(content)
        with self._lock:
            conn = self._connect()
            try:
                self._index_fts(conn, item_id, content, source, item_type, host=host)
                conn.commit()
            finally:
                conn.close()

        vec = self._embed_text(content, is_query=False)
        if not vec:
            return False
        with self._lock:
            conn = self._connect()
            try:
                self.vector_store.upsert(
                    conn, item_type, item_id, source, content, vec, timestamp,
                    meta={"host": host, "content_hash": c_hash},
                )
                conn.commit()
                return True
            finally:
                conn.close()

    def reindex(self, new_model: Optional[str] = None) -> int:
        """Re-embed all stored vectors when changing embedding model (Phase 5.1)."""
        target_model = new_model or self.embedding_model
        self.embedding_model = target_model
        with self._lock:
            conn = self._connect()
            try:
                return self.vector_store.reindex(conn, lambda t: self._embed_text(t, is_query=False), target_model)
            finally:
                conn.close()

    def checkpoint_and_vacuum(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                conn.execute("VACUUM;")
                conn.commit()
            finally:
                conn.close()

    # --- Interactions / STM ---

    def add_to_stm(self, role: str, content: str, metadata: Optional[dict] = None) -> None:
        ts = datetime.now().isoformat()
        meta = metadata or {}
        self.stm.append({"timestamp": ts, "role": role, "content": content, "metadata": meta})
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
        self._store_embedding("interaction", item_id, f"chat:{role}", content, ts, host=str(meta.get("host", "")))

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
        return [
            {"timestamp": r["timestamp"], "role": r["role"], "content": r["content"], "metadata": json.loads(r["metadata_json"] or "{}")}
            for r in reversed(rows)
        ]

    # --- Patterns ---

    def store_pattern(self, key: str, value: str) -> None:
        ts = datetime.now().isoformat()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("INSERT OR REPLACE INTO patterns (key, value, timestamp) VALUES (?, ?, ?)", (key, value, ts))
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

    # --- Memories & Documents ---

    def add_memory(
        self,
        content: str,
        source: str = "note",
        metadata: Optional[dict] = None,
        host: str = "",
    ) -> str:
        mem_id = str(uuid.uuid4())
        ts = datetime.now().isoformat()
        meta = metadata or {}
        eff_host = host or str(meta.get("host", ""))
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO memories (id, content, source, host, metadata_json, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
                    (mem_id, content, source, eff_host, json.dumps(meta), ts),
                )
                conn.commit()
            finally:
                conn.close()
        self._store_embedding("memory", mem_id, source, content, ts, host=eff_host)
        return mem_id

    def index_document(
        self,
        source_path: str,
        text: str,
        chunk_size: int = 800,
        overlap: int = 100,
        metadata: Optional[dict] = None,
        host: str = "",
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
                        "INSERT INTO document_chunks (id, source_path, chunk_index, content, metadata_json, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
                        (cid, source_path, idx, chunk, json.dumps(meta), ts),
                    )
                    chunk_ids.append((cid, chunk))
                conn.commit()
            finally:
                conn.close()

        for cid, chunk in chunk_ids:
            self._store_embedding("document_chunk", cid, source_path, chunk, ts, host=host)
        return len(chunks)

    def _fts_search(self, conn: sqlite3.Connection, query: str, limit: int, host: Optional[str] = None) -> List[Dict[str, Any]]:
        tokens = [t for t in query.replace('"', " ").split() if len(t) > 1]
        if not tokens:
            return []
        fts_query = " OR ".join(f'"{t}"' for t in tokens[:8])
        try:
            if host:
                rows = conn.execute(
                    "SELECT item_id, content, source, item_type, host, bm25(memory_fts) AS rank FROM memory_fts WHERE memory_fts MATCH ? AND host = ? ORDER BY rank LIMIT ?",
                    (fts_query, host, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT item_id, content, source, item_type, host, bm25(memory_fts) AS rank FROM memory_fts WHERE memory_fts MATCH ? ORDER BY rank LIMIT ?",
                    (fts_query, limit),
                ).fetchall()
            return [
                {
                    "item_type": r["item_type"],
                    "item_id": r["item_id"],
                    "source": r["source"],
                    "content": r["content"],
                    "host": r["host"],
                    "timestamp": "",
                    "score": round(1.0 / (1.0 + abs(float(r["rank"] or 0.0))), 4),
                }
                for r in rows
            ]
        except Exception:
            return []

    def semantic_search_with_meta(
        self,
        query: str,
        n_results: int = 3,
        *,
        host: Optional[str] = None,
        item_type: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Hybrid search: sqlite-vec KNN + FTS5 BM25 merged with Reciprocal Rank Fusion."""
        filters: Dict[str, Any] = {}
        if host:
            filters["host"] = host
        if item_type:
            filters["item_type"] = item_type

        vec_hits: List[Dict[str, Any]] = []
        fts_hits: List[Dict[str, Any]] = []

        q_vec = self._embed_text(query, is_query=True)
        with self._lock:
            conn = self._connect()
            try:
                if q_vec:
                    vec_hits = self.vector_store.search(conn, q_vec, k=max(n_results * 2, 6), filters=filters or None)
                if self.hybrid_enabled:
                    fts_hits = self._fts_search(conn, query, limit=max(n_results * 2, 6), host=host)
            finally:
                conn.close()

        # Enrich FTS hits with timestamps from embeddings/memories when missing
        if vec_hits and fts_hits:
            return reciprocal_rank_fusion([vec_hits, fts_hits], limit=n_results)
        if vec_hits:
            return vec_hits[:n_results]
        if fts_hits:
            return fts_hits[:n_results]
        return []

    def semantic_search(self, query: str, n_results: int = 3, *, host: Optional[str] = None) -> List[str]:
        return [item["content"] for item in self.semantic_search_with_meta(query, n_results=n_results, host=host)]

    # --- Tasks & Hierarchical task_nodes ---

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
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute("SELECT created_at FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
                created_at = existing["created_at"] if existing else now
                conn.execute(
                    """
                    INSERT OR REPLACE INTO tasks
                    (task_id, goal, status, completed_actions_json, last_observation, failure_reason, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (task_id, goal, status, json.dumps(completed_actions or []), last_observation, failure_reason, created_at, now),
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
                    "INSERT INTO task_actions (task_id, action_name, arguments_json, outcome, duration_ms, error, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?)",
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

    def list_resumable_tasks(self) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM tasks WHERE status IN ('running', 'paused', 'waiting_user', 'waiting_confirmation') ORDER BY updated_at DESC"
                ).fetchall()
                return [
                    {
                        "task_id": r["task_id"],
                        "goal": r["goal"],
                        "status": r["status"],
                        "last_observation": r["last_observation"],
                        "updated_at": r["updated_at"],
                    }
                    for r in rows
                ]
            finally:
                conn.close()

    def save_task_node(self, node: Dict[str, Any]) -> None:
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute("SELECT created_at FROM task_nodes WHERE id = ?", (node["id"],)).fetchone()
                created_at = existing["created_at"] if existing else now
                conn.execute(
                    """
                    INSERT OR REPLACE INTO task_nodes
                    (id, root_task_id, parent_id, ordinal, kind, title, success_criteria, allowed_tools, status, attempts, max_attempts, step_budget, checkpoint, blocker, result, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        node["id"],
                        node["root_task_id"],
                        node.get("parent_id"),
                        int(node.get("ordinal", 0)),
                        node.get("kind", "subtask"),
                        node["title"],
                        json.dumps(node.get("success_criteria") or []),
                        json.dumps(node.get("allowed_tools") or []),
                        node.get("status", "pending"),
                        int(node.get("attempts", 0)),
                        int(node.get("max_attempts", 3)),
                        int(node.get("step_budget", 20)),
                        json.dumps(node.get("checkpoint")) if node.get("checkpoint") is not None else None,
                        json.dumps(node.get("blocker")) if node.get("blocker") is not None else None,
                        node.get("result"),
                        created_at,
                        now,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def get_task_nodes(self, root_task_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM task_nodes WHERE root_task_id = ? ORDER BY ordinal ASC, created_at ASC",
                    (root_task_id,),
                ).fetchall()
                return [
                    {
                        "id": r["id"],
                        "root_task_id": r["root_task_id"],
                        "parent_id": r["parent_id"],
                        "ordinal": r["ordinal"],
                        "kind": r["kind"],
                        "title": r["title"],
                        "success_criteria": json.loads(r["success_criteria"] or "[]"),
                        "allowed_tools": json.loads(r["allowed_tools"] or "[]"),
                        "status": r["status"],
                        "attempts": r["attempts"],
                        "max_attempts": r["max_attempts"],
                        "step_budget": r["step_budget"],
                        "checkpoint": json.loads(r["checkpoint"]) if r["checkpoint"] else None,
                        "blocker": json.loads(r["blocker"]) if r["blocker"] else None,
                        "result": r["result"],
                    }
                    for r in rows
                ]
            finally:
                conn.close()

    # --- Write-ahead Action Journal (G20) ---

    def journal_intent(
        self,
        node_id: str,
        root_task_id: str,
        tool: str,
        args: Dict[str, Any],
        idempotency_key: str = "",
    ) -> str:
        jid = str(uuid.uuid4())
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO action_journal (id, node_id, root_task_id, tool, args_json, idempotency_key, state, result_json, ts) VALUES (?, ?, ?, ?, ?, ?, 'intent', NULL, ?)",
                    (jid, node_id, root_task_id, tool, json.dumps(args), idempotency_key, time.time()),
                )
                conn.commit()
            finally:
                conn.close()
        return jid

    def journal_complete(self, journal_id: str, state: str, result: Optional[Dict[str, Any]] = None) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE action_journal SET state = ?, result_json = ? WHERE id = ?",
                    (state, json.dumps(result) if result is not None else None, journal_id),
                )
                conn.commit()
            finally:
                conn.close()

    def get_journal_entries(self, node_id: str, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM action_journal WHERE node_id = ? ORDER BY ts DESC LIMIT ?",
                    (node_id, limit),
                ).fetchall()
                return [dict(r) for r in reversed(rows)]
            finally:
                conn.close()

    def get_unreconciled_intents(self, root_task_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM action_journal WHERE root_task_id = ? AND state = 'intent' ORDER BY ts ASC",
                    (root_task_id,),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    # --- Courses & Lessons ---

    def save_course(self, course: Dict[str, Any]) -> None:
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute("SELECT created_at FROM courses WHERE id = ?", (course["id"],)).fetchone()
                created_at = existing["created_at"] if existing else now
                conn.execute(
                    """
                    INSERT OR REPLACE INTO courses
                    (id, root_task_id, url, title, host, policy, status, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        course["id"],
                        course.get("root_task_id"),
                        course.get("url"),
                        course.get("title"),
                        course.get("host"),
                        json.dumps(course.get("policy") or {}),
                        course.get("status", "active"),
                        created_at,
                        now,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def save_lesson(self, lesson: Dict[str, Any]) -> None:
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO lessons
                    (id, course_id, ordinal, title, url, expected_duration_s, status, recording_path, recorded_duration_s, size_bytes, qa, attempts, last_error, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        lesson["id"],
                        lesson["course_id"],
                        int(lesson["ordinal"]),
                        lesson.get("title"),
                        lesson.get("url"),
                        lesson.get("expected_duration_s"),
                        lesson.get("status", "pending"),
                        lesson.get("recording_path"),
                        lesson.get("recorded_duration_s"),
                        lesson.get("size_bytes"),
                        json.dumps(lesson.get("qa")) if lesson.get("qa") is not None else None,
                        int(lesson.get("attempts", 0)),
                        lesson.get("last_error"),
                        now,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def get_course_lessons(self, course_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM lessons WHERE course_id = ? ORDER BY ordinal ASC",
                    (course_id,),
                ).fetchall()
                return [
                    {**dict(r), "qa": json.loads(r["qa"]) if r["qa"] else None}
                    for r in rows
                ]
            finally:
                conn.close()

    def get_course_by_url(self, url: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM courses WHERE url = ? ORDER BY updated_at DESC LIMIT 1", (url,)).fetchone()
                if not row:
                    return None
                return {**dict(row), "policy": json.loads(row["policy"] or "{}")}
            finally:
                conn.close()

    # --- Episodes & Playbooks ---

    def save_episode(
        self,
        root_task_id: str,
        host: str,
        goal: str,
        outcome: str,
        summary: str,
        lessons_learned: str = "",
    ) -> str:
        eid = str(uuid.uuid4())
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO episodes (id, root_task_id, host, goal, outcome, summary, lessons_learned, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (eid, root_task_id, host, goal, outcome, summary, lessons_learned, now),
                )
                conn.commit()
            finally:
                conn.close()
        self._store_embedding("episode", eid, f"episode:{host}", f"{goal} -> {outcome}: {summary}", datetime.now().isoformat(), host=host)
        return eid

    def save_or_promote_playbook(self, host: str, situation: str, steps: List[Dict[str, Any]]) -> str:
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT id, success_count FROM playbooks WHERE host = ? AND situation = ?",
                    (host, situation),
                ).fetchone()
                if existing:
                    pid = existing["id"]
                    conn.execute(
                        "UPDATE playbooks SET success_count = success_count + 1, steps = ?, last_used = ? WHERE id = ?",
                        (json.dumps(steps), now, pid),
                    )
                else:
                    pid = str(uuid.uuid4())
                    conn.execute(
                        "INSERT INTO playbooks (id, host, situation, steps, success_count, fail_count, last_used, created_at) VALUES (?, ?, ?, ?, 1, 0, ?, ?)",
                        (pid, host, situation, json.dumps(steps), now, now),
                    )
                conn.commit()
                return pid
            finally:
                conn.close()

    def record_playbook_outcome(self, playbook_id: str, success: bool) -> None:
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                col = "success_count" if success else "fail_count"
                conn.execute(f"UPDATE playbooks SET {col} = {col} + 1, last_used = ? WHERE id = ?", (now, playbook_id))
                conn.commit()
            finally:
                conn.close()

    def find_playbook(self, host: str, situation: str, min_successes: int = 1) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT * FROM playbooks
                    WHERE host = ? AND situation = ? AND success_count >= ? AND success_count >= fail_count
                    ORDER BY (success_count - fail_count) DESC LIMIT 1
                    """,
                    (host, situation, min_successes),
                ).fetchone()
                if not row:
                    return None
                return {**dict(row), "steps": json.loads(row["steps"] or "[]")}
            finally:
                conn.close()

    # --- Filename index ---

    def upsert_filename_index(self, entries: List[Dict[str, Any]]) -> None:
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.executemany(
                    "INSERT OR REPLACE INTO filename_index (path, name, directory, size_bytes, mtime, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    [(e["path"], e["name"].lower(), e["directory"], int(e.get("size_bytes", 0)), float(e.get("mtime", 0.0)), now) for e in entries],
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
