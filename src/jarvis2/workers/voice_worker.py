import threading
import queue
import time
import subprocess
import os
import asyncio

class VoiceWorker:
    """
    Final Voice-Native Operational Awareness Worker.
    Reacts to EventBus events and narrates internal state.
    Uses pyttsx3 with a robust PowerShell fallback for Windows.
    """
    def __init__(self, event_bus):
        self.bus = event_bus
        self.speech_queue = queue.Queue()
        self._running = False
        self._thread = None
        
        # Rate limiting & De-duplication
        self.last_message = ""
        self.last_speech_time = 0
        
        # State awareness
        self.conversation_mode = False

    async def start(self):
        """Entry point - spawns speech loop in background."""
        self._running = True
        self._thread = threading.Thread(target=self._speech_loop, daemon=True)
        self._thread.start()
        
        # Subscriptions
        self.bus.subscribe("SPEAK", self._on_manual_speak)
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
        message = event.payload.get("message")
        if message: self._enqueue(message)

    async def _on_mode_changed(self, event):
        """Toggle conversation masking"""
        self.conversation_mode = event.payload.get("conversation_mode", False)

    async def _on_state_changed(self, event):
        if self.conversation_mode: return # Suppress during storytelling
        state = event.payload.get("state")
        if state == "SESSION":
            self._enqueue("Yes?")
        elif state == "DORMANT":
            self._enqueue("Standing by.")

    async def _on_task_started(self, event):
        if self.conversation_mode: return # Suppress during storytelling
        action = event.payload.get("action", "Working on it.")
        self._enqueue(action)

    async def _on_task_progress(self, event):
        if self.conversation_mode: return # Suppress during storytelling
        self._enqueue("Still working.")

    async def _on_task_completed(self, event):
        if self.conversation_mode: return # Suppress during storytelling
        msg = event.payload.get("message", "Task completed.")
        self._enqueue(msg)

    async def _on_task_failed(self, event):
        reason = event.payload.get("reason", "Action failed.")
        self._enqueue(f"{reason} Standing by for next command.")

    async def _on_system_idle(self, event):
        self._enqueue("Standing by.")

    async def _on_interrupt(self, event):
        self._enqueue("Cancelled.")

    def _enqueue(self, message):
        now = time.time()
        # Filter duplicates within 2s
        if message == self.last_message and (now - self.last_speech_time) < 2.0:
            return
        self.speech_queue.put(message)
        self.last_message = message
        self.last_speech_time = now

    def _speech_loop(self):
        """Dedicated thread for speech playback."""
        # Check for Windows PowerShell speech availability
        is_windows = os.name == 'nt'
        
        while self._running:
            try:
                msg = self.speech_queue.get(timeout=1.0)
            except queue.Empty:
                continue
                
            if msg is None:
                break
            
            # Emit TTS_START so listeners can mute
            if hasattr(self.bus, "loop") and self.bus.loop:
                from jarvis2.core.event_bus import Event
                self.bus.loop.call_soon_threadsafe(
                    lambda: asyncio.create_task(self.bus.emit(Event(type="TTS_START", source="voice_worker", priority=100)))
                )

            print(f"VOICE: \"{msg}\"")
            
            success = False
            if is_windows:
                # Use robust PowerShell System.Speech directly
                # This bypasses all pyttsx3/COM threading issues
                try:
                    # Clean message for PowerShell (escape single quotes)
                    clean_msg = msg.replace("'", "''")
                    ps_command = f"Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak('{clean_msg}')"
                    subprocess.run(["powershell", "-Command", ps_command], capture_output=True)
                    success = True
                except Exception as e:
                    print(f"WARNING [VoiceWorker]: PowerShell speech failed: {e}")

            if not success:
                # Fallback to pyttsx3 if not windows or ps failed
                try:
                    import pyttsx3
                    import pythoncom
                    pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)
                    engine = pyttsx3.init()
                    engine.say(msg)
                    engine.runAndWait()
                    pythoncom.CoUninitialize()
                except Exception as e:
                    print(f"ERROR [VoiceWorker]: Primary and fallback TTS failed: {e}")

            # Emit TTS_DONE
            if hasattr(self.bus, "loop") and self.bus.loop:
                from jarvis2.core.event_bus import Event
                self.bus.loop.call_soon_threadsafe(
                    lambda: asyncio.create_task(self.bus.emit(Event(type="TTS_DONE", source="voice_worker", priority=100)))
                )
            
            self.speech_queue.task_done()
            time.sleep(0.5) # Short gap between segments to prevent overlap
