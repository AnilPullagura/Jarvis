"""User-takeover detection and Esc-Esc kill switch (Phase 10.6 / Plan v2 C1)."""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Callable, Deque, Optional


class TakeoverMonitor:
    """
    Guarantees user input always has priority over desktop automation:
    - Any non-injected mouse/keyboard event immediately calls pause_callback() and clears pending_queue.
    - Pressing Esc twice within `double_esc_window_s` calls cancel_callback() and clears pending_queue.
    """

    def __init__(
        self,
        *,
        on_pause: Optional[Callable[[str], None]] = None,
        on_kill: Optional[Callable[[str], None]] = None,
        double_esc_window_s: float = 0.6,
    ):
        self.on_pause = on_pause
        self.on_kill = on_kill
        self.double_esc_window_s = double_esc_window_s
        self.pending_queue: Deque[dict] = deque()
        self._last_esc_ts: float = 0.0
        self._lock = threading.Lock()
        self.halted: bool = False
        self.last_event_ts: float = 0.0

    def enqueue_action(self, action: dict) -> None:
        with self._lock:
            self.pending_queue.append(action)

    def _flush_queue(self) -> int:
        with self._lock:
            count = len(self.pending_queue)
            self.pending_queue.clear()
            return count

    def handle_user_input(self, kind: str = "mouse", *, injected: bool = False, ts: Optional[float] = None) -> str:
        """Process a raw input event. Returns 'ignored', 'paused', or 'killed'."""
        if injected:
            return "ignored"
        now = ts if ts is not None else time.time()
        self.last_event_ts = now

        if kind == "esc":
            if (now - self._last_esc_ts) <= self.double_esc_window_s:
                self._flush_queue()
                self.halted = True
                if self.on_kill:
                    self.on_kill("Esc-Esc kill switch pressed.")
                self._last_esc_ts = 0.0
                return "killed"
            self._last_esc_ts = now

        self._flush_queue()
        self.halted = True
        if self.on_pause:
            self.on_pause(f"User takeover detected ({kind}).")
        return "paused"
