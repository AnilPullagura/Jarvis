import asyncio
import os
import time
from typing import Dict, Any, List
from dotenv import load_dotenv

# Core Modules
from jarvis2.core.event_bus import EventBus, Event
from jarvis2.core.state_machine import StateMachine
from jarvis2.core.interrupt_controller import InterruptController
from jarvis2.core.task_queue import TaskQueue
from jarvis2.core.observation_engine import ObservationEngine
from jarvis2.services.llm_service import LLMService

# Perception
from jarvis2.perception.wake_listener import WakeListener
from jarvis2.perception.speech_listener import SpeechListener
from jarvis2.perception.system_watcher import SystemWatcher
from jarvis2.perception.whisper_stt import WhisperSTT

# Cognition
from jarvis2.cognition.commander import Commander
from jarvis2.cognition.planner import Planner
from jarvis2.cognition.self_model import SelfModel
from jarvis2.cognition.evaluator import Evaluator
from jarvis2.cognition.reasoning_queue import ReasoningQueue

# Workers
from jarvis2.workers.file_worker import FileWorker
from jarvis2.workers.browser_worker import BrowserWorker
from jarvis2.workers.research_worker import ResearchWorker
from jarvis2.workers.system_worker import SystemWorker
from jarvis2.workers.media_worker import MediaWorker
from jarvis2.workers.voice_worker import VoiceWorker
from jarvis2.workers.vision_worker import VisionWorker
from jarvis2.workers.chat_worker import ChatWorker

# Memory
from jarvis2.memory.memory_layer import MemoryLayer

# UI
from jarvis2.ui.ui_adapter import UIAdapter

class JarvisEngine:
    """
    Main orchestrator for Jarvis 2.0.
    Manages lifecycle, component registration, and state transitions.
    """
    def __init__(self, ui_components: Dict[str, Any] = None):
        load_dotenv() # Load env for Picovoice and OpenRouter keys
        
        self.bus = EventBus()
        self.state_machine = StateMachine(self.bus)
        self.interrupt = InterruptController(self.bus)
        self.task_queue = TaskQueue(self.bus)
        self.observation = ObservationEngine(self.bus)
        self.llm = LLMService()
        self.memory = MemoryLayer()
        
        # Debounce for voice commands
        self.last_command = ""
        self.last_command_time = 0

        # UI Integration
        self.ui_adapter = UIAdapter(self.bus, ui_components=ui_components)

        # Perception Layers
        self.stt = WhisperSTT()
        self.wake_listener = WakeListener(self.bus)
        self.speech_listener = SpeechListener(self.bus, self.stt)
        self.system_watcher = SystemWatcher(self.bus)

        # Cognition Layers
        self.commander = Commander(self.bus, self.llm)
        self.planner = Planner(self.bus, self.llm)
        self.self_model = SelfModel(self.bus)
        self.evaluator = Evaluator(self.bus, self.llm, self.self_model)
        self.reasoning = ReasoningQueue(self.bus)

        # Workers
        self.workers = [
            FileWorker(self.bus),
            BrowserWorker(self.bus),
            ResearchWorker(self.bus),
            SystemWorker(self.bus),
            MediaWorker(self.bus),
            VisionWorker(self.bus),
            ChatWorker(self.bus, self.llm, self.memory),
            VoiceWorker(self.bus) # Mandatory TTS Feedback
        ]
        
        self._running = False

    async def initialize(self):
        """Strict boot sequence (Contract Step 1-9)"""
        
        # Step 1: Initialize Event Bus loop
        await self.bus.start()
        
        # Step 2: UI Adapter subscriptions
        self.ui_adapter.start()
        
        # Step 3: Start Workers (VoiceWorker first for boot feedback)
        for worker in self.workers:
            if hasattr(worker, "start"):
                if asyncio.iscoroutinefunction(worker.start):
                    await worker.start()
                else:
                    worker.start()
        
        # Step 4: Core Infrastructure
        await self.interrupt.start()
        await self.task_queue.start()
        await self.observation.start()
        
        # Step 5: Cognition Layers
        await self.commander.start()
        await self.planner.start()
        await self.self_model.start()
        await self.evaluator.start()
        await self.reasoning.start()
        
        # Step 6: Perception Layers
        await self.wake_listener.start()
        await self.speech_listener.start()
        await self.system_watcher.start()
        
        # Route User Commands through debounce
        self.bus.subscribe("USER_COMMAND", self._on_user_speech)
        
        # High-level "Captain's Log" terminal feedback
        self.bus.subscribe("GOAL_READY", self._on_goal_log)
        self.bus.subscribe("TASK_STARTED", self._on_start_log)
        self.bus.subscribe("TASK_COMPLETED", self._on_complete_log)
        self.bus.subscribe("TASK_FAILED", self._on_fail_log)
        
        # System Shutdown listener
        self.bus.subscribe("SYSTEM_SHUTDOWN", self._on_system_shutdown)
        
        # Step 7: State Machine entry
        await asyncio.sleep(1.0) # Let subscriptions settle
        await self.state_machine.start()
        
        self._running = True
        
        # Step 8: Mandatory Boot Announcement
        print("--- JARVIS ONLINE ---")

    async def _on_user_speech(self, event):
        """Routing with 2s repeat debounce (Contract v2 Rule 8)"""
        text = event.payload.get("text", "").strip()
        if not text: return

        now = time.time()
        if text == self.last_command and (now - self.last_command_time < 2.0):
            print(f"DEBUG [Engine]: Debouncing duplicate command: '{text}'")
            return

        self.last_command = text
        self.last_command_time = now
        
        # Emit clean USER_SPEECH event for cognition layer
        await self.bus.emit(Event(priority=60, type="USER_SPEECH", source="engine", payload={"text": text}))

    async def _on_goal_log(self, event):
        goal = event.payload.get("goal")
        if goal: print(f"\n--- Goal: {goal} ---", flush=True)

    async def _on_start_log(self, event):
        action = event.payload.get("action", "Executing...")
        print(f"[*] {action}", flush=True)

    async def _on_complete_log(self, event):
        print(f"[+] Task Completed Successfully.\n", flush=True)

    async def _on_fail_log(self, event):
        reason = event.payload.get("reason", "Unknown failure.")
        print(f"[-] Task Failed: {reason}\n", flush=True)

    async def _on_system_shutdown(self, event):
        await self.shutdown()

    async def run_forever(self):
        """Main loop that keeps the engine alive."""
        try:
            while self._running:
                await asyncio.sleep(1)
                
                # Heartbeat for long tasks (Contract 5.3)
                if self.task_queue.is_busy():
                    busy_time = self.task_queue.get_busy_time()
                    if busy_time > 8 and int(busy_time) % 10 == 0:
                        await self.bus.emit(Event(priority=70, type="TASK_PROGRESS", source="engine", payload={}))
                        
        except asyncio.CancelledError:
            await self.shutdown()

    async def shutdown(self):
        print("DEBUG [Engine]: Graceful shutdown initiated...")
        self._running = False
        
        # Clean up audio resources
        if hasattr(self.wake_listener, "cleanup"):
            self.wake_listener.cleanup()
        if hasattr(self.speech_listener, "cleanup"):
            self.speech_listener.cleanup()
            
        await self.bus.emit(Event(priority=100, type="INTERRUPT_TRIGGERED", source="engine", payload={}))
        await self.bus.stop()
        print("DEBUG [Engine]: Shutdown complete.")
