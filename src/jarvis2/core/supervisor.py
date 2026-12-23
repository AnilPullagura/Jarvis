"""Process supervisor watching heartbeat file with exponential backoff restarts (Phase 9.1)."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional

from jarvis2.config import resolve_path


def write_heartbeat(heartbeat_path: Optional[Path] = None) -> None:
    p = heartbeat_path or resolve_path("logs/heartbeat")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(str(time.time()), encoding="utf-8")


class Supervisor:
    def __init__(
        self,
        command: Optional[List[str]] = None,
        *,
        heartbeat_path: Optional[Path] = None,
        stale_seconds: float = 30.0,
        max_restarts_per_hour: int = 5,
    ):
        self.command = command or [sys.executable, "run_jarvis.py"]
        self.heartbeat_path = heartbeat_path or resolve_path("logs/heartbeat")
        self.stale_seconds = stale_seconds
        self.max_restarts_per_hour = max_restarts_per_hour
        self._restart_times: List[float] = []

    def is_heartbeat_stale(self) -> bool:
        if not self.heartbeat_path.exists():
            return False
        try:
            last = float(self.heartbeat_path.read_text(encoding="utf-8").strip())
            return (time.time() - last) > self.stale_seconds
        except Exception:
            return False

    def run_forever(self) -> None:
        backoff = 2.0
        while True:
            now = time.time()
            self._restart_times = [t for t in self._restart_times if now - t < 3600]
            if len(self._restart_times) >= self.max_restarts_per_hour:
                print(f"ERROR [Supervisor]: Exceeded {self.max_restarts_per_hour} restarts/hour. Stopping.")
                return
            write_heartbeat(self.heartbeat_path)
            proc = subprocess.Popen(self.command, shell=False)
            self._restart_times.append(time.time())
            while proc.poll() is None:
                time.sleep(5)
                if self.is_heartbeat_stale():
                    print("WARNING [Supervisor]: Heartbeat stale; terminating child for restart.")
                    proc.terminate()
                    break
            code = proc.wait()
            if code == 0:
                return
            print(f"WARNING [Supervisor]: Backend exited with {code}. Restarting in {backoff:.0f}s...")
            time.sleep(backoff)
            backoff = min(backoff * 2.0, 60.0)


if __name__ == "__main__":
    Supervisor().run_forever()
