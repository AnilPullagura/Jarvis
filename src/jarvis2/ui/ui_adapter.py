import sys
import os
import threading
import asyncio
from PyQt6.QtWidgets import QApplication
from .glow_bar import GlowBar
from .tray import JarvisTray
from .ui_events import UIState

class UIAdapter:
    """
    Bridge between Jarvis 2.0 EventBus and Legacy UI assets.
    The UI components themselves live in the Main Thread (PyQt6 requirement).
    """
    def __init__(self, event_bus, glow_bar=None, tray=None, ui_components: dict = None):
        self.bus = event_bus
        self.glow_bar = glow_bar
        self.tray = tray
        
        if ui_components:
            self.glow_bar = ui_components.get("glow_bar", self.glow_bar)
            self.tray = ui_components.get("tray", self.tray)

    def start(self):
        """Subscribe to core events."""
        print("DEBUG [UIAdapter]: Connecting to EventBus...")
        
        # Subscribe to core events
        self.bus.subscribe("STATE_CHANGED", self._on_state_changed)
        self.bus.subscribe("PLAN_READY", self._on_plan_ready)
        self.bus.subscribe("TTS_START", self._on_tts_start)
        self.bus.subscribe("TTS_DONE", self._on_tts_done)
        self.bus.subscribe("STEP_FAILED", self._on_failure)

    # --- Event Mappings ---

    async def _on_state_changed(self, event):
        state = event.payload.get("state")
        if state == "SESSION":
            if self.glow_bar: self.glow_bar.state_signal.emit("LISTENING")
            if self.tray: self.tray.set_status("Listening")
        elif state == "DORMANT":
            if self.glow_bar: self.glow_bar.state_signal.emit("DORMANT")
            if self.tray: self.tray.set_status("Dormant")

    async def _on_plan_ready(self, event):
        # Thinking state
        if self.glow_bar: self.glow_bar.state_signal.emit("THINKING")
        if self.tray: self.tray.set_status("Thinking")

    async def _on_tts_start(self, event):
        # Speaking state
        if self.glow_bar: self.glow_bar.state_signal.emit("SPEAKING")
        if self.tray: self.tray.set_status("Speaking")

    async def _on_tts_done(self, event):
        # Return to listening
        if self.glow_bar: self.glow_bar.state_signal.emit("LISTENING")
        if self.tray: self.tray.set_status("Listening")

    async def _on_failure(self, event):
        # Error state (Red glow or shake? For now just log)
        print("DEBUG [UIAdapter]: Core Failure observed by UI.")
