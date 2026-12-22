"""Thread-safe cancellation tokens for Jarvis 2.0 (global legacy + per-task)."""

import threading


class CancelToken:
    """
    Thread-safe cancellation token.
    Each task should receive its own CancelToken instance so cancelling one task
    never permanently poisons unrelated future tasks.
    """

    def __init__(self):
        self._cancelled = False
        self._lock = threading.Lock()
        self._reason: str = ""

    def cancel(self, reason: str = "Cancelled by user."):
        with self._lock:
            self._cancelled = True
            self._reason = reason

    def reset(self):
        with self._lock:
            self._cancelled = False
            self._reason = ""

    def is_cancelled(self) -> bool:
        with self._lock:
            return self._cancelled

    @property
    def reason(self) -> str:
        with self._lock:
            return self._reason


def create_task_token() -> CancelToken:
    """Create an isolated cancellation token for a single task."""
    return CancelToken()


# Legacy global instance retained for backwards compatibility with older callers.
token = CancelToken()
