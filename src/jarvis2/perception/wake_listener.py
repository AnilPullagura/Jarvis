import asyncio
import os
import threading
import pvporcupine
from pvrecorder import PvRecorder

class WakeListener:
    """
    Real-time Wake Word Listener for Jarvis 2.0.
    Uses Picovoice Porcupine to detect 'Jarvis'.
    Active ONLY in DORMANT state.
    """
    def __init__(self, event_bus, access_key):
        self.bus = event_bus
        self.access_key = access_key
        self.active = False
        self.running = False
        self.porcupine = None
        self.recorder = None
        self._thread = None

    async def start(self):
        self.bus.subscribe("START_WAKE_LISTENER", self._on_start)
        self.bus.subscribe("STOP_WAKE_LISTENER", self._on_stop)
        
        try:
            self.porcupine = pvporcupine.create(
                access_key=self.access_key,
                keywords=['jarvis'],
                sensitivities=[0.8]
            )
            self.recorder = PvRecorder(
                device_index=-1, 
                frame_length=self.porcupine.frame_length
            )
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
        if not self.porcupine or not self.recorder:
            return

        try:
            self.recorder.start()
            while self.running:
                pcm = self.recorder.read()
                keyword_index = self.porcupine.process(pcm)
                
                if keyword_index >= 0:
                    # Thread-safe emit using the bus loop (REQUIRED for bg thread)
                    asyncio.run_coroutine_threadsafe(
                        self.bus.emit(self._create_event("WAKE_WORD_DETECTED")),
                        self.bus.loop
                    )
                    # Once detected, stop this listener until engine state changes
                    self.recorder.stop()
                    self.active = False
                    self.running = False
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
        if self.porcupine:
            self.porcupine.delete()
