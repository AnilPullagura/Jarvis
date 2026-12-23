"""Live steering Inbox and Stagnation/Budget guards (Phase 2.8, 2.9, 2.11)."""

from __future__ import annotations

import json
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Optional, Tuple


@dataclass
class InboxMessage:
    text: str
    ts: float = field(default_factory=time.time)


class TaskInbox:
    """Thread/async-safe queue of live user corrections drained at every step boundary."""

    def __init__(self):
        self._items: Deque[InboxMessage] = deque()

    def push(self, text: str) -> None:
        cleaned = (text or "").strip()
        if cleaned:
            self._items.append(InboxMessage(text=cleaned))

    def drain(self) -> List[str]:
        out: List[str] = []
        while self._items:
            out.append(self._items.popleft().text)
        return out

    def has_messages(self) -> bool:
        return bool(self._items)


class StagnationDetector:
    """Detects unchanged state_hash streaks and A-B-A-B oscillation loops (G8)."""

    def __init__(self, window: int = 5):
        self.window = max(3, int(window))
        self._history: Deque[Tuple[str, str, str]] = deque(maxlen=max(self.window * 2, 10))

    def record(self, tool: str, args: Dict[str, Any], state_hash: str) -> Optional[str]:
        args_sig = json.dumps(args, sort_keys=True)[:120]
        self._history.append((tool, args_sig, state_hash or ""))
        if len(self._history) >= self.window:
            recent = list(self._history)[-self.window :]
            hashes = [h for _, _, h in recent if h]
            if len(hashes) == self.window and len(set(hashes)) == 1:
                return f"State unchanged across last {self.window} actions."
        if len(self._history) >= 4:
            a, b, c, d = list(self._history)[-4:]
            if (a[0], a[1]) == (c[0], c[1]) and (b[0], b[1]) == (d[0], d[1]) and (a[0], a[1]) != (b[0], b[1]):
                return f"Detected A-B-A-B loop between '{a[0]}' and '{b[0]}'."
        return None

    def reset(self) -> None:
        self._history.clear()


@dataclass
class TaskBudget:
    max_task_hours: float = 12.0
    start_time: float = field(default_factory=time.time)
    llm_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0

    def is_expired(self) -> bool:
        return (time.time() - self.start_time) >= self.max_task_hours * 3600.0
