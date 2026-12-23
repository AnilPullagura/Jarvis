"""Windows sleep/lock inhibitor using SetThreadExecutionState (Phase 3.5)."""

from __future__ import annotations

import os

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002


class KeepAwake:
    """Context manager preventing system sleep/display off during unattended course runs."""

    def __init__(self, display: bool = True):
        self.display = display
        self._active = False

    def __enter__(self) -> "KeepAwake":
        if os.name == "nt":
            try:
                import ctypes
                flags = ES_CONTINUOUS | ES_SYSTEM_REQUIRED | (ES_DISPLAY_REQUIRED if self.display else 0)
                ctypes.windll.kernel32.SetThreadExecutionState(flags)
                self._active = True
            except Exception:
                self._active = False
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if os.name == "nt" and self._active:
            try:
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
            except Exception:
                pass
            self._active = False
