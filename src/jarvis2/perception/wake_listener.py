import asyncio
import os
import threading
import numpy as np
from pvrecorder import PvRecorder
from openwakeword.model import Model

class WakeListener:
    """
    Real-time Wake Word Listener for Jarvis 2.0.
    Uses openWakeWord to detect 'Hey Jarvis'.
    Active ONLY in DORMANT state.
    """
    def __init__(self, event_bus):
        self.bus = event_bus
        self.active = False
        self.running = False
        self.oww_model = None
        self.recorder = None
        self._thread = None

    async def start(self):
        self.bus.subscribe("START_WAKE_LISTENER", self._on_start)
        self.bus.subscribe("STOP_WAKE_LISTENER", self._on_stop)
        
        try:
            print("DEBUG [WakeListener]: Loading openWakeWord 'hey_jarvis' model...")
            from openwakeword.utils import download_models
            download_models(model_names=["hey_jarvis_v0.1"])
            self.oww_model = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
            # PvRecorder defaults to 16000Hz, ideal chunk for OWW is 1280
            self.recorder = PvRecorder(device_index=-1, frame_length=1280)
            print("DEBUG [WakeListener]: Initialized.")
        except Exception as e:
            print(f"ERROR [WakeListener]: Initialization failed: {e}")

    async def _on_start(self, event):
        if not self.active:
            self.active = True
            self.running = True
            if not self._thread or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run_loop, daemon=True)
                self._thread.start()

    async def _on_stop(self, event):
        self.active = False
        self.running = False
        if self.recorder:
            self.recorder.stop()

    def _run_loop(self):
        """Blocking listener loop in dedicated thread."""
        if not self.oww_model or not self.recorder:
            return

        try:
            self.recorder.start()
            while self.running:
                pcm = self.recorder.read()
                # openWakeWord expects 16-bit PCM numpy array
                audio_data = np.array(pcm, dtype=np.int16)
                prediction = self.oww_model.predict(audio_data)
                
                # Model name might be something like 'hey_jarvis_v0.1', we check the score
                for mdl, score in prediction.items():
                    if score > 0.1: # Print debug for anything slightly resembling the wake word
                        print(f"DEBUG [WakeListener]: Wake word score for {mdl}: {score:.3f}")
                    
                    if score > 0.4: # Lowered threshold slightly to 0.4 for easier triggering
                        print(f"[*] WAKE WORD DETECTED! (Score: {score:.3f})")
                        # Thread-safe emit using the bus loop (REQUIRED for bg thread)
                        asyncio.run_coroutine_threadsafe(
                            self.bus.emit(self._create_event("WAKE_WORD_DETECTED")),
                            self.bus.loop
                        )
                        # Once detected, stop this listener until engine state changes
                        self.recorder.stop()
                        self.active = False
                        self.running = False
                        # Reset the model state after a positive detection
                        self.oww_model.reset()
                        break
                        
        except Exception as e:
            print(f"ERROR [WakeListener]: Loop error: {e}")
        finally:
            if self.recorder:
                self.recorder.stop()

    def _create_event(self, event_type, payload=None, priority=100):
        from jarvis2.core.event_bus import Event
        return Event(type=event_type, source="wake_listener", payload=payload or {}, priority=priority)

    def cleanup(self):
        if self.recorder:
            self.recorder.delete()
