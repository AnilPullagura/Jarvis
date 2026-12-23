"""Notification service: EventBus UI event, optional Windows toast, TTS, and JSONL log (Phase 7.1)."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

from jarvis2.config import load_config, resolve_path

_log_lock = threading.Lock()


class NotifyService:
    def __init__(
        self,
        event_bus=None,
        config: Optional[Dict[str, Any]] = None,
        log_path: Optional[Path] = None,
    ):
        self.bus = event_bus
        cfg = config if config is not None else load_config()
        n_cfg = cfg.get("notify", {})
        self.toast_enabled = bool(n_cfg.get("toast", True))
        self.tts_enabled = bool(n_cfg.get("tts", True))
        self.log_path = log_path or resolve_path("logs/notifications.jsonl")

    async def notify(
        self,
        level: str,
        title: str,
        body: str,
        *,
        task_id: str = "",
        visual_only: bool = False,
    ) -> Dict[str, Any]:
        entry = {
            "timestamp": time.time(),
            "level": level,
            "title": title,
            "body": body,
            "task_id": task_id,
        }
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with _log_lock:
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception:
            pass

        if self.bus is not None:
            from jarvis2.core.event_bus import Event
            ev_type = "ESCALATION" if level in ("action_needed", "fatal") else "PROGRESS"
            await self.bus.emit(Event(type=ev_type, source="notify_service", priority=100 if level in ("action_needed", "fatal") else 70, payload=entry))
            if self.tts_enabled and not visual_only:
                await self.bus.emit(Event(type="SPEAK", source="notify_service", priority=90, payload={"message": f"{title}: {body}"}))

        if self.toast_enabled:
            try:
                from winotify import Notification
                toast = Notification(app_id="Jarvis 2.0", title=title, msg=body)
                toast.show()
            except Exception:
                pass
        return entry
