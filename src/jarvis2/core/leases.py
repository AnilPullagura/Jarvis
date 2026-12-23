"""Named resource lease manager for concurrent foreground + background execution (G19)."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Dict, List, Optional, Set

ALL_LEASES = ("browser_page", "recorder", "speaker", "microphone")


class LeaseManager:
    """
    Coordinates exclusive ownership of browser_page, recorder, speaker, and microphone.
    Non-conflicting tasks (e.g. 'open calculator' while recording) run without blocking.
    """

    def __init__(self):
        self._locks: Dict[str, asyncio.Lock] = {name: asyncio.Lock() for name in ALL_LEASES}
        self._holders: Dict[str, str] = {}

    def get_holder(self, lease_name: str) -> Optional[str]:
        return self._holders.get(lease_name)

    def is_locked(self, lease_name: str) -> bool:
        lock = self._locks.get(lease_name)
        return bool(lock and lock.locked())

    def snapshot(self) -> Dict[str, Optional[str]]:
        return {name: self._holders.get(name) for name in ALL_LEASES}

    @asynccontextmanager
    async def acquire(self, leases: List[str], owner: str, timeout: float = 0.0):
        # Always acquire in sorted order to avoid deadlocks
        ordered = sorted({l for l in leases if l in self._locks})
        acquired: List[str] = []
        try:
            for name in ordered:
                lock = self._locks[name]
                if timeout > 0:
                    await asyncio.wait_for(lock.acquire(), timeout=timeout)
                else:
                    await lock.acquire()
                self._holders[name] = owner
                acquired.append(name)
            yield acquired
        finally:
            for name in reversed(acquired):
                self._holders.pop(name, None)
                self._locks[name].release()

    def conflicts(self, requested: List[str]) -> Set[str]:
        return {name for name in requested if name in self._locks and self._locks[name].locked()}
