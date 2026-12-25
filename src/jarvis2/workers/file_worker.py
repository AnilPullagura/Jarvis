"""Deterministic, sandboxed FileWorker for Jarvis 2.0."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from jarvis2.config import get_allowed_roots, get_default_output_dir, load_config
from jarvis2.core.cancel_token import CancelToken, token as global_token
from jarvis2.workers.base_worker import BaseWorker, WorkerResult

SUPPORTED_ACTIONS = {
    "read",
    "list",
    "search",
    "write",
    "append",
    "edit",
    "move",
    "rename",
    "copy",
    "delete",
}


class FileWorker(BaseWorker):
    """
    Deterministic Worker for File Operations in Jarvis 2.0.
    Strictly enforces resolved allowed_roots, atomic writes, read-back verification,
    and confirmation gates for destructive/overwrite actions.
    """

    def __init__(
        self,
        event_bus,
        allowed_roots: Optional[List[Path | str]] = None,
        default_output: Optional[Path | str] = None,
        max_read_bytes: Optional[int] = None,
    ):
        super().__init__(event_bus)
        cfg = load_config()
        if allowed_roots is not None:
            self.allowed_roots = [Path(p).expanduser().resolve() for p in allowed_roots]
        else:
            self.allowed_roots = get_allowed_roots(cfg)

        if default_output is not None:
            self.default_output = Path(default_output).expanduser().resolve()
        else:
            self.default_output = get_default_output_dir(cfg)

        # Ensure default_output itself is inside allowed_roots
        if not self._is_within_allowed_roots(self.default_output):
            self.allowed_roots.append(self.default_output)

        self.max_read_bytes = (
            int(max_read_bytes)
            if max_read_bytes is not None
            else int(cfg.get("files", {}).get("max_read_bytes", 512000))
        )
        self.base_dir = str(self.default_output)
        self.default_output.mkdir(parents=True, exist_ok=True)
        self.bus.subscribe("EXECUTE_STEP", self._on_execute_step)

    def _is_within_allowed_roots(self, resolved_path: Path) -> bool:
        for root in self.allowed_roots:
            try:
                if resolved_path.is_relative_to(root):
                    return True
            except ValueError:
                continue
        return False

    def _resolve_sandboxed_path(self, raw_path: str | os.PathLike) -> Optional[Path]:
        """Resolve raw_path (relative to default_output) and verify it stays inside allowed_roots."""
        if raw_path is None:
            return None
        text = str(raw_path).strip()
        if not text:
            return None
        if "\x00" in text:
            return None

        expanded = os.path.expandvars(os.path.expanduser(text))
        candidate = Path(expanded)
        if not candidate.is_absolute():
            candidate = self.default_output / candidate

        try:
            resolved = candidate.resolve(strict=False)
        except Exception:
            return None

        if not self._is_within_allowed_roots(resolved):
            return None

        return resolved

    def _atomic_write_text(self, target: Path, content: str) -> None:
        """Write to a temp file in target.parent, flush, fsync, and atomically replace."""
        target.parent.mkdir(parents=True, exist_ok=True)
        # Re-check after mkdir in case anything weird happened with links
        if not self._is_within_allowed_roots(target.parent.resolve()):
            raise PermissionError("Parent directory escapes allowed roots.")

        fd, tmp_name = tempfile.mkstemp(
            dir=str(target.parent),
            prefix=".jarvis_tmp_",
            suffix=".tmp",
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            os.replace(str(tmp_path), str(target))
        except Exception:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except Exception:
                pass
            raise

    def _read_back_verify(self, target: Path, expected: str) -> bool:
        try:
            actual = target.read_text(encoding="utf-8")
            return actual == expected
        except Exception:
            return False

    def _get_action(self, params: Dict[str, Any]) -> str:
        # Support legacy "mode": "write"|"append"
        action = params.get("action") or params.get("mode") or "write"
        return str(action).lower().strip()

    def _is_confirmed(self, params: Dict[str, Any], key: str = "confirmed") -> bool:
        return bool(params.get(key) or params.get("confirmed") or params.get("confirm_overwrite"))

    async def validate(self, params: Dict[str, Any]) -> bool:
        action = self._get_action(params)
        if action not in SUPPORTED_ACTIONS:
            return False

        if action == "search":
            root = params.get("path") or params.get("directory")
            if root:
                return self._resolve_sandboxed_path(root) is not None
            return bool(params.get("query") or params.get("pattern") or params.get("name"))

        if action == "list":
            raw = params.get("path") or params.get("directory") or "."
            return self._resolve_sandboxed_path(raw) is not None

        raw_path = params.get("path") or params.get("source") or params.get("suggested_filename")
        if not raw_path:
            return False
        if self._resolve_sandboxed_path(raw_path) is None:
            return False

        if action in ("move", "copy"):
            dest_raw = params.get("destination") or params.get("dest") or params.get("target")
            if not dest_raw or self._resolve_sandboxed_path(dest_raw) is None:
                return False

        if action == "rename":
            new_name = params.get("new_name") or params.get("destination")
            if not new_name:
                return False
            src = self._resolve_sandboxed_path(raw_path)
            if src is None:
                return False
            # Reject directory separators in new_name (must stay in same dir)
            name_str = str(new_name)
            if os.sep in name_str or (os.altsep and os.altsep in name_str) or name_str in (".", ".."):
                return False
            dest = (src.parent / name_str).resolve(strict=False)
            if dest.parent != src.parent or not self._is_within_allowed_roots(dest):
                return False

        if action == "edit":
            if "old_text" not in params or "new_text" not in params:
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

        action = self._get_action(params)
        if action not in SUPPORTED_ACTIONS:
            return WorkerResult(success=False, error=f"Unsupported file action: {action}", recoverable=False)

        try:
            if action == "read":
                return self._do_read(params)
            if action == "list":
                return self._do_list(params)
            if action == "search":
                return self._do_search(params)
            if action == "write":
                return await self._do_write(params)
            if action == "append":
                return await self._do_append(params)
            if action == "edit":
                return await self._do_edit(params)
            if action == "move":
                return self._do_move(params)
            if action == "rename":
                return self._do_rename(params)
            if action == "copy":
                return self._do_copy(params)
            if action == "delete":
                return self._do_delete(params)
        except PermissionError as e:
            return WorkerResult(success=False, error=f"Path validation failed: {e}", recoverable=False)
        except Exception as e:
            return WorkerResult(success=False, error=str(e), recoverable=True)

        return WorkerResult(success=False, error=f"Unhandled file action: {action}", recoverable=False)

    def _do_read(self, params: Dict[str, Any]) -> WorkerResult:
        raw_path = params.get("path") or params.get("source")
        target = self._resolve_sandboxed_path(raw_path)
        if target is None:
            return WorkerResult(success=False, error="Path validation failed (outside allowed roots).", recoverable=False)
        if not target.exists():
            return WorkerResult(success=False, error=f"File not found: {target}", recoverable=False)
        if not target.is_file():
            return WorkerResult(success=False, error=f"Not a file: {target}", recoverable=False)

        size = target.stat().st_size
        raw_max = params.get("max_bytes")
        max_bytes = int(raw_max) if raw_max is not None else self.max_read_bytes
        truncated = size > max_bytes
        with open(target, "r", encoding="utf-8", errors="replace") as f:
            content = f.read(max_bytes)

        return WorkerResult(
            success=True,
            data={
                "action": "read",
                "path": str(target),
                "content": content,
                "size_bytes": size,
                "truncated": truncated,
            },
        )

    def _do_list(self, params: Dict[str, Any]) -> WorkerResult:
        raw_path = params.get("path") or params.get("directory") or "."
        target = self._resolve_sandboxed_path(raw_path)
        if target is None:
            return WorkerResult(success=False, error="Path validation failed (outside allowed roots).", recoverable=False)
        if not target.exists() or not target.is_dir():
            return WorkerResult(success=False, error=f"Directory not found: {target}", recoverable=False)

        entries = []
        for entry in sorted(target.iterdir(), key=lambda p: p.name.lower()):
            try:
                resolved = entry.resolve()
                if not self._is_within_allowed_roots(resolved):
                    continue
                entries.append(
                    {
                        "name": entry.name,
                        "path": str(resolved),
                        "is_dir": entry.is_dir(),
                        "size_bytes": entry.stat().st_size if entry.is_file() else None,
                    }
                )
            except OSError:
                continue

        return WorkerResult(
            success=True,
            data={"action": "list", "path": str(target), "entries": entries, "count": len(entries)},
        )

    def _do_search(self, params: Dict[str, Any]) -> WorkerResult:
        query = str(params.get("query") or params.get("pattern") or params.get("name") or "").strip().lower()
        if not query:
            return WorkerResult(success=False, error="Missing search query.", recoverable=False)

        raw_limit = params.get("limit")
        limit = int(raw_limit) if raw_limit is not None else 25
        raw_root = params.get("path") or params.get("directory")
        if raw_root:
            resolved_root = self._resolve_sandboxed_path(raw_root)
            if resolved_root is None:
                return WorkerResult(success=False, error="Path validation failed (outside allowed roots).", recoverable=False)
            roots = [resolved_root]
        else:
            roots = list(self.allowed_roots)

        matches: List[str] = []
        for root in roots:
            if not root.exists():
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                for fname in filenames:
                    if query in fname.lower():
                        candidate = (Path(dirpath) / fname).resolve()
                        if self._is_within_allowed_roots(candidate):
                            matches.append(str(candidate))
                            if len(matches) >= limit:
                                return WorkerResult(
                                    success=True,
                                    data={"action": "search", "query": query, "matches": matches, "count": len(matches), "truncated": True},
                                )

        return WorkerResult(
            success=True,
            data={"action": "search", "query": query, "matches": matches, "count": len(matches), "truncated": False},
        )

    async def _do_write(self, params: Dict[str, Any]) -> WorkerResult:
        raw_path = params.get("path") or params.get("suggested_filename")
        target = self._resolve_sandboxed_path(raw_path)
        if target is None:
            return WorkerResult(success=False, error="Path validation failed (outside allowed roots).", recoverable=False)

        content = params.get("content", "")
        if not isinstance(content, str):
            content = str(content)

        if target.exists() and not self._is_confirmed(params):
            return WorkerResult(
                success=False,
                error=f"File already exists: {target}. Overwrite requires explicit confirmation.",
                recoverable=True,
                data={
                    "action": "write",
                    "path": str(target),
                    "requires_confirmation": True,
                    "confirm_action": "file_overwrite",
                },
            )

        await self.bus.emit(self._create_event("TASK_STARTED", payload={"action": "Saving your file."}))
        self._atomic_write_text(target, content)
        if not self._read_back_verify(target, content):
            return WorkerResult(success=False, error="Read-back verification failed after write.", recoverable=True)

        return WorkerResult(
            success=True,
            data={
                "action": "write",
                "path": str(target),
                "expected_content": content,
                "size_bytes": target.stat().st_size,
            },
        )

    async def _do_append(self, params: Dict[str, Any]) -> WorkerResult:
        raw_path = params.get("path") or params.get("suggested_filename")
        target = self._resolve_sandboxed_path(raw_path)
        if target is None:
            return WorkerResult(success=False, error="Path validation failed (outside allowed roots).", recoverable=False)

        addition = params.get("content", "")
        if not isinstance(addition, str):
            addition = str(addition)

        if not target.exists():
            return WorkerResult(
                success=False,
                error=f"Cannot append because file does not exist: {target}",
                recoverable=False,
            )

        await self.bus.emit(self._create_event("TASK_STARTED", payload={"action": "Updating file."}))
        existing = target.read_text(encoding="utf-8")
        new_content = existing + addition
        self._atomic_write_text(target, new_content)
        if not self._read_back_verify(target, new_content):
            return WorkerResult(success=False, error="Read-back verification failed after append.", recoverable=True)

        return WorkerResult(
            success=True,
            data={
                "action": "append",
                "path": str(target),
                "expected_content": new_content,
                "size_bytes": target.stat().st_size,
            },
        )

    async def _do_edit(self, params: Dict[str, Any]) -> WorkerResult:
        raw_path = params.get("path")
        target = self._resolve_sandboxed_path(raw_path)
        if target is None:
            return WorkerResult(success=False, error="Path validation failed (outside allowed roots).", recoverable=False)
        if not target.exists() or not target.is_file():
            return WorkerResult(success=False, error=f"File not found: {target}", recoverable=False)

        old_text = str(params.get("old_text", ""))
        new_text = str(params.get("new_text", ""))
        if not old_text:
            return WorkerResult(success=False, error="old_text must not be empty.", recoverable=False)

        current = target.read_text(encoding="utf-8")
        count = current.count(old_text)
        if count == 0:
            return WorkerResult(success=False, error="Target text fragment not found in file.", recoverable=False)
        if count > 1:
            return WorkerResult(
                success=False,
                error=f"Target text fragment is ambiguous (found {count} occurrences).",
                recoverable=False,
            )

        updated = current.replace(old_text, new_text, 1)
        await self.bus.emit(self._create_event("TASK_STARTED", payload={"action": "Editing file."}))
        self._atomic_write_text(target, updated)
        if not self._read_back_verify(target, updated):
            return WorkerResult(success=False, error="Read-back verification failed after edit.", recoverable=True)

        return WorkerResult(
            success=True,
            data={
                "action": "edit",
                "path": str(target),
                "expected_content": updated,
                "size_bytes": target.stat().st_size,
            },
        )

    def _do_move(self, params: Dict[str, Any]) -> WorkerResult:
        src = self._resolve_sandboxed_path(params.get("path") or params.get("source"))
        dst = self._resolve_sandboxed_path(params.get("destination") or params.get("dest") or params.get("target"))
        if src is None or dst is None:
            return WorkerResult(success=False, error="Path validation failed (outside allowed roots).", recoverable=False)
        if not src.exists():
            return WorkerResult(success=False, error=f"Source does not exist: {src}", recoverable=False)

        if dst.exists() and not self._is_confirmed(params):
            return WorkerResult(
                success=False,
                error=f"Destination already exists: {dst}. Overwrite requires explicit confirmation.",
                recoverable=True,
                data={
                    "action": "move",
                    "source": str(src),
                    "destination": str(dst),
                    "requires_confirmation": True,
                    "confirm_action": "file_move_overwrite",
                },
            )

        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() and dst.is_file():
            os.replace(str(src), str(dst))
        else:
            shutil.move(str(src), str(dst))

        return WorkerResult(
            success=True,
            data={"action": "move", "source": str(src), "destination": str(dst), "path": str(dst)},
        )

    def _do_rename(self, params: Dict[str, Any]) -> WorkerResult:
        src = self._resolve_sandboxed_path(params.get("path") or params.get("source"))
        new_name = str(params.get("new_name") or params.get("destination") or "").strip()
        if src is None or not new_name:
            return WorkerResult(success=False, error="Invalid rename parameters.", recoverable=False)
        if not src.exists():
            return WorkerResult(success=False, error=f"Source does not exist: {src}", recoverable=False)
        if os.sep in new_name or (os.altsep and os.altsep in new_name) or new_name in (".", ".."):
            return WorkerResult(success=False, error="new_name must be a single filename without directories.", recoverable=False)

        dst = (src.parent / new_name).resolve(strict=False)
        if dst.parent != src.parent or not self._is_within_allowed_roots(dst):
            return WorkerResult(success=False, error="Rename destination escapes source directory or allowed roots.", recoverable=False)

        if dst.exists() and not self._is_confirmed(params):
            return WorkerResult(
                success=False,
                error=f"Target already exists: {dst}. Overwrite requires explicit confirmation.",
                recoverable=True,
                data={
                    "action": "rename",
                    "source": str(src),
                    "destination": str(dst),
                    "requires_confirmation": True,
                    "confirm_action": "file_move_overwrite",
                },
            )

        os.replace(str(src), str(dst))
        return WorkerResult(
            success=True,
            data={"action": "rename", "source": str(src), "destination": str(dst), "path": str(dst)},
        )

    def _do_copy(self, params: Dict[str, Any]) -> WorkerResult:
        src = self._resolve_sandboxed_path(params.get("path") or params.get("source"))
        dst = self._resolve_sandboxed_path(params.get("destination") or params.get("dest") or params.get("target"))
        if src is None or dst is None:
            return WorkerResult(success=False, error="Path validation failed (outside allowed roots).", recoverable=False)
        if not src.exists():
            return WorkerResult(success=False, error=f"Source does not exist: {src}", recoverable=False)

        if dst.exists() and not self._is_confirmed(params):
            return WorkerResult(
                success=False,
                error=f"Destination already exists: {dst}. Overwrite requires explicit confirmation.",
                recoverable=True,
                data={
                    "action": "copy",
                    "source": str(src),
                    "destination": str(dst),
                    "requires_confirmation": True,
                    "confirm_action": "file_overwrite",
                },
            )

        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)

        return WorkerResult(
            success=True,
            data={"action": "copy", "source": str(src), "destination": str(dst), "path": str(dst)},
        )

    def _do_delete(self, params: Dict[str, Any]) -> WorkerResult:
        target = self._resolve_sandboxed_path(params.get("path") or params.get("source"))
        if target is None:
            return WorkerResult(success=False, error="Path validation failed (outside allowed roots).", recoverable=False)
        if not target.exists():
            return WorkerResult(success=False, error=f"File not found: {target}", recoverable=False)

        if not self._is_confirmed(params, "confirm_delete"):
            return WorkerResult(
                success=False,
                error=f"Delete requires explicit confirmation for: {target}",
                recoverable=True,
                data={
                    "action": "delete",
                    "path": str(target),
                    "requires_confirmation": True,
                    "confirm_action": "file_delete",
                },
            )

        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()

        return WorkerResult(success=True, data={"action": "delete", "path": str(target)})

    async def _on_execute_step(self, event):
        worker_name = event.payload.get("worker")
        if worker_name != "FileWorker":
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
                        "error": "Path validation failed (Sandbox violation or invalid params).",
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
