"""Cross-task SessionContext persisted to SQLite with raw JSONL audit log (Plan v3 A1, D7)."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from jarvis2.config import resolve_path
from jarvis2.core.diagnostics import redact_sensitive

_LOG_LOCK = threading.Lock()
_DEFAULT_SESSION_LOG = resolve_path("logs/session_context.jsonl")


@dataclass
class ActiveBrowserState:
    alive: bool = False
    url: str = ""
    host: str = ""
    title: str = ""
    last_snapshot_summary: str = ""
    last_state_hash: str = ""
    updated_at: float = 0.0


@dataclass
class OpenQuestionState:
    task_id: str
    question: str
    asked_at: float = field(default_factory=time.time)


@dataclass
class ActiveMediaState:
    kind: str = "youtube"
    title: str = ""
    playing: bool = False
    updated_at: float = 0.0


class SessionContext:
    """
    Single source of truth for what is open right now across tasks:
    - active_browser (with TTL expiry check)
    - recent_tasks (last 5)
    - open_question (for ask_user replies)
    - active_media
    Every write persists to SQLite (when memory_layer attached) and appends D7 JSONL.
    """

    def __init__(
        self,
        memory_layer=None,
        *,
        ttl_minutes: float = 30.0,
        log_path: Optional[Path] = None,
    ):
        self.memory = memory_layer
        self.ttl_seconds = float(ttl_minutes) * 60.0
        self.log_path = log_path or _DEFAULT_SESSION_LOG
        self.active_browser = ActiveBrowserState()
        self.recent_tasks: List[Dict[str, Any]] = []
        self.open_question: Optional[OpenQuestionState] = None
        self.active_media: Optional[ActiveMediaState] = None
        self._load_from_db()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "active_browser": asdict(self.active_browser),
            "recent_tasks": list(self.recent_tasks),
            "open_question": asdict(self.open_question) if self.open_question else None,
            "active_media": asdict(self.active_media) if self.active_media else None,
            "ttl_minutes": self.ttl_seconds / 60.0,
        }

    def _log_change(self, op: str, actor: str, before: Dict[str, Any], after: Dict[str, Any]) -> None:
        entry = {
            "ts": time.time(),
            "op": op,
            "actor": actor,
            "before": redact_sensitive(before),
            "after": redact_sensitive(after),
        }
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with _LOG_LOCK:
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def _persist(self) -> None:
        if self.memory is None:
            return
        try:
            with self.memory._lock:
                conn = self.memory._connect()
                try:
                    conn.execute(
                        "INSERT OR REPLACE INTO session_context (key, value_json, updated_at) VALUES ('current', ?, ?)",
                        (json.dumps(self.to_dict(), ensure_ascii=False), time.time()),
                    )
                    conn.commit()
                finally:
                    conn.close()
        except Exception:
            pass

    def _load_from_db(self) -> None:
        if self.memory is None:
            return
        try:
            with self.memory._lock:
                conn = self.memory._connect()
                try:
                    row = conn.execute("SELECT value_json FROM session_context WHERE key = 'current'").fetchone()
                finally:
                    conn.close()
            if not row:
                return
            data = json.loads(row["value_json"])
            ab = data.get("active_browser") or {}
            self.active_browser = ActiveBrowserState(
                alive=bool(ab.get("alive", False)),
                url=str(ab.get("url", "")),
                host=str(ab.get("host", "")),
                title=str(ab.get("title", "")),
                last_snapshot_summary=str(ab.get("last_snapshot_summary", "")),
                last_state_hash=str(ab.get("last_state_hash", "")),
                updated_at=float(ab.get("updated_at", 0.0)),
            )
            self.recent_tasks = list(data.get("recent_tasks") or [])[-5:]
            oq = data.get("open_question")
            if isinstance(oq, dict) and oq.get("task_id"):
                self.open_question = OpenQuestionState(
                    task_id=str(oq["task_id"]),
                    question=str(oq.get("question", "")),
                    asked_at=float(oq.get("asked_at", 0.0)),
                )
            am = data.get("active_media")
            if isinstance(am, dict) and am.get("kind"):
                self.active_media = ActiveMediaState(
                    kind=str(am["kind"]),
                    title=str(am.get("title", "")),
                    playing=bool(am.get("playing", False)),
                    updated_at=float(am.get("updated_at", 0.0)),
                )
        except Exception:
            pass

    def is_browser_fresh(self, now: Optional[float] = None) -> bool:
        if not self.active_browser.alive or not self.active_browser.url:
            return False
        ts = now if now is not None else time.time()
        return (ts - self.active_browser.updated_at) <= self.ttl_seconds

    def is_browser_stale(self, now: Optional[float] = None) -> bool:
        if not self.active_browser.alive or not self.active_browser.url:
            return False
        return not self.is_browser_fresh(now=now)

    def update_browser(
        self,
        *,
        alive: bool = True,
        url: Optional[str] = None,
        title: Optional[str] = None,
        snapshot_summary: Optional[str] = None,
        state_hash: Optional[str] = None,
        actor: str = "browser",
    ) -> None:
        before = asdict(self.active_browser)
        self.active_browser.alive = bool(alive)
        if url is not None:
            self.active_browser.url = str(url)
            self.active_browser.host = urlparse(str(url)).hostname or ""
        if title is not None:
            self.active_browser.title = str(title)
        if snapshot_summary is not None:
            self.active_browser.last_snapshot_summary = str(snapshot_summary)[:1500]
        if state_hash is not None:
            self.active_browser.last_state_hash = str(state_hash)
        if not alive:
            self.active_browser.url = ""
            self.active_browser.host = ""
            self.active_browser.title = ""
            self.active_browser.last_snapshot_summary = ""
            self.active_browser.last_state_hash = ""
        self.active_browser.updated_at = time.time()
        self._persist()
        self._log_change("update_browser", actor, before, asdict(self.active_browser))

    def set_open_question(self, task_id: str, question: str, actor: str = "task_engine") -> None:
        before = asdict(self.open_question) if self.open_question else None
        self.open_question = OpenQuestionState(task_id=task_id, question=question)
        self._persist()
        self._log_change("set_open_question", actor, {"open_question": before}, {"open_question": asdict(self.open_question)})

    def clear_open_question(self, actor: str = "task_engine") -> None:
        if self.open_question is None:
            return
        before = asdict(self.open_question)
        self.open_question = None
        self._persist()
        self._log_change("clear_open_question", actor, {"open_question": before}, {"open_question": None})

    def update_media(self, *, kind: str = "youtube", title: str = "", playing: bool = False, actor: str = "media") -> None:
        before = asdict(self.active_media) if self.active_media else None
        self.active_media = ActiveMediaState(kind=kind, title=title, playing=playing, updated_at=time.time())
        self._persist()
        self._log_change("update_media", actor, {"active_media": before}, {"active_media": asdict(self.active_media)})

    def record_task(self, goal: str, status: str, result: str = "", actor: str = "task_engine") -> None:
        before = list(self.recent_tasks)
        self.recent_tasks.append({"goal": goal, "status": status, "result": result[:300], "finished_at": time.time()})
        self.recent_tasks = self.recent_tasks[-5:]
        self._persist()
        self._log_change("record_task", actor, {"recent_count": len(before)}, {"recent_tasks": self.recent_tasks[-1]})

    def idle_reminder(self) -> Optional[str]:
        """Deterministic, honest idle reminder (A6). Returns None if browser not open."""
        if not self.active_browser.alive or not self.active_browser.host:
            return None
        return f"The browser is still open on {self.active_browser.host}. Tell me what to do next."

    def seed_observation(self) -> str:
        """Compact summary used to seed follow-up tasks (A3)."""
        if not self.active_browser.alive:
            return ""
        age_s = int(max(0.0, time.time() - self.active_browser.updated_at))
        return json.dumps(
            {
                "active_browser": {
                    "url": self.active_browser.url,
                    "host": self.active_browser.host,
                    "title": self.active_browser.title,
                    "age_seconds": age_s,
                    "stale": self.is_browser_stale(),
                    "snapshot_summary": self.active_browser.last_snapshot_summary[:600],
                }
            },
            ensure_ascii=False,
        )
