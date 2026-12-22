import asyncio
import os
import threading
from pathlib import Path
from typing import Optional

import numpy as np
from pvrecorder import PvRecorder

from jarvis2.config import load_config, resolve_path


class WakeListener:
    """
    Real-time Wake Word Listener for Jarvis 2.0.
    Uses openWakeWord to detect 'Hey Jarvis' strictly from local ONNX files
    under models/openwakeword/ (no startup downloads).
    """

    def __init__(self, event_bus, config: Optional[dict] = None):
        self.bus = event_bus
        self.config = config if config is not None else load_config()
        self.active = False
        self.running = False
        self.oww_model = None
        self.recorder = None
        self._thread = None
        self.threshold = float(self.config.get("wake_word", {}).get("threshold", 0.4))

    def _resolve_model_paths(self) -> tuple[Path, Path, Path]:
        ww_cfg = self.config.get("wake_word", {})
        models_dir = resolve_path(ww_cfg.get("models_dir", "models/openwakeword"))
        wake_path = models_dir / ww_cfg.get("model_file", "hey_jarvis_v0.1.onnx")
        melspec_path = models_dir / ww_cfg.get("melspectrogram_file", "melspectrogram.onnx")
        embedding_path = models_dir / ww_cfg.get("embedding_file", "embedding_model.onnx")
        return wake_path, melspec_path, embedding_path

    async def start(self):
        self.bus.subscribe("START_WAKE_LISTENER", self._on_start)
        self.bus.subscribe("STOP_WAKE_LISTENER", self._on_stop)

        try:
            from openwakeword.model import Model

            wake_path, melspec_path, embedding_path = self._resolve_model_paths()
            missing = [str(p) for p in (wake_path, melspec_path, embedding_path) if not p.exists()]
            if missing:
                print(
                    f"ERROR [WakeListener]: Missing local openWakeWord model file(s): {', '.join(missing)}. "
                    "Startup will not download models automatically.",
                    flush=True,
                )
                return

            print(f"DEBUG [WakeListener]: Loading local openWakeWord model from {wake_path}...")
            kwargs = {
                "wakeword_models": [str(wake_path)],
                "inference_framework": "onnx",
            }
            # Pass local feature extractor paths when supported by openwakeword
            try:
                self.oww_model = Model(
                    wakeword_models=[str(wake_path)],
                    melspec_model_path=str(melspec_path),
                    embedding_model_path=str(embedding_path),
                    inference_framework="onnx",
                )
            except TypeError:
                self.oww_model = Model(**kwargs)

            self.recorder = PvRecorder(device_index=-1, frame_length=1280)
            print("DEBUG [WakeListener]: Initialized from local models.")
        except Exception as e:
            print(f"ERROR [WakeListener]: Initialization failed: {e}")

    async def _on_start(self, event):
        if not self.active and self.oww_model and self.recorder:
            self.active = True
            self.running = True
            if not self._thread or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run_loop, daemon=True)
                self._thread.start()

    async def _on_stop(self, event):
        self.active = False
        self.running = False
        if self.recorder:
            try:
                self.recorder.stop()
            except Exception:
                pass

    def _run_loop(self):
        """Blocking listener loop in dedicated thread."""
        if not self.oww_model or not self.recorder:
            return

        try:
            self.recorder.start()
            while self.running:
                pcm = self.recorder.read()
                audio_data = np.array(pcm, dtype=np.int16)
                prediction = self.oww_model.predict(audio_data)

                for mdl, score in prediction.items():
                    if score > 0.1:
                        print(f"DEBUG [WakeListener]: Wake word score for {mdl}: {score:.3f}")

                    if score > self.threshold:
                        print(f"[*] WAKE WORD DETECTED! (Score: {score:.3f})")
                        asyncio.run_coroutine_threadsafe(
                            self.bus.emit(self._create_event("WAKE_WORD_DETECTED")),
                            self.bus.loop,
                        )
                        self.recorder.stop()
                        self.active = False
                        self.running = False
                        self.oww_model.reset()
                        break

        except Exception as e:
            print(f"ERROR [WakeListener]: Loop error: {e}")
        finally:
            if self.recorder:
                try:
                    self.recorder.stop()
                except Exception:
                    pass

    def _create_event(self, event_type, payload=None, priority=100):
        from jarvis2.core.event_bus import Event
        return Event(type=event_type, source="wake_listener", payload=payload or {}, priority=priority)

    def cleanup(self):
        self.active = False
        self.running = False
        if self.recorder:
            try:
                self.recorder.delete()
            except Exception:
                pass
            self.recorder = None
