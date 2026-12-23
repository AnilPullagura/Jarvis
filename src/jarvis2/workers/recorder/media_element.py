"""In-page MediaRecorder backend streaming video.captureStream() chunks to disk (Phase 3.2)."""

from __future__ import annotations

import base64
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from jarvis2.workers.recorder.base import Recorder, RecordingResult, RecordSpec


class MediaElementRecorder(Recorder):
    name = "media_element"

    def __init__(self, browser_session):
        self.session = browser_session
        self._binding_registered = False
        self._active_id: Optional[str] = None
        self._file_handle = None
        self._spec: Optional[RecordSpec] = None
        self._output_path: Optional[Path] = None
        self._started_at: float = 0.0
        self._bytes_written: int = 0

    def _on_chunk(self, _source, b64_data: str) -> None:
        if self._file_handle is None or not b64_data:
            return
        raw = base64.b64decode(b64_data)
        self._file_handle.write(raw)
        self._file_handle.flush()
        self._bytes_written += len(raw)

    async def start(self, spec: RecordSpec) -> str:
        if self._active_id is not None:
            raise RuntimeError("MediaElementRecorder is already recording.")

        if not self._binding_registered:
            await self.session.expose_binding("__jarvisRecordChunk", self._on_chunk)
            self._binding_registered = True

        out = spec.output_path.with_suffix(".webm")
        out.parent.mkdir(parents=True, exist_ok=True)
        self._file_handle = open(out, "wb")
        self._output_path = out
        self._spec = spec
        self._bytes_written = 0
        self._started_at = time.time()
        rid = str(uuid.uuid4())
        self._active_id = rid

        res = await self.session.evaluate(
            """() => {
              const v = document.querySelector('video');
              if (!v) return { ok: false, error: 'No <video> element found' };
              const stream = (v.captureStream ? v.captureStream() : (v.mozCaptureStream ? v.mozCaptureStream() : null));
              if (!stream) return { ok: false, error: 'captureStream() unsupported' };
              const mime = MediaRecorder.isTypeSupported('video/webm;codecs=vp8,opus') ? 'video/webm;codecs=vp8,opus' : 'video/webm';
              const mr = new MediaRecorder(stream, { mimeType: mime });
              window.__jarvisMR = mr;
              mr.ondataavailable = (ev) => {
                if (ev.data && ev.data.size > 0) {
                  const reader = new FileReader();
                  reader.onloadend = () => {
                    const b64 = String(reader.result || '').split(',')[1] || '';
                    if (b64 && window.__jarvisRecordChunk) window.__jarvisRecordChunk(b64);
                  };
                  reader.readAsDataURL(ev.data);
                }
              };
              mr.start(2000);
              return { ok: true, mime };
            }"""
        )
        if not res or not res.get("ok"):
            self._cleanup_handle()
            raise RuntimeError((res or {}).get("error", "MediaRecorder failed to start"))
        return rid

    def _cleanup_handle(self) -> None:
        if self._file_handle is not None:
            try:
                self._file_handle.close()
            except Exception:
                pass
            self._file_handle = None
        self._active_id = None

    async def status(self) -> Dict[str, Any]:
        if not self._active_id:
            return {"recording": False, "backend": self.name}
        return {
            "recording": True,
            "recording_id": self._active_id,
            "backend": self.name,
            "elapsed_s": round(time.time() - self._started_at, 1),
            "size_bytes": self._bytes_written,
            "path": str(self._output_path) if self._output_path else "",
        }

    async def stop(self, recording_id: Optional[str] = None) -> RecordingResult:
        rid = self._active_id or (recording_id or "")
        out_path = self._output_path or Path()
        elapsed = time.time() - self._started_at if self._started_at else 0.0
        try:
            await self.session.evaluate(
                """() => new Promise(resolve => {
                  const mr = window.__jarvisMR;
                  if (!mr || mr.state === 'inactive') return resolve(false);
                  mr.onstop = () => resolve(true);
                  mr.stop();
                })"""
            )
        except Exception:
            pass
        self._cleanup_handle()
        size = out_path.stat().st_size if out_path.exists() else 0
        return RecordingResult(
            recording_id=rid,
            backend=self.name,
            path=out_path,
            duration_s=elapsed,
            size_bytes=size,
            segments=[out_path] if out_path.exists() else [],
        )
