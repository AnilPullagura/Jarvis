import asyncio
import os
import threading
import numpy as np
import time
from pvrecorder import PvRecorder
from jarvis2.perception.whisper_stt import WhisperSTT

class SpeechListener:
    """
    Real-time Speech Transcription Listener for Jarvis 2.0.
    Uses Faster-Whisper via WhisperSTT.
    Active ONLY in SESSION state.
    """
    def __init__(self, event_bus, stt_engine: WhisperSTT):
        self.bus = event_bus
        self.stt = stt_engine
        self.active = False
        self.running = False
        self.is_speaking = False
        self.last_speech_end_time = 0
        self.recorder = None
        self._thread = None

    async def start(self):
        self.bus.subscribe("START_SPEECH_LISTENER", self._on_start)
        self.bus.subscribe("STOP_SPEECH_LISTENER", self._on_stop)
        self.bus.subscribe("TTS_START", self._on_tts_start)
        self.bus.subscribe("TTS_DONE", self._on_tts_done)
        
        # Initialize recorder with frames suitable for Whisper processing (e.g. 512)
        self.recorder = PvRecorder(device_index=-1, frame_length=512)
        print("DEBUG [SpeechListener]: Initialized.")

    async def _on_start(self, event):
        if not self.active:
            self.active = True
            self.running = True
            if not self._thread or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run_loop, daemon=True)
                self._thread.start()

    async def _on_stop(self, event):
        self.active = False
        if self.recorder:
            self.recorder.stop()

    async def _on_tts_start(self, event):
        self.is_speaking = True

    async def _on_tts_done(self, event):
        self.is_speaking = False
        self.last_speech_end_time = asyncio.get_event_loop().time()

    def _run_loop(self):
        """Blocking capture loop with silence detection + Whisper."""
        if not self.recorder: return

        try:
            while self.running:
                if not self.active:
                    time.sleep(0.1)
                    continue

                self.recorder.start()
                
                audio_buffer = []
                last_voice_time = None
                start_time = time.time()
                timeout = 15 # Max command length
                silence_threshold = 1000 # RMS-ish threshold
                voice_found = False

                while self.running and self.active and (time.time() - start_time < timeout):
                    # Check if Jarvis started speaking during capture
                    if self.is_speaking:
                        # Wait for TTS to finish to avoid self-triggering
                        break

                    pcm = self.recorder.read()
                    audio_buffer.extend(pcm)
                    
                    # Basic silence detection
                    audio_data = np.array(pcm, dtype=np.int16)
                    rms = np.abs(audio_data).mean()
                    
                    if rms > silence_threshold:
                        last_voice_time = time.time()
                        voice_found = True
                    
                    # Logic: Wait longer for accents (archive recommendation)
                    if not voice_found and (time.time() - start_time > 6.0):
                        break
                    # 2. Silence after speech for 3.5s (Patience for thinking pauses)
                    if voice_found and last_voice_time and (time.time() - last_voice_time > 3.5):
                        break

                self.recorder.stop()

                if voice_found and len(audio_buffer) > 4000: # Min samples
                    # Normalize to float32
                    audio_np = np.array(audio_buffer, dtype=np.int16).astype(np.float32) / 32768.0
                    text = self.stt.transcribe(audio_np)
                    
                    if text:
                        # Thread-safe emit using the bus loop (REQUIRED for bg thread)
                        asyncio.run_coroutine_threadsafe(
                            self.bus.emit(self._create_event("USER_COMMAND", payload={"text": text})),
                            self.bus.loop
                        )
                
                # Small gap between listening cycles
                time.sleep(0.5)

        except Exception as e:
            print(f"ERROR [SpeechListener]: Loop error: {e}")
        finally:
            if self.recorder:
                self.recorder.stop()

    def _create_event(self, event_type, payload=None, priority=60):
        from jarvis2.core.event_bus import Event
        return Event(type=event_type, source="speech_listener", payload=payload or {}, priority=priority)

    def cleanup(self):
        if self.recorder:
            self.recorder.delete()
