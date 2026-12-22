"""Local faster-whisper Speech-to-Text engine (no cloud STT fallback)."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Optional

import numpy as np

from jarvis2.config import load_config, resolve_path


class WhisperSTT:
    """
    Real-time local Whisper Speech-to-Text for Jarvis 2.0.
    Uses faster-whisper (int8 on CPU) loaded from local models/whisper when available.
    """

    def __init__(self, model_size: Optional[str] = None, config: Optional[dict] = None):
        cfg = config if config is not None else load_config()
        speech_cfg = cfg.get("speech", {})
        self.model_size = model_size or speech_cfg.get("stt_model", "base")
        self.model_dir: Path = resolve_path(speech_cfg.get("stt_model_dir", "models/whisper"))
        self.model = None
        self._ready = threading.Event()
        self._failed = False
        t = threading.Thread(target=self._load_model, daemon=True)
        t.start()

    def _load_model(self):
        time.sleep(1)
        try:
            os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
            os.environ.setdefault("OMP_NUM_THREADS", "1")
            os.environ.setdefault("MKL_NUM_THREADS", "1")

            from faster_whisper import WhisperModel

            model_target = str(self.model_dir) if (self.model_dir.exists() and any(self.model_dir.iterdir())) else self.model_size
            print(f"DEBUG [WhisperSTT]: Loading local faster-whisper ({model_target}, int8, cpu_threads=1)...")
            self.model = WhisperModel(
                model_target,
                device="cpu",
                compute_type="int8",
                cpu_threads=1,
                num_workers=1,
                local_files_only=self.model_dir.exists() and any(self.model_dir.iterdir()),
            )
            print("DEBUG [WhisperSTT]: Whisper loaded successfully.")
            self._failed = False
        except Exception as e:
            print(f"WARNING [WhisperSTT]: Local Whisper failed to load ({e}).")
            self.model = None
            self._failed = True
        finally:
            self._ready.set()

    def wait_until_ready(self, timeout: float = 90) -> bool:
        return self._ready.wait(timeout=timeout)

    @property
    def is_ready(self) -> bool:
        return self._ready.is_set()

    def transcribe(self, audio_data: np.ndarray) -> str:
        if not self._ready.is_set():
            self._ready.wait(timeout=90)
        if not self.model or self._failed:
            return ""
        try:
            prompt = (
                "I am JARVIS. Commands: open, search, click, scroll, play, pause, "
                "resume, stop, cancel, read, write, edit, research, status, yes, no."
            )
            segments, _ = self.model.transcribe(
                audio_data,
                beam_size=5,
                language="en",
                initial_prompt=prompt,
                vad_filter=False,
            )
            text = "".join(s.text for s in segments).strip()
            if text:
                print(f"DEBUG [WhisperSTT]: '{text}'")
            return text
        except Exception as e:
            print(f"ERROR [WhisperSTT]: Transcription error: {e}")
            return ""
