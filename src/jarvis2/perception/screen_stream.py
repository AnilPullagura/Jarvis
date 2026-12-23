"""Screen-diff stream for change/settle/stuck detection without an LLM (Phase 10.3, G26, G28)."""

from __future__ import annotations

import hashlib
import time
from collections import deque
from dataclasses import dataclass
from typing import Deque, Optional, Tuple


@dataclass
class ScreenEvent:
    kind: str  # SCREEN_CHANGED | SCREEN_SETTLED | SCREEN_STUCK
    ts: float
    frame_hash: str


class ScreenDiffTracker:
    """
    Pure-Python change/settle/stuck detector operating on raw bytes or downscaled frames.
    Zero LLM calls; replaces fixed sleeps with settled checks.
    """

    def __init__(self, settle_ms: int = 300, stuck_seconds: float = 8.0, buffer_size: int = 10):
        self.settle_s = max(0.05, settle_ms / 1000.0)
        self.stuck_s = max(0.5, stuck_seconds)
        self.buffer: Deque[Tuple[float, str, bytes]] = deque(maxlen=buffer_size)
        self._last_hash: Optional[str] = None
        self._last_change_ts: float = 0.0
        self._settled_emitted = False
        self._stuck_emitted = False

    def push_frame(self, frame_bytes: bytes, ts: Optional[float] = None) -> Optional[ScreenEvent]:
        now = ts if ts is not None else time.time()
        fhash = hashlib.sha1(frame_bytes).hexdigest()[:16]
        self.buffer.append((now, fhash, frame_bytes))

        if self._last_hash is None or fhash != self._last_hash:
            self._last_hash = fhash
            self._last_change_ts = now
            self._settled_emitted = False
            self._stuck_emitted = False
            return ScreenEvent("SCREEN_CHANGED", now, fhash)

        idle_s = now - self._last_change_ts
        if not self._settled_emitted and idle_s >= self.settle_s:
            self._settled_emitted = True
            return ScreenEvent("SCREEN_SETTLED", now, fhash)
        if not self._stuck_emitted and idle_s >= self.stuck_s:
            self._stuck_emitted = True
            return ScreenEvent("SCREEN_STUCK", now, fhash)
        return None
