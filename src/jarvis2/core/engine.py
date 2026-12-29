"""Main orchestrator for Jarvis 2.0 (Resilient Autonomous Agent, 100% local)."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, Optional

from jarvis2.cognition.commander import Commander
from jarvis2.cognition.evaluator import Evaluator
from jarvis2.cognition.reasoning_queue import ReasoningQueue
from jarvis2.cognition.self_model import SelfModel
from jarvis2.cognition.session_context import SessionContext
from jarvis2.config import get_allowed_roots, load_config
from jarvis2.core.agent_loop import AgentLoop
from jarvis2.core.cancel_token import CancelToken
from jarvis2.core.event_bus import Event, EventBus
from jarvis2.core.interrupt_controller import InterruptController
from jarvis2.core.leases import LeaseManager
from jarvis2.core.observation_engine import ObservationEngine
from jarvis2.core.retention import run_retention
from jarvis2.core.state_machine import StateMachine
from jarvis2.memory.memory_layer import MemoryLayer
from jarvis2.perception.speech_listener import SpeechListener
from jarvis2.perception.system_watcher import SystemWatcher
from jarvis2.perception.wake_listener import WakeListener
from jarvis2.perception.whisper_stt import WhisperSTT
from jarvis2.services.llm_service import LLMService
from jarvis2.services.notify import NotifyService
from jarvis2.skills.course_runner import CoursePolicy, CourseRunner
from jarvis2.ui.overlay import OverlayController
from jarvis2.ui.ui_adapter import UIAdapter
from jarvis2.workers.browser_session import BrowserSession
from jarvis2.workers.browser_worker import BrowserWorker
from jarvis2.workers.chat_worker import ChatWorker
from jarvis2.workers.desktop import DesktopPolicy, TakeoverMonitor, UIASession
from jarvis2.workers.file_worker import FileWorker
from jarvis2.workers.media_worker import MediaWorker
from jarvis2.workers.recorder import RecorderManager
from jarvis2.workers.research_worker import ResearchWorker
from jarvis2.workers.system_worker import SystemWorker
from jarvis2.workers.vision_worker import VisionWorker
from jarvis2.workers.voice_worker import VoiceWorker


class JarvisEngine:
    def __init__(
        self,
        ui_components: Optional[Dict[str, Any]] = None,
        config: Optional[Dict[str, Any]] = None,
        *,
        no_audio: bool = False,
        no_ui: bool = False,
    ):
        self.config = config if config is not None else load_config()
        self.no_audio = no_audio
        self.no_ui = no_ui
        allowed_roots = get_allowed_roots(self.config)

        self.bus = EventBus()
        self.leases = LeaseManager()
        self.state_machine = StateMachine(self.bus, config=self.config)
        self.llm = LLMService(event_bus=self.bus, config=self.config)
        self.memory = MemoryLayer()
        ttl_min = float(self.config.get("session", {}).get("ttl_minutes", 30.0))
        self.session_context = SessionContext(self.memory, ttl_minutes=ttl_min)
        self.notify = NotifyService(event_bus=self.bus, config=self.config)
        self.overlay = OverlayController(event_bus=self.bus)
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
        self.chat_worker = ChatWorker(self.bus, self.llm, self.memory, config=self.config)
        self.voice_worker = VoiceWorker(self.bus, config=self.config)

        # Recorder & CourseRunner skill
        self.recorder = RecorderManager(
            browser_session=self.browser_session,
            config=self.config,
            lease_manager=self.leases,
            voice_worker=self.voice_worker,
        )
        self.course_runner = CourseRunner(
            browser_session=self.browser_session,
            recorder=self.recorder,
            memory_layer=self.memory,
            notify_service=self.notify,
            config=self.config,
        )
        self._course_task: Optional[asyncio.Task] = None

        # Desktop layer (opt-in via desktop.enabled)
        self.desktop_policy = DesktopPolicy(self.config)
        self.uia_session = UIASession(policy=self.desktop_policy)
        self.takeover_monitor = TakeoverMonitor(
            on_pause=lambda r: self.agent_loop.pause_active(),
            on_kill=lambda r: self.agent_loop.cancel_active(r),
        )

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

        # Hierarchical TaskEngine (via AgentLoop façade)
        self.agent_loop = AgentLoop(
            self.bus,
            self.llm,
            self.memory,
            self._dispatch_tool,
            config=self.config,
            lease_manager=self.leases,
            notify_service=self.notify,
            session=self.session_context,
        )
        self.interrupt = InterruptController(self.bus, agent_loop=self.agent_loop)

        self.last_command = ""
        self.last_command_time = 0.0

        self.ui_adapter = UIAdapter(self.bus, ui_components=ui_components) if not no_ui else None

        # Perception (skippable for text-only testing)
        if no_audio:
            self.stt = None
            self.wake_listener = None
            self.speech_listener = None
        else:
            self.stt = WhisperSTT(config=self.config)
            self.wake_listener = WakeListener(self.bus, config=self.config)
            self.speech_listener = SpeechListener(self.bus, self.stt, config=self.config)
        self.system_watcher = SystemWatcher(self.bus)

        # Cognition
        self.commander = Commander(
            self.bus,
            self.llm,
            agent_loop=self.agent_loop,
            course_runner=self.course_runner,
            session=self.session_context,
            tool_dispatcher=self._dispatch_tool,
        )
        self.self_model = SelfModel(self.bus)
        self.evaluator = Evaluator(self.bus, self.llm, self.self_model)
        self.reasoning = ReasoningQueue(self.bus, llm_service=self.llm)

        self._running = False

    async def _run_course_bg(self, url: str, policy: CoursePolicy) -> None:
        async for ev in self.course_runner.run({"url": url, "policy": policy}):
            await self.bus.emit(
                Event(
                    type="PROGRESS" if ev.kind != "escalation" else "ESCALATION",
                    source="course_runner",
                    priority=80 if ev.kind != "escalation" else 100,
                    payload={"kind": ev.kind, "message": ev.message, **ev.data},
                )
            )

    async def _dispatch_tool(
        self,
        tool_name: str,
        args: Dict[str, Any],
        cancel_token: CancelToken,
    ) -> Dict[str, Any]:
        """Dispatch any validated tool call from TaskEngine or force CLI."""
        if tool_name.startswith("browser_"):
            res = await self.browser_worker.execute({"action": tool_name, **args}, cancel_token=cancel_token)
            if res.success and isinstance(res.data, dict):
                self.session_context.update_browser(
                    alive=True,
                    url=res.data.get("url") or None,
                    title=res.data.get("title"),
                    state_hash=res.data.get("state_hash") or None,
                    actor=tool_name,
                )
            elif not res.success and "has been closed" in str(res.error or "").lower():
                self.session_context.update_browser(alive=False, actor=tool_name)
            return {"success": res.success, "data": res.data, "error": res.error, "recoverable": res.recoverable}

        if tool_name == "recorder_start":
            try:
                data = await self.recorder.start(**args)
                return {"success": True, "data": data, "error": None, "recoverable": True}
            except Exception as e:
                return {"success": False, "data": None, "error": str(e), "recoverable": True}

        if tool_name == "recorder_stop":
            res = await self.recorder.stop(args.get("recording_id"))
            ok = res.error is None
            return {
                "success": ok,
                "data": {"path": str(res.path), "duration_s": res.duration_s, "size_bytes": res.size_bytes, "qa": res.qa},
                "error": res.error,
                "recoverable": True,
            }

        if tool_name == "recorder_status":
            return {"success": True, "data": await self.recorder.status(), "error": None, "recoverable": True}

        if tool_name == "course_start":
            url = str(args["url"])
            policy = CoursePolicy(
                confirm_mode=args.get("confirm_mode") or self.course_runner.policy.confirm_mode,
                n=int(args.get("every_n") or self.course_runner.policy.n),
            )
            self._course_task = asyncio.create_task(self._run_course_bg(url, policy))
            return {"success": True, "data": {"started": True, "url": url, "policy": policy.__dict__}, "error": None, "recoverable": True}

        if tool_name == "course_status":
            return {"success": True, "data": self.course_runner.control("status"), "error": None, "recoverable": True}

        if tool_name == "course_control":
            data = self.course_runner.control(str(args["action"]))
            return {"success": bool(data.get("ok")), "data": data, "error": data.get("error"), "recoverable": True}

        if tool_name == "notify_user":
            data = await self.notify.notify(str(args["level"]), str(args["title"]), str(args["body"]))
            return {"success": True, "data": data, "error": None, "recoverable": True}

        if tool_name == "youtube_play":
            res = await self.media_worker.execute(
                {"action": "search_play", "platform": "youtube", "query": args["query"]},
                cancel_token=cancel_token,
            )
            if res.success:
                self.session_context.update_media(kind="youtube", title=str(args["query"]), playing=True, actor=tool_name)
                if isinstance(res.data, dict) and res.data.get("url"):
                    self.session_context.update_browser(alive=True, url=res.data.get("url"), title=res.data.get("title"), actor=tool_name)
            return {"success": res.success, "data": res.data, "error": res.error, "recoverable": res.recoverable}

        if tool_name == "youtube_control":
            res = await self.media_worker.execute(
                {"action": args["action"], "platform": "youtube"},
                cancel_token=cancel_token,
            )
            if res.success:
                self.session_context.update_media(
                    kind="youtube",
                    title=self.session_context.active_media.title if self.session_context.active_media else "",
                    playing=str(args["action"]).lower() in ("play", "resume"),
                    actor=tool_name,
                )
            return {"success": res.success, "data": res.data, "error": res.error, "recoverable": res.recoverable}

        if tool_name.startswith("github_"):
            res = await self.browser_worker.execute({"action": tool_name, **args}, cancel_token=cancel_token)
            return {"success": res.success, "data": res.data, "error": res.error, "recoverable": res.recoverable}

        if tool_name.startswith("file_"):
            action = tool_name[len("file_") :]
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

        if tool_name == "vision_locate":
            res = await self.vision_worker.execute({"action": "locate", "query": args["query"]}, cancel_token=cancel_token)
            return {"success": res.success, "data": res.data, "error": res.error, "recoverable": res.recoverable}

        if tool_name == "memory_search":
            hits = self.memory.semantic_search_with_meta(
                args["query"], n_results=int(args.get("n_results", 3)), host=args.get("host")
            )
            return {"success": True, "data": {"results": hits}, "error": None, "recoverable": True}

        if tool_name.startswith("desktop_"):
            if tool_name in ("desktop_point", "desktop_circle", "desktop_note"):
                if tool_name == "desktop_point":
                    data = await self.overlay.point(args["x"], args["y"], args.get("label", ""))
                elif tool_name == "desktop_circle":
                    data = await self.overlay.circle(args["x"], args["y"], args["width"], args["height"], args.get("label", ""))
                else:
                    data = await self.overlay.note(args["text"], args.get("x", 40), args.get("y", 40))
                return {"success": True, "data": data, "error": None, "recoverable": True}

            if not self.desktop_policy.enabled:
                return {"success": False, "data": None, "error": "Desktop control disabled (set desktop.enabled: true in config/jarvis.yaml).", "recoverable": False}
            try:
                if tool_name == "desktop_snapshot":
                    return {"success": True, "data": self.uia_session.snapshot(args.get("window_title")), "error": None, "recoverable": True}
                if tool_name == "desktop_click":
                    return {"success": True, "data": self.uia_session.click(args["ref"], args.get("snapshot_id")), "error": None, "recoverable": True}
                if tool_name == "desktop_type":
                    return {"success": True, "data": self.uia_session.type_text(args["text"], args.get("ref"), args.get("snapshot_id")), "error": None, "recoverable": True}
                if tool_name == "desktop_key":
                    return {"success": True, "data": self.uia_session.send_key(args["combo"]), "error": None, "recoverable": True}
                if tool_name == "desktop_focus_window":
                    return {"success": True, "data": self.uia_session.focus_window(args["title"]), "error": None, "recoverable": True}
                if tool_name == "desktop_wait_for":
                    return {"success": True, "data": self.uia_session.wait_for(args["mode"], args.get("value"), int(args.get("timeout_ms", 10000))), "error": None, "recoverable": True}
            except Exception as e:
                return {"success": False, "data": None, "error": str(e), "recoverable": False}

        return {"success": False, "data": None, "error": f"Unhandled tool: {tool_name}", "recoverable": False}

    async def initialize(self):
        run_retention(self.config, self.memory)
        await self.bus.start()
        if self.ui_adapter is not None:
            self.ui_adapter.start()

        for worker in self.workers:
            if worker is self.voice_worker and self.no_audio:
                continue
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

        if self.wake_listener is not None:
            await self.wake_listener.start()
        if self.speech_listener is not None:
            await self.speech_listener.start()
        await self.system_watcher.start()

        self.bus.subscribe("USER_COMMAND", self._on_user_speech)
        self.bus.subscribe("GOAL_READY", self._on_goal_log)
        self.bus.subscribe("TASK_STARTED", self._on_start_log)
        self.bus.subscribe("TASK_COMPLETED", self._on_complete_log)
        self.bus.subscribe("TASK_FAILED", self._on_fail_log)
        self.bus.subscribe("SYSTEM_SHUTDOWN", self._on_system_shutdown)

        # Report any resumable tasks left over from previous run (Phase 2.10)
        resumable = self.memory.list_resumable_tasks()
        if resumable:
            print(f"[!] Resumable task(s) found from prior session: {len(resumable)}")
            for rt in resumable[:3]:
                print(f"    - {rt['task_id']}: {rt['goal']} ({rt['status']})")

        # B8: Explicitly report active model / fallback at startup
        status = self.llm.get_active_model_status("executor")
        if status.get("using_fallback"):
            print(f"[!] LLM executor running on fallback: {status['active_model']} ({status['fallback_reason']})")
        else:
            print(f"[*] LLM executor model: {status['active_model']}")

        await asyncio.sleep(0.3)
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
        print(f"[*] {event.payload.get('action', 'Executing...')}", flush=True)

    async def _on_complete_log(self, event):
        print(f"[+] Task Completed: {event.payload.get('message', 'OK')}\n", flush=True)

    async def _on_fail_log(self, event):
        print(f"[-] Task Failed: {event.payload.get('reason', 'Unknown failure.')}\n", flush=True)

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

        if self.course_runner is not None:
            self.course_runner.cancel()
        if self.recorder is not None and self.recorder.is_recording:
            await self.recorder.stop()
        if self.agent_loop.is_busy():
            self.agent_loop.cancel_active("System shutdown.")

        if self.wake_listener is not None and hasattr(self.wake_listener, "cleanup"):
            self.wake_listener.cleanup()
        if self.speech_listener is not None and hasattr(self.speech_listener, "cleanup"):
            self.speech_listener.cleanup()
        if hasattr(self.voice_worker, "stop"):
            await self.voice_worker.stop()
        if hasattr(self.reasoning, "stop"):
            await self.reasoning.stop()
        if self.ui_adapter is not None and hasattr(self.ui_adapter, "stop"):
            await self.ui_adapter.stop()
        if self.browser_session is not None:
            await self.browser_session.close()
            self.session_context.update_browser(alive=False, actor="shutdown")

        await self.bus.emit(Event(priority=100, type="INTERRUPT_TRIGGERED", source="engine", payload={}))
        await self.bus.stop()
        print("DEBUG [Engine]: Shutdown complete.")
