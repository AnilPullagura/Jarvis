"""ffmpeg desktop segmented MKV capture backend (Phase 3.2)."""

from __future__ import annotations

import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from jarvis2.core.startup_check import find_ffmpeg_binary
from jarvis2.workers.recorder.base import Recorder, RecordingResult, RecordSpec


class FFmpegScreenRecorder(Recorder):
    name = "ffmpeg_screen"

    def __init__(self):
        self._proc: Optional[subprocess.Popen] = None
        self._active_id: Optional[str] = None
        self._spec: Optional[RecordSpec] = None
        self._started_at: float = 0.0
        self._segment_dir: Optional[Path] = None

    async def start(self, spec: RecordSpec) -> str:
        ffmpeg = find_ffmpeg_binary()
        if not ffmpeg:
            raise RuntimeError("ffmpeg binary not found.")
        if self._proc is not None and self._proc.poll() is None:
            raise RuntimeError("FFmpegScreenRecorder is already running.")

        spec.output_path.parent.mkdir(parents=True, exist_ok=True)
        seg_dir = spec.output_path.parent / f".segments_{spec.output_path.stem}"
        seg_dir.mkdir(parents=True, exist_ok=True)
        seg_pattern = str(seg_dir / "part_%04d.mkv")

        cmd: List[str] = [ffmpeg, "-y", "-f", "gdigrab", "-framerate", "15", "-i", "desktop"]
        if spec.audio_device:
            cmd.extend(["-f", "dshow", "-i", f"audio={spec.audio_device}"])
        cmd.extend(
            [
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26",
                "-f", "segment", "-segment_time", str(spec.segment_seconds), "-reset_timestamps", "1",
                seg_pattern,
            ]
        )
        self._proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, shell=False)
        self._active_id = str(uuid.uuid4())
        self._spec = spec
        self._started_at = time.time()
        self._segment_dir = seg_dir
        return self._active_id

    async def status(self) -> Dict[str, Any]:
        if not self._proc or self._proc.poll() is not None:
            return {"recording": False, "backend": self.name}
        total_bytes = sum(p.stat().st_size for p in self._segment_dir.glob("*.mkv")) if self._segment_dir and self._segment_dir.exists() else 0
        return {
            "recording": True,
            "recording_id": self._active_id,
            "backend": self.name,
            "elapsed_s": round(time.time() - self._started_at, 1),
            "size_bytes": total_bytes,
        }

    async def stop(self, recording_id: Optional[str] = None) -> RecordingResult:
        rid = self._active_id or (recording_id or "")
        spec = self._spec
        elapsed = time.time() - self._started_at if self._started_at else 0.0
        if self._proc is not None and self._proc.poll() is None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.write(b"q\n")
                    self._proc.stdin.flush()
                self._proc.wait(timeout=10)
            except Exception:
                self._proc.terminate()
        self._proc = None
        self._active_id = None

        segments = sorted(self._segment_dir.glob("*.mkv")) if self._segment_dir and self._segment_dir.exists() else []
        out_path = spec.output_path if spec else Path()
        ffmpeg = shutil.which("ffmpeg") or find_ffmpeg_binary()
        if segments and ffmpeg and out_path:
            list_file = self._segment_dir / "concat.txt"
            list_file.write_text("\n".join(f"file '{s.resolve()}'" for s in segments), encoding="utf-8")
            subprocess.run(
                [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(list_file), "-c", "copy", str(out_path)],
                capture_output=True, timeout=120, shell=False,
            )
        size = out_path.stat().st_size if out_path.exists() else sum(s.stat().st_size for s in segments)
        return RecordingResult(recording_id=rid, backend=self.name, path=out_path, duration_s=elapsed, size_bytes=size, segments=segments)
