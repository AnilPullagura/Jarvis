"""Main orchestrator for Jarvis 2.0 (100% local architecture)."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, Optional

from jarvis2.config import get_allowed_roots, load_config
from jarvis2.core.agent_loop import AgentLoop
from jarvis2.core.cancel_token import CancelToken
from jarvis2.core.event_bus import Event, EventBus
from jarvis2.core.interrupt_controller import InterruptController
from jarvis2.core.observation_engine import ObservationEngine
from jarvis2.core.state_machine import StateMachine
from jarvis2.services.llm_service import LLMService

# Perception
from jarvis2.perception.speech_listener import SpeechListener
from jarvis2.perception.system_watcher import SystemWatcher
from jarvis2.perception.wake_listener import WakeListener
from jarvis2.perception.whisper_stt import WhisperSTT

# Cognition
from jarvis2.cognition.commander import Commander
from jarvis2.cognition.evaluator import Evaluator
from jarvis2.cognition.reasoning_queue import ReasoningQueue
from jarvis2.cognition.self_model import SelfModel

# Workers
from jarvis2.workers.browser_session import BrowserSession
from jarvis2.workers.browser_worker import BrowserWorker
from jarvis2.workers.chat_worker import ChatWorker
from jarvis2.workers.file_worker import FileWorker
from jarvis2.workers.media_worker import MediaWorker
from jarvis2.workers.research_worker import ResearchWorker
from jarvis2.workers.system_worker import SystemWorker
from jarvis2.workers.vision_worker import VisionWorker
from jarvis2.workers.voice_worker import VoiceWorker

# Memory
from jarvis2.memory.memory_layer import MemoryLayer

# UI
from jarvis2.ui.ui_adapter import UIAdapter


class JarvisEngine:
    """
    Main orchestrator for Jarvis 2.0.
    Wires local Ollama LLM, tool-calling AgentLoop, persistent Playwright BrowserSession,
    SQLite+sqlite-vec MemoryLayer, sandboxed FileWorker, local SearXNG ResearchWorker,
    and continuous voice input.
    """

    def __init__(self, ui_components: Optional[Dict[str, Any]] = None, config: Optional[Dict[str, Any]] = None):
        self.config = config if config is not None else load_config()
        allowed_roots = get_allowed_roots(self.config)

        self.bus = EventBus()
        self.state_machine = StateMachine(self.bus)
        self.llm = LLMService(event_bus=self.bus, config=self.config)
        self.memory = MemoryLayer()
        self.observation = ObservationEngine(self.bus, allowed_roots=allowed_roots)
        self.browser_session = BrowserSession(config=self.config)

        # Workers
        self.file_worker = FileWorker(self.bus, allowed_roots=allowed_roots)
        self.browser_worker = BrowserWorker(self.bus, session=self.browser_session)
        self.media_worker = MediaWorker(self.bus, session=self.browser_session)
        self.research_worker = ResearchWorker(
            self.bus,
            browser_session=self.browser_session,
            file_worker=self.file_worker,
            llm_service=self.llm,
            config=self.config,
        )
        self.system_worker = SystemWorker(self.bus, memory_layer=self.memory, search_roots=allowed_roots)
        self.vision_worker = VisionWorker(self.bus, config=self.config)
        self.chat_worker = ChatWorker(self.bus, self.llm, self.memory)
        self.voice_worker = VoiceWorker(self.bus, config=self.config)

        self.workers = [
            self.file_worker,
            self.browser_worker,
            self.research_worker,
            self.system_worker,
            self.media_worker,
            self.vision_worker,
            self.chat_worker,
            self.voice_worker,
        ]

        # Tool-calling AgentLoop & InterruptController
        self.agent_loop = AgentLoop(
            self.bus,
            self.llm,
            self.memory,
            self._dispatch_tool,
            config=self.config,
        )
        self.interrupt = InterruptController(self.bus, agent_loop=self.agent_loop)

        # Debounce for voice commands
        self.last_command = ""
        self.last_command_time = 0.0

        # UI Integration
        self.ui_adapter = UIAdapter(self.bus, ui_components=ui_components)

        # Perception
        self.stt = WhisperSTT(config=self.config)
        self.wake_listener = WakeListener(self.bus, config=self.config)
        self.speech_listener = SpeechListener(self.bus, self.stt, config=self.config)
        self.system_watcher = SystemWatcher(self.bus)

        # Cognition
        self.commander = Commander(self.bus, self.llm, agent_loop=self.agent_loop)
        self.self_model = SelfModel(self.bus)
        self.evaluator = Evaluator(self.bus, self.llm, self.self_model)
        self.reasoning = ReasoningQueue(self.bus, llm_service=self.llm)

        self._running = False

    async def _dispatch_tool(
        self,
        tool_name: str,
        args: Dict[str, Any],
        cancel_token: CancelToken,
    ) -> Dict[str, Any]:
        """Dispatch a validated tool call from AgentLoop to the deterministic worker."""
        if tool_name.startswith("browser_"):
            res = await self.browser_worker.execute({"action": tool_name, **args}, cancel_token=cancel_token)
            return {"success": res.success, "data": res.data, "error": res.error, "recoverable": res.recoverable}

        if tool_name == "youtube_play":
            res = await self.media_worker.execute(
                {"action": "search_play", "platform": "youtube", "query": args["query"]},
                cancel_token=cancel_token,
            )
            return {"success": res.success, "data": res.data, "error": res.error, "recoverable": res.recoverable}

        if tool_name == "youtube_control":
            res = await self.media_worker.execute(
                {"action": args["action"], "platform": "youtube"},
                cancel_token=cancel_token,
            )
            return {"success": res.success, "data": res.data, "error": res.error, "recoverable": res.recoverable}

        if tool_name.startswith("github_"):
            res = await self.browser_worker.execute({"action": tool_name, **args}, cancel_token=cancel_token)
            return {"success": res.success, "data": res.data, "error": res.error, "recoverable": res.recoverable}

        if tool_name.startswith("file_"):
            action = tool_name[len("file_"):]
            res = await self.file_worker.execute({"action": action, **args}, cancel_token=cancel_token)
            if res.success:
                ok = await self.observation._verify_reality("FileWorker", res.data or {})
                if not ok:
                    return {"success": False, "data": res.data, "error": "ObservationEngine file verification failed.", "recoverable": False}
            return {"success": res.success, "data": res.data, "error": res.error, "recoverable": res.recoverable}

        if tool_name == "research_topic":
            res = await self.research_worker.execute(args, cancel_token=cancel_token)
            return {"success": res.success, "data": res.data, "error": res.error, "recoverable": res.recoverable}

        if tool_name == "system_open_app":
            res = await self.system_worker.execute({"action": "open_app", "target": args["target"]}, cancel_token=cancel_token)
            return {"success": res.success, "data": res.data, "error": res.error, "recoverable": res.recoverable}

        if tool_name == "system_find_file":
            res = await self.system_worker.execute(
                {"action": "find_file", "target": args["target"], "open_if_unique": args.get("open_if_unique", True)},
                cancel_token=cancel_token,
            )
            return {"success": res.success, "data": res.data, "error": res.error, "recoverable": res.recoverable}

        if tool_name == "vision_analyze_screen":
            res = await self.vision_worker.execute({"action": "analyze_screen", "query": args.get("query")}, cancel_token=cancel_token)
            return {"success": res.success, "data": res.data, "error": res.error, "recoverable": res.recoverable}

        if tool_name == "memory_search":
            hits = self.memory.semantic_search_with_meta(args["query"], n_results=int(args.get("n_results", 3)))
            return {"success": True, "data": {"results": hits}, "error": None, "recoverable": True}

        return {"success": False, "data": None, "error": f"Unhandled tool: {tool_name}", "recoverable": False}

    async def initialize(self):
        await self.bus.start()
        self.ui_adapter.start()

        for worker in self.workers:
            if hasattr(worker, "start"):
                if asyncio.iscoroutinefunction(worker.start):
                    await worker.start()
                else:
                    worker.start()

        await self.interrupt.start()
        await self.observation.start()
        await self.commander.start()
        await self.self_model.start()
        await self.evaluator.start()
        await self.reasoning.start()

        await self.wake_listener.start()
        await self.speech_listener.start()
        await self.system_watcher.start()

        self.bus.subscribe("USER_COMMAND", self._on_user_speech)
        self.bus.subscribe("GOAL_READY", self._on_goal_log)
        self.bus.subscribe("TASK_STARTED", self._on_start_log)
        self.bus.subscribe("TASK_COMPLETED", self._on_complete_log)
        self.bus.subscribe("TASK_FAILED", self._on_fail_log)
        self.bus.subscribe("SYSTEM_SHUTDOWN", self._on_system_shutdown)

        await asyncio.sleep(0.5)
        await self.state_machine.start()
        self._running = True
        print("--- JARVIS ONLINE ---")

    async def _on_user_speech(self, event):
        text = str(event.payload.get("text", "")).strip()
        if not text:
            return
        now = time.time()
        if text == self.last_command and (now - self.last_command_time < 2.0):
            return
        self.last_command = text
        self.last_command_time = now
        await self.bus.emit(Event(priority=60, type="USER_SPEECH", source="engine", payload={"text": text}))

    async def _on_goal_log(self, event):
        goal = event.payload.get("goal")
        if goal:
            print(f"\n--- Goal: {goal} ---", flush=True)

    async def _on_start_log(self, event):
        action = event.payload.get("action", "Executing...")
        print(f"[*] {action}", flush=True)

    async def _on_complete_log(self, event):
        print("[+] Task Completed Successfully.\n", flush=True)

    async def _on_fail_log(self, event):
        reason = event.payload.get("reason", "Unknown failure.")
        print(f"[-] Task Failed: {reason}\n", flush=True)

    async def _on_system_shutdown(self, event):
        await self.shutdown()

    async def run_forever(self):
        try:
            while self._running:
                await asyncio.sleep(1)
        except asyncio.CancelledError:
            await self.shutdown()

    async def shutdown(self):
        print("DEBUG [Engine]: Graceful shutdown initiated...")
        self._running = False

        if self.agent_loop.is_busy():
            self.agent_loop.cancel_active("System shutdown.")

        if hasattr(self.wake_listener, "cleanup"):
            self.wake_listener.cleanup()
        if hasattr(self.speech_listener, "cleanup"):
            self.speech_listener.cleanup()
        if hasattr(self.voice_worker, "stop"):
            await self.voice_worker.stop()
        if hasattr(self.reasoning, "stop"):
            await self.reasoning.stop()
        if self.browser_session is not None:
            await self.browser_session.close()

        await self.bus.emit(Event(priority=100, type="INTERRUPT_TRIGGERED", source="engine", payload={}))
        await self.bus.stop()
        print("DEBUG [Engine]: Shutdown complete.")
