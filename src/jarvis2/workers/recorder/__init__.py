"""RecorderManager with auto backend fallback chain, QA, disk guard, and silent-speaker lease."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from jarvis2.config import get_allowed_roots, get_recording_root, load_config
from jarvis2.core.leases import LeaseManager
from jarvis2.workers.recorder.base import RecordingResult, RecordSpec
from jarvis2.workers.recorder.ffmpeg_screen import FFmpegScreenRecorder
from jarvis2.workers.recorder.media_element import MediaElementRecorder
from jarvis2.workers.recorder.naming import build_recording_path, check_disk_space_ok
from jarvis2.workers.recorder.qa import probe_recording


class RecorderManager:
    def __init__(
        self,
        browser_session=None,
        *,
        config: Optional[Dict[str, Any]] = None,
        lease_manager: Optional[LeaseManager] = None,
        voice_worker=None,
    ):
        cfg = config if config is not None else load_config()
        self.rec_cfg = cfg.get("recording", {})
        self.recording_root = get_recording_root(cfg)
        self.allowed_roots = get_allowed_roots(cfg)
        self.min_free_gb = float(self.rec_cfg.get("min_free_gb", 10.0))
        self.duration_tolerance = float(self.rec_cfg.get("duration_tolerance", 0.05))
        self.browser_session = browser_session
        self.leases = lease_manager
        self.voice_worker = voice_worker

        self._media_backend = MediaElementRecorder(browser_session) if browser_session is not None else None
        self._screen_backend = FFmpegScreenRecorder()
        self._active_backend = None
        self._active_spec: Optional[RecordSpec] = None
        self._active_id: Optional[str] = None

    @property
    def is_recording(self) -> bool:
        return self._active_backend is not None

    async def start(
        self,
        *,
        course_slug: str = "capture",
        lesson_ordinal: int = 1,
        lesson_title: str = "lesson",
        backend: str = "auto",
        expected_duration_s: Optional[float] = None,
    ) -> Dict[str, Any]:
        if self._active_backend is not None:
            raise RuntimeError("A recording is already active.")

        out_path = build_recording_path(
            course_slug, lesson_ordinal, lesson_title,
            recording_root=self.recording_root, allowed_roots=self.allowed_roots,
        )
        ok, free_gb = check_disk_space_ok(out_path.parent, self.min_free_gb)
        if not ok:
            raise RuntimeError(f"disk_low: {free_gb:.1f} GB free < {self.min_free_gb:.1f} GB minimum.")

        spec = RecordSpec(
            output_path=out_path,
            course_slug=course_slug,
            lesson_ordinal=lesson_ordinal,
            lesson_title=lesson_title,
            backend=backend,
            expected_duration_s=expected_duration_s,
            segment_seconds=int(self.rec_cfg.get("segment_seconds", 300)),
            audio_device=str(self.rec_cfg.get("audio_device", "")),
        )

        # Hold silent mode on VoiceWorker to avoid TTS self-contamination (G18)
        if self.voice_worker is not None and hasattr(self.voice_worker, "set_silent"):
            self.voice_worker.set_silent(True)

        candidates = []
        if backend == "media_element" and self._media_backend:
            candidates = [self._media_backend]
        elif backend == "ffmpeg_screen":
            candidates = [self._screen_backend]
        else:
            if self._media_backend is not None:
                candidates.append(self._media_backend)
            candidates.append(self._screen_backend)

        last_err: Optional[Exception] = None
        for b in candidates:
            try:
                rid = await b.start(spec)
                self._active_backend = b
                self._active_spec = spec
                self._active_id = rid
                return {"recording_id": rid, "backend": b.name, "path": str(out_path), "free_gb": free_gb}
            except Exception as e:
                last_err = e

        if self.voice_worker is not None and hasattr(self.voice_worker, "set_silent"):
            self.voice_worker.set_silent(False)
        raise RuntimeError(f"All recording backends failed: {last_err}")

    async def status(self) -> Dict[str, Any]:
        if self._active_backend is None:
            return {"recording": False}
        return await self._active_backend.status()

    async def stop(self, recording_id: Optional[str] = None) -> RecordingResult:
        if self._active_backend is None:
            return RecordingResult(recording_id=recording_id or "", backend="none", path=Path(), error="No active recording.")
        backend = self._active_backend
        spec = self._active_spec
        self._active_backend = None
        self._active_spec = None
        self._active_id = None
        try:
            res = await backend.stop(recording_id)
            if res.path and res.path.exists():
                res.qa = probe_recording(
                    res.path,
                    expected_duration_s=spec.expected_duration_s if spec else None,
                    duration_tolerance=self.duration_tolerance,
                )
            return res
        finally:
            if self.voice_worker is not None and hasattr(self.voice_worker, "set_silent"):
                self.voice_worker.set_silent(False)
