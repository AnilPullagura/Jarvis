"""Safe Windows SystemWorker: Start Menu discovery, no shell=True, SQLite file index."""

from __future__ import annotations

import asyncio
import difflib
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import psutil

from jarvis2.config import get_allowed_roots, load_config
from jarvis2.core.cancel_token import CancelToken, token as global_token
from jarvis2.workers.base_worker import BaseWorker, WorkerResult

_SHELL_META_RE = re.compile(r"[;&|`$<>^!\r\n]")


def _normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).strip()


def _discover_start_menu_apps(extra_dirs: Optional[List[Path]] = None) -> Dict[str, str]:
    """Discover installed Windows apps from Start Menu shortcuts + known PATH executables."""
    apps: Dict[str, str] = {}
    search_dirs: List[Path] = []

    if extra_dirs is not None:
        search_dirs.extend(extra_dirs)
    else:
        appdata = os.environ.get("APPDATA")
        programdata = os.environ.get("PROGRAMDATA")
        if appdata:
            search_dirs.append(Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
        if programdata:
            search_dirs.append(Path(programdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")

    for base in search_dirs:
        if not base.exists():
            continue
        for lnk in base.rglob("*.lnk"):
            display = lnk.stem.strip()
            norm = _normalize_name(display)
            if norm and "uninstall" not in norm:
                apps.setdefault(display, str(lnk.resolve()))

    # Known built-in / CLI executables when shortcuts aren't present
    for exe in ("notepad", "calc", "mspaint", "explorer", "code", "cmd", "wt"):
        resolved = shutil.which(exe)
        if resolved:
            apps.setdefault(exe, resolved)

    return apps


class SystemWorker(BaseWorker):
    """
    Deterministic Worker for safe application launching and indexed local file search.
    Never passes user input through shell=True.
    Verifies application launch via process check.
    Prompts instead of opening an arbitrary match when multiple files or apps match.
    """

    def __init__(
        self,
        event_bus,
        *,
        memory_layer=None,
        search_roots: Optional[List[Path | str]] = None,
        app_catalog: Optional[Dict[str, str]] = None,
        max_file_matches: int = 10,
        launch_timeout_s: float = 5.0,
    ):
        super().__init__(event_bus)
        cfg = load_config()
        self.memory = memory_layer
        self.search_roots = (
            [Path(p).expanduser().resolve() for p in search_roots]
            if search_roots is not None
            else get_allowed_roots(cfg)
        )
        self._app_catalog_override = app_catalog
        self._app_catalog: Optional[Dict[str, str]] = None
        self.max_file_matches = max_file_matches
        self.launch_timeout_s = launch_timeout_s
        self.bus.subscribe("EXECUTE_STEP", self._on_execute_step)

    def _get_app_catalog(self, refresh: bool = False) -> Dict[str, str]:
        if self._app_catalog_override is not None:
            return self._app_catalog_override
        if self._app_catalog is None or refresh:
            self._app_catalog = _discover_start_menu_apps()
        return self._app_catalog

    def _match_apps(self, query: str) -> List[Tuple[str, str, float]]:
        catalog = self._get_app_catalog()
        q_norm = _normalize_name(query)
        if not q_norm:
            return []

        scored: List[Tuple[str, str, float]] = []
        for display_name, target_path in catalog.items():
            d_norm = _normalize_name(display_name)
            if not d_norm:
                continue
            if q_norm == d_norm:
                score = 1.0
            elif q_norm in d_norm:
                score = 0.85 + 0.1 * (len(q_norm) / max(len(d_norm), 1))
            elif d_norm in q_norm:
                score = 0.78
            else:
                score = difflib.SequenceMatcher(None, q_norm, d_norm).ratio()
            if score >= 0.55:
                scored.append((display_name, target_path, round(score, 3)))

        scored.sort(key=lambda item: item[2], reverse=True)
        return scored[:5]

    async def validate(self, params: Dict[str, Any]) -> bool:
        action = str(params.get("action", "")).lower()
        target = str(params.get("target", "")).strip()
        if action not in ("open_app", "find_file"):
            return False
        if not target:
            return False
        if action == "open_app" and _SHELL_META_RE.search(target):
            return False
        return True

    async def execute(
        self,
        params: Dict[str, Any],
        cancel_token: Optional[CancelToken] = None,
    ) -> WorkerResult:
        ct = cancel_token or global_token
        if ct.is_cancelled():
            return WorkerResult(success=False, error="Task cancelled by user.")

        action = str(params.get("action", "")).lower()
        target = str(params.get("target", "")).strip()
        if not target:
            return WorkerResult(success=False, error="No target specified.", recoverable=False)

        if action == "open_app":
            if _SHELL_META_RE.search(target):
                return WorkerResult(
                    success=False,
                    error="Rejected app name containing disallowed shell metacharacters.",
                    recoverable=False,
                )
            return await self._open_app(target)

        if action == "find_file":
            open_if_unique = bool(params.get("open_if_unique", True))
            return await self._find_file(target, open_if_unique=open_if_unique)

        return WorkerResult(success=False, error=f"Unknown system action: {action}", recoverable=False)

    def _is_process_running(self, app_name: str, target_path: str, before_pids: set[int]) -> bool:
        stem = _normalize_name(Path(target_path).stem)
        app_norm = _normalize_name(app_name)
        tokens = {t for t in (stem, app_norm) if len(t) >= 2}
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                pid = proc.info["pid"]
                pname = _normalize_name(Path(proc.info["name"] or "").stem)
                if pid not in before_pids and any(t in pname or pname in t for t in tokens if pname):
                    return True
                if any(t == pname for t in tokens if pname):
                    return True
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return False

    async def _open_app(self, app_query: str) -> WorkerResult:
        matches = self._match_apps(app_query)
        if not matches:
            # Refresh once in case an app was recently installed
            self._get_app_catalog(refresh=True)
            matches = self._match_apps(app_query)
        if not matches:
            return WorkerResult(
                success=False,
                error=f"No installed application matched '{app_query}'.",
                recoverable=False,
            )

        best_name, best_path, best_score = matches[0]
        close_candidates = [m for m in matches if (best_score - m[2]) <= 0.12]
        if len(close_candidates) > 1 and best_score < 0.98:
            names = [m[0] for m in close_candidates]
            return WorkerResult(
                success=False,
                error=f"Multiple applications matched '{app_query}'. Please choose one: {', '.join(names)}",
                data={"action": "open_app", "ambiguous": True, "candidates": names},
                recoverable=True,
            )

        if best_score < 0.65:
            return WorkerResult(
                success=False,
                error=f"Low confidence ({best_score}) for application '{best_name}'. Please confirm.",
                data={"action": "open_app", "ambiguous": True, "candidates": [best_name]},
                recoverable=True,
            )

        before_pids = {p.pid for p in psutil.process_iter(["pid"])}
        try:
            target = Path(best_path)
            if not target.exists():
                return WorkerResult(success=False, error=f"Application path missing: {best_path}", recoverable=False)
            if os.name == "nt" and target.suffix.lower() == ".lnk":
                os.startfile(str(target))
            else:
                subprocess.Popen([str(target)], shell=False)
        except Exception as e:
            return WorkerResult(success=False, error=f"Failed to launch '{best_name}': {e}", recoverable=True)

        # Verify process appeared within timeout
        deadline = time.time() + self.launch_timeout_s
        verified = False
        while time.time() < deadline:
            if self._is_process_running(best_name, best_path, before_pids):
                verified = True
                break
            await asyncio.sleep(0.25)

        return WorkerResult(
            success=verified,
            data={
                "action": "open_app",
                "app": best_name,
                "path": best_path,
                "verified": verified,
                "score": best_score,
            },
            error=None if verified else f"Launched '{best_name}' but could not verify its process started.",
        )

    def refresh_filename_index(self) -> int:
        entries: List[Dict[str, Any]] = []
        for root in self.search_roots:
            if not root.exists():
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                for fname in filenames:
                    fpath = Path(dirpath) / fname
                    try:
                        st = fpath.stat()
                        entries.append(
                            {
                                "path": str(fpath.resolve()),
                                "name": fname,
                                "directory": str(Path(dirpath).resolve()),
                                "size_bytes": st.st_size,
                                "mtime": st.st_mtime,
                            }
                        )
                    except OSError:
                        continue
        if self.memory is not None and entries:
            self.memory.upsert_filename_index(entries)
        return len(entries)

    def _search_files_on_disk(self, pattern: str) -> List[str]:
        q = pattern.lower()
        found: List[str] = []
        seen = set()
        for root in self.search_roots:
            if not root.exists():
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                for fname in filenames:
                    if q in fname.lower():
                        resolved = str((Path(dirpath) / fname).resolve())
                        if resolved not in seen:
                            seen.add(resolved)
                            found.append(resolved)
                            if len(found) >= self.max_file_matches:
                                return found
        return found

    async def _find_file(self, pattern: str, open_if_unique: bool = True) -> WorkerResult:
        matches: List[str] = []
        stale_detected = False

        # 1. Try SQLite filename index first
        if self.memory is not None:
            indexed = self.memory.search_filename_index(pattern, limit=self.max_file_matches)
            for row in indexed:
                p = Path(row["path"])
                if p.exists():
                    matches.append(str(p))
                else:
                    stale_detected = True
                    self.memory.delete_filename_index_entry(row["path"])

        # 2. Refresh/scan disk if index had no hits or stale entries
        if not matches or stale_detected:
            disk_matches = self._search_files_on_disk(pattern)
            if disk_matches:
                matches = disk_matches
                if self.memory is not None:
                    entries = []
                    for m in disk_matches:
                        p = Path(m)
                        try:
                            st = p.stat()
                            entries.append(
                                {
                                    "path": m,
                                    "name": p.name,
                                    "directory": str(p.parent),
                                    "size_bytes": st.st_size,
                                    "mtime": st.st_mtime,
                                }
                            )
                        except OSError:
                            continue
                    if entries:
                        self.memory.upsert_filename_index(entries)

        if not matches:
            return WorkerResult(
                success=False,
                error=f"No file found matching '{pattern}' inside allowed directories.",
                recoverable=False,
            )

        # Ambiguous match: NEVER open an arbitrary first match
        if len(matches) > 1:
            return WorkerResult(
                success=False,
                error=f"Multiple files matched '{pattern}'. Please choose which file to open.",
                data={
                    "action": "find_file",
                    "ambiguous": True,
                    "matches": matches[: self.max_file_matches],
                    "match_count": len(matches),
                },
                recoverable=True,
            )

        unique_path = matches[0]
        if open_if_unique:
            try:
                if os.name == "nt":
                    os.startfile(unique_path)
            except Exception as e:
                return WorkerResult(success=False, error=f"Found file but failed to open: {e}")

        return WorkerResult(
            success=True,
            data={
                "action": "find_file",
                "ambiguous": False,
                "file_path": unique_path,
                "matches": [unique_path],
                "match_count": 1,
                "opened": open_if_unique,
            },
        )

    async def _on_execute_step(self, event):
        worker_name = event.payload.get("worker")
        if worker_name != "SystemWorker":
            return

        params = event.payload.get("params", {})
        if not await self.validate(params):
            await self.bus.emit(
                self._create_event(
                    "STEP_RESULT",
                    payload={
                        "task_id": event.payload["task_id"],
                        "step_id": event.payload["step_id"],
                        "success": False,
                        "error": "Missing or invalid system action.",
                        "recoverable": False,
                    },
                    priority=100,
                    correlation_id=event.correlation_id,
                )
            )
            return

        result = await self.execute(params)
        await self.bus.emit(
            self._create_event(
                "STEP_RESULT",
                payload={
                    "task_id": event.payload["task_id"],
                    "step_id": event.payload["step_id"],
                    "success": result.success,
                    "data": result.data,
                    "error": result.error,
                    "recoverable": result.recoverable,
                },
                priority=80,
                correlation_id=event.correlation_id,
            )
        )

    def _create_event(self, event_type, payload=None, priority=80, correlation_id=""):
        from jarvis2.core.event_bus import Event
        return Event(
            type=event_type,
            source="system_worker",
            payload=payload or {},
            priority=priority,
            correlation_id=correlation_id,
        )
