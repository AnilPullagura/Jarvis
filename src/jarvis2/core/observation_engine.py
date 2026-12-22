"""Central verification authority for Jarvis 2.0."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from jarvis2.config import get_allowed_roots, load_config
from jarvis2.core.diagnostics import log_diagnostic


class ObservationEngine:
    """
    Verifies worker outputs against real filesystem/system state using the same
    allowed roots as FileWorker.
    """

    def __init__(self, event_bus, allowed_roots: Optional[List[Path | str]] = None):
        self.bus = event_bus
        if allowed_roots is not None:
            self.allowed_roots = [Path(p).expanduser().resolve() for p in allowed_roots]
        else:
            self.allowed_roots = get_allowed_roots(load_config())

    def _is_within_allowed_roots(self, resolved_path: Path) -> bool:
        for root in self.allowed_roots:
            try:
                if resolved_path.is_relative_to(root):
                    return True
            except ValueError:
                continue
        return False

    async def start(self):
        self.bus.subscribe("STEP_RESULT", self._on_step_result)
        self.bus.subscribe("DIAGNOSTIC_REPORT", self._on_diagnostic_report)
        os.makedirs("logs", exist_ok=True)
        print("DEBUG [ObservationEngine]: Started.")

    async def _on_diagnostic_report(self, event):
        await self._log_diagnostic(event.payload)

    async def _on_step_result(self, event):
        success = event.payload.get("success", False)
        worker = event.source
        data = event.payload.get("data") or {}

        if success:
            verification = await self._verify_reality(worker, data)
            if verification:
                print(f"DEBUG [ObservationEngine]: Step CONFIRMED for {worker}")
                await self.bus.emit(
                    self._create_event(
                        "STEP_CONFIRMED",
                        payload=event.payload,
                        priority=80,
                        correlation_id=event.correlation_id,
                    )
                )
            else:
                print(f"DEBUG [ObservationEngine]: Step FAILED verification for {worker}.")
                payload = event.payload.copy()
                payload["error"] = f"Verification failed for {worker}"
                payload["worker"] = worker
                await self.bus.emit(
                    self._create_event(
                        "STEP_FAILED",
                        payload=payload,
                        priority=100,
                        correlation_id=event.correlation_id,
                    )
                )
                await self._log_diagnostic(payload)
        else:
            await self.bus.emit(
                self._create_event(
                    "STEP_FAILED",
                    payload=event.payload,
                    priority=100,
                    correlation_id=event.correlation_id,
                )
            )
            await self._log_diagnostic(event.payload)

    async def _verify_reality(self, worker: str, data: Dict[str, Any]) -> bool:
        if not isinstance(data, dict):
            return False

        # 1. FileWorker Verification
        if worker == "FileWorker":
            return self._verify_file_result(data)

        # 2. ResearchWorker Verification
        if worker == "ResearchWorker":
            return bool(data.get("topic") and (data.get("content") or data.get("summary")) and data.get("sources"))

        # 3. BrowserWorker Verification
        if worker == "BrowserWorker":
            if "snapshot_id" in data:
                return bool(data["snapshot_id"])
            if "content" in data:
                return bool(data["content"])
            return True

        # 4. SystemWorker Verification
        if worker == "SystemWorker":
            action = data.get("action")
            if action == "find_file":
                if data.get("ambiguous"):
                    return bool(data.get("matches"))
                file_path = data.get("file_path")
                return bool(file_path and Path(file_path).exists())
            if action == "open_app":
                if data.get("ambiguous"):
                    return bool(data.get("candidates"))
                return bool(data.get("verified", False))
            return True

        # 5. MediaWorker Verification
        if worker == "MediaWorker":
            if data.get("action") in ("play", "search_play"):
                return bool(data.get("url") and data.get("playing", False))
            if data.get("action") == "pause":
                return bool(data.get("paused", False))
            return bool(data.get("url"))

        return True

    def _verify_file_result(self, data: Dict[str, Any]) -> bool:
        action = str(data.get("action", "write")).lower()

        if action in ("search",):
            return isinstance(data.get("matches"), list)

        if action == "list":
            raw_path = data.get("path")
            if not raw_path:
                return False
            p = Path(raw_path).resolve(strict=False)
            return p.exists() and p.is_dir() and self._is_within_allowed_roots(p)

        if action == "delete":
            raw_path = data.get("path")
            if not raw_path:
                return False
            p = Path(raw_path).resolve(strict=False)
            return self._is_within_allowed_roots(p) and not p.exists()

        if action in ("move", "rename"):
            src_raw = data.get("source")
            dst_raw = data.get("destination") or data.get("path")
            if not src_raw or not dst_raw:
                return False
            src = Path(src_raw).resolve(strict=False)
            dst = Path(dst_raw).resolve(strict=False)
            return (
                self._is_within_allowed_roots(src)
                and self._is_within_allowed_roots(dst)
                and not src.exists()
                and dst.exists()
            )

        if action == "copy":
            src_raw = data.get("source")
            dst_raw = data.get("destination") or data.get("path")
            if not src_raw or not dst_raw:
                return False
            src = Path(src_raw).resolve(strict=False)
            dst = Path(dst_raw).resolve(strict=False)
            return (
                self._is_within_allowed_roots(src)
                and self._is_within_allowed_roots(dst)
                and src.exists()
                and dst.exists()
            )

        # write, append, edit, read
        raw_path = data.get("path")
        if not raw_path:
            return False
        resolved = Path(raw_path).resolve(strict=False)
        if not self._is_within_allowed_roots(resolved):
            print(f"ERROR [ObservationEngine]: Path outside allowed roots: {resolved}")
            return False
        if not resolved.exists() or not resolved.is_file():
            return False

        if action == "read":
            return "content" in data

        # Check expected content when provided (allowing empty file when expected_content == "")
        if "expected_content" in data and data["expected_content"] is not None:
            expected = data["expected_content"]
            try:
                actual = resolved.read_text(encoding="utf-8")
                return actual == expected
            except Exception:
                return False

        # Fallback: reject empty only if empty was not explicitly allowed
        if resolved.stat().st_size == 0 and not data.get("allow_empty", False):
            return False

        return True

    async def _log_diagnostic(self, payload: Dict[str, Any]):
        log_diagnostic("observation_diagnostic", payload=payload)

    def _create_event(self, event_type, payload=None, priority=80, correlation_id=""):
        from jarvis2.core.event_bus import Event
        return Event(
            type=event_type,
            source="observation_engine",
            payload=payload or {},
            priority=priority,
            correlation_id=correlation_id,
        )
