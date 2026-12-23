"""Local-only VoiceWorker using Piper TTS with offline Windows Speech fallback."""

from __future__ import annotations

import asyncio
import os
import queue
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Optional

from jarvis2.config import load_config, resolve_path


class VoiceWorker:
    """
    Voice output worker.
    Prefers local Piper TTS (configured voice under models/piper/).
    Falls back offline to Windows System.Speech / pyttsx3 (no cloud TTS).
    """

    def __init__(self, event_bus, config: Optional[dict] = None):
        self.bus = event_bus
        cfg = config if config is not None else load_config()
        speech_cfg = cfg.get("speech", {})
        self.tts_engine = str(speech_cfg.get("tts_engine", "piper")).lower()
        self.piper_voice_path: Path = resolve_path(
            speech_cfg.get("piper_voice_path", "models/piper/en_US-lessac-medium.onnx")
        )
        self.speech_queue: "queue.Queue[Optional[str]]" = queue.Queue()
        self._running = False
        self._thread = None
        self.last_message = ""
        self.last_speech_time = 0.0
        self.conversation_mode = False
        self.silent_mode = False
        self._piper_voice = None

    def set_silent(self, enabled: bool) -> None:
        """Suppress audible TTS (e.g. while recording) so narration never contaminates capture (G18)."""
        self.silent_mode = bool(enabled)

    async def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._speech_loop, daemon=True)
        self._thread.start()

        self.bus.subscribe("SPEAK", self._on_manual_speak)
        self.bus.subscribe("TTS_SPEAK", self._on_manual_speak)
        self.bus.subscribe("TASK_STARTED", self._on_task_started)
        self.bus.subscribe("TASK_PROGRESS", self._on_task_progress)
        self.bus.subscribe("TASK_COMPLETED", self._on_task_completed)
        self.bus.subscribe("TASK_FAILED", self._on_task_failed)
        self.bus.subscribe("SYSTEM_IDLE", self._on_system_idle)
        self.bus.subscribe("INTERRUPT_TRIGGERED", self._on_interrupt)
        self.bus.subscribe("STATE_CHANGED", self._on_state_changed)
        self.bus.subscribe("MODE_CHANGED", self._on_mode_changed)

    async def stop(self):
        self._running = False
        self.speech_queue.put(None)

    async def _on_manual_speak(self, event):
        message = event.payload.get("message") or event.payload.get("text")
        if message:
            self._enqueue(str(message))

    async def _on_mode_changed(self, event):
        self.conversation_mode = bool(event.payload.get("conversation_mode", False))

    async def _on_state_changed(self, event):
        if self.conversation_mode:
            return
        state = event.payload.get("state")
        if state == "SESSION":
            self._enqueue("I'm listening.")
        elif state == "DORMANT":
            self._enqueue("Awaiting your next command.")

    async def _on_task_started(self, event):
        if self.conversation_mode:
            return
        action = event.payload.get("action", "I'll take care of that.")
        self._enqueue(str(action))

    async def _on_task_progress(self, event):
        if self.conversation_mode:
            return
        self._enqueue("I'm still working on that.")

    async def _on_task_completed(self, event):
        if self.conversation_mode:
            return
        msg = event.payload.get("message", "I've finished that for you.")
        self._enqueue(str(msg))

    async def _on_task_failed(self, event):
        reason = event.payload.get("reason", "Something went wrong with that request.")
        self._enqueue(str(reason))

    async def _on_system_idle(self, event):
        self._enqueue("Awaiting your next command.")

    async def _on_interrupt(self, event):
        self._enqueue("Alright, I've cancelled that.")

    def _enqueue(self, message: str):
        if self.silent_mode:
            print(f'VOICE (Muted during recording): "{message}"')
            return
        now = time.time()
        if message == self.last_message and (now - self.last_speech_time) < 2.0:
            return
        self.speech_queue.put(message)
        self.last_message = message
        self.last_speech_time = now

    def _emit_tts_event(self, event_type: str, text: str = ""):
        if hasattr(self.bus, "loop") and self.bus.loop:
            from jarvis2.core.event_bus import Event
            payload = {"message": text} if text else {}
            self.bus.loop.call_soon_threadsafe(
                lambda: asyncio.create_task(
                    self.bus.emit(Event(type=event_type, source="voice_worker", payload=payload, priority=100))
                )
            )

    def _speak_piper(self, msg: str) -> bool:
        if not self.piper_voice_path.exists():
            return False
        wav_path: Optional[str] = None
        try:
            from piper import PiperVoice
            import pygame

            if self._piper_voice is None:
                self._piper_voice = PiperVoice.load(str(self.piper_voice_path))

            fd, wav_path = tempfile.mkstemp(prefix="jarvis_piper_", suffix=".wav")
            os.close(fd)
            with wave.open(wav_path, "wb") as wav_file:
                self._piper_voice.synthesize_wav(msg, wav_file)

            self._emit_tts_event("TTS_START", msg)
            print(f'VOICE (Piper): "{msg}"')

            if not pygame.mixer.get_init():
                pygame.mixer.init()
            pygame.mixer.music.load(wav_path)
            pygame.mixer.music.play()
            while pygame.mixer.music.get_busy() and self._running:
                time.sleep(0.05)
            pygame.mixer.music.unload()
            return True
        except Exception as e:
            print(f"WARNING [VoiceWorker]: Piper TTS failed: {e}")
            return False
        finally:
            if wav_path and os.path.exists(wav_path):
                try:
                    os.remove(wav_path)
                except Exception:
                    pass

    def _speak_offline_fallback(self, msg: str) -> None:
        self._emit_tts_event("TTS_START", msg)
        print(f'VOICE (Offline fallback): "{msg}"')
        if os.name == "nt":
            try:
                clean_msg = msg.replace("'", "''")
                ps_command = (
                    "Add-Type -AssemblyName System.Speech; "
                    f"(New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak('{clean_msg}')"
                )
                subprocess.run(["powershell", "-Command", ps_command], capture_output=True, timeout=30, shell=False)
                return
            except Exception as e:
                print(f"WARNING [VoiceWorker]: System.Speech fallback failed: {e}")
        try:
            import pyttsx3
            engine = pyttsx3.init()
            engine.say(msg)
            engine.runAndWait()
        except Exception as e:
            print(f"WARNING [VoiceWorker]: pyttsx3 fallback failed: {e}")

    def _speech_loop(self):
        while self._running:
            try:
                msg = self.speech_queue.get(timeout=1.0)
            except queue.Empty:
                continue
            if msg is None:
                break

            spoken = False
            if self.tts_engine == "piper":
                spoken = self._speak_piper(msg)
            if not spoken:
                self._speak_offline_fallback(msg)

            self._emit_tts_event("TTS_DONE")
            self.speech_queue.task_done()
            time.sleep(0.2)
