import threading

class CancelToken:
    """
    Thread-safe global cancel token for Jarvis 2.0.
    Allows workers to check if a task has been aborted.
    """
    def __init__(self):
        self._cancelled = False
        self._lock = threading.Lock()

    def cancel(self):
        with self._lock:
            self._cancelled = True

    def reset(self):
        with self._lock:
            self._cancelled = False

    def is_cancelled(self) -> bool:
        with self._lock:
            return self._cancelled

# Global instance
token = CancelToken()
