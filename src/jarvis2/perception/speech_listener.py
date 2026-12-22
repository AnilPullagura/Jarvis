"""Continuous VAD speech listener with TTS echo suppression."""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Optional

import numpy as np

from jarvis2.config import load_config
from jarvis2.core.command_router import is_echo
from jarvis2.perception.whisper_stt import WhisperSTT


class SpeechListener:
    """
    Real-time Speech Transcription Listener for Jarvis 2.0.
    - Stays active during running tasks and during TTS playback (configurable).
    - Uses voice activity detection (energy hysteresis) instead of a fixed 15s cutoff,
      with a 60-second safety cap.
    - Suppresses Jarvis's own TTS speech by comparing recognized text against spoken text.
    """

    def __init__(self, event_bus, stt_engine: WhisperSTT, config: Optional[dict] = None):
        self.bus = event_bus
        self.stt = stt_engine
        cfg = config if config is not None else load_config()
        speech_cfg = cfg.get("speech", {})
        self.listen_during_tts = bool(speech_cfg.get("listen_during_tts", True))
        self.listen_during_tasks = bool(speech_cfg.get("listen_during_tasks", True))
        self.max_command_seconds = float(speech_cfg.get("max_command_seconds", 60))

        self.active = False
        self.running = False
        self.is_speaking = False
        self._current_tts_text = ""
        self._last_tts_text = ""
        self._last_speech_end_time = 0.0
        self.recorder = None
        self._thread = None

    async def start(self):
        self.bus.subscribe("START_SPEECH_LISTENER", self._on_start)
        self.bus.subscribe("STOP_SPEECH_LISTENER", self._on_stop)
        self.bus.subscribe("TTS_START", self._on_tts_start)
        self.bus.subscribe("TTS_DONE", self._on_tts_done)

        try:
            from pvrecorder import PvRecorder
            self.recorder = PvRecorder(device_index=-1, frame_length=512)
        except Exception as e:
            print(f"WARNING [SpeechListener]: Recorder unavailable: {e}")
            self.recorder = None
        print("DEBUG [SpeechListener]: Initialized.")

    async def _on_start(self, event):
        if not self.active and self.recorder is not None:
            self.active = True
            self.running = True
            if not self._thread or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run_loop, daemon=True)
                self._thread.start()

    async def _on_stop(self, event):
        if self.listen_during_tasks:
            # Keep active only when explicitly forced off via payload={"force": True}
            if not event.payload.get("force", False):
                return
        self.active = False
        if self.recorder:
            try:
                self.recorder.stop()
            except Exception:
                pass

    async def _on_tts_start(self, event):
        self.is_speaking = True
        self._current_tts_text = str(event.payload.get("message", ""))

    async def _on_tts_done(self, event):
        self.is_speaking = False
        self._last_tts_text = self._current_tts_text
        self._current_tts_text = ""
        self._last_speech_end_time = time.time()

    def _should_discard_echo(self, text: str) -> bool:
        if self._current_tts_text and is_echo(text, self._current_tts_text):
            return True
        # Guard against tail echo within 2 seconds after TTS stops
        if self._last_tts_text and (time.time() - self._last_speech_end_time) < 2.0:
            if is_echo(text, self._last_tts_text):
                return True
        return False

    def _run_loop(self):
        if not self.recorder:
            return

        try:
            while self.running:
                if not self.active:
                    time.sleep(0.1)
                    continue

                self.recorder.start()

                audio_buffer = []
                last_voice_time = None
                start_time = time.time()
                voice_found = False
                # Adaptive noise floor estimate
                noise_floor = 250.0
                onset_threshold = 900.0
                release_threshold = 650.0

                while self.running and self.active and (time.time() - start_time < self.max_command_seconds):
                    if self.is_speaking and not self.listen_during_tts:
                        break

                    pcm = self.recorder.read()
                    audio_data = np.array(pcm, dtype=np.int16)
                    rms = float(np.abs(audio_data).mean())

                    if not voice_found:
                        # Update noise floor smoothly while waiting for speech
                        noise_floor = 0.95 * noise_floor + 0.05 * rms
                        onset_threshold = max(850.0, noise_floor * 3.0)
                        release_threshold = max(600.0, noise_floor * 2.0)

                    if (not voice_found and rms > onset_threshold) or (voice_found and rms > release_threshold):
                        last_voice_time = time.time()
                        voice_found = True

                    if voice_found:
                        audio_buffer.extend(pcm)

                    # End utterance after silence post-speech (VAD boundary)
                    if voice_found and last_voice_time and (time.time() - last_voice_time > 1.8):
                        break
                    # Idle cycle rollover when no speech started
                    if not voice_found and (time.time() - start_time > 6.0):
                        break

                self.recorder.stop()

                if voice_found and len(audio_buffer) > 4000:
                    audio_np = np.array(audio_buffer, dtype=np.int16).astype(np.float32) / 32768.0
                    text = self.stt.transcribe(audio_np)

                    if text and not self._should_discard_echo(text):
                        asyncio.run_coroutine_threadsafe(
                            self.bus.emit(self._create_event("USER_COMMAND", payload={"text": text})),
                            self.bus.loop,
                        )
                    elif text:
                        print(f"DEBUG [SpeechListener]: Suppressed TTS echo: '{text}'")

                time.sleep(0.1)

        except Exception as e:
            print(f"ERROR [SpeechListener]: Loop error: {e}")
        finally:
            if self.recorder:
                try:
                    self.recorder.stop()
                except Exception:
                    pass

    def _create_event(self, event_type, payload=None, priority=60):
        from jarvis2.core.event_bus import Event
        return Event(type=event_type, source="speech_listener", payload=payload or {}, priority=priority)

    def cleanup(self):
        self.active = False
        self.running = False
        if self.recorder:
            try:
                self.recorder.delete()
            except Exception:
                pass
            self.recorder = None
