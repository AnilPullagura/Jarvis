"""Command router and goal dispatcher for Jarvis 2.0 (Plan v3: SessionContext, FollowUpResolver, FastLane, A5)."""

from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable, Dict, Optional

from jarvis2.cognition.fast_lane import match_fast_lane
from jarvis2.cognition.follow_up_resolver import FollowUpResolver
from jarvis2.cognition.session_context import SessionContext
from jarvis2.core.cancel_token import create_task_token
from jarvis2.core.command_router import route_command
from jarvis2.core.event_bus import Event

ToolDispatcherFn = Callable[[str, Dict[str, Any], Any], Awaitable[Dict[str, Any]]]


class Commander:
    def __init__(
        self,
        event_bus,
        llm_service,
        agent_loop=None,
        course_runner=None,
        *,
        session: Optional[SessionContext] = None,
        followup_resolver: Optional[FollowUpResolver] = None,
        tool_dispatcher: Optional[ToolDispatcherFn] = None,
        enable_fast_lane: bool = True,
    ):
        self.bus = event_bus
        self.llm = llm_service
        self.agent_loop = agent_loop
        self.course_runner = course_runner
        self.session = session
        self.followup_resolver = followup_resolver or FollowUpResolver(llm_service)
        self.tool_dispatcher = tool_dispatcher
        self.enable_fast_lane = bool(enable_fast_lane)
        self.conversation_mode = False
        self._active_bg_task: Optional[asyncio.Task] = None

    def attach_agent_loop(self, agent_loop) -> None:
        self.agent_loop = agent_loop

    async def start(self):
        self.bus.subscribe("USER_SPEECH", self._on_user_speech)
        print("DEBUG [Commander]: Initialized.")

    async def emit_idle_reminder(self) -> Optional[str]:
        """A6: Deterministic idle reminder generated from SessionContext; never while a task is running."""
        if self.agent_loop and self.agent_loop.is_busy():
            return None
        if self.session is None:
            return None
        msg = self.session.idle_reminder()
        if msg:
            await self.bus.emit(Event(priority=60, type="SPEAK", source="commander", payload={"message": msg}))
        return msg

    async def _on_user_speech(self, event):
        text = str(event.payload.get("text", "")).strip()
        lower = text.lower()
        if not text or lower in ("jarvis", "jarvis.", "jarvis!"):
            return

        print(f"Captured: '{text}'", flush=True)

        if any(t in lower for t in ("start conversation mode", "enter conversation mode", "conversation mode", "storyteller mode")):
            self.conversation_mode = True
            await self.bus.emit(Event(priority=100, type="MODE_CHANGED", source="commander", payload={"conversation_mode": True}))
            await self.bus.emit(Event(priority=100, type="SPEAK", source="commander", payload={"message": "Conversation mode activated."}))
            return

        if any(t in lower for t in ("back to normal", "exit conversation mode", "stop conversation", "normal commands")):
            self.conversation_mode = False
            await self.bus.emit(Event(priority=100, type="MODE_CHANGED", source="commander", payload={"conversation_mode": False}))
            await self.bus.emit(Event(priority=100, type="SPEAK", source="commander", payload={"message": "Returning to command mode."}))
            return

        if any(t in lower for t in ("jarvis shutdown", "shutdown jarvis", "shut down jarvis", "switch off jarvis")):
            await self.bus.emit(Event(priority=100, type="SPEAK", source="commander", payload={"message": "Shutting down. Goodbye."}))
            await asyncio.sleep(0.5)
            await self.bus.emit(Event(priority=100, type="SYSTEM_SHUTDOWN", source="commander"))
            return

        task_active = bool(self.agent_loop and self.agent_loop.is_busy())
        active_task = self.agent_loop.active_task if (self.agent_loop and task_active) else None
        task_status = active_task.status if active_task is not None else None
        waiting_confirm = task_status == "waiting_confirmation"
        waiting_user = task_status == "waiting_user"

        routed = route_command(text, task_active=task_active, waiting_confirmation=waiting_confirm)

        if routed.kind == "course_command" and self.course_runner is not None:
            res = self.course_runner.control(routed.subcommand)
            await self.bus.emit(Event(priority=100, type="SPEAK", source="commander", payload={"message": str(res.get("message") or res)}))
            return

        if routed.kind in ("stop", "pause", "resume"):
            await self.bus.emit(Event(priority=100, type="USER_INTERRUPT", source="commander", payload={"command": routed.kind}))
            return

        if waiting_confirm and routed.kind == "confirm_yes":
            await self.bus.emit(Event(priority=100, type="CONFIRMATION_RECEIVED", source="commander", payload={"choice": "yes"}))
            return

        if waiting_confirm and routed.kind == "confirm_no":
            await self.bus.emit(Event(priority=100, type="CONFIRMATION_RECEIVED", source="commander", payload={"choice": "no"}))
            return

        if routed.kind == "status_question" and self.agent_loop is not None:
            await self.bus.emit(Event(priority=100, type="SPEAK", source="commander", payload={"message": self.agent_loop.get_status_summary()}))
            return

        if self.conversation_mode and not waiting_user:
            await self.bus.emit(
                Event(
                    priority=80,
                    type="EXECUTE_STEP",
                    source="commander",
                    payload={"task_id": "chat_session", "step_id": "chat_step", "worker": "ChatWorker", "params": {"user_query": text}},
                    correlation_id=event.correlation_id,
                )
            )
            return

        # A2: FollowUpResolver decides ANSWER / STEER / FOLLOWUP / NEW / CHAT
        browser_alive = bool(self.session and self.session.active_browser.alive)
        decision = self.followup_resolver.resolve_sync(text, self.session, task_status=task_status)
        await self.bus.emit(
            Event(
                priority=85,
                type="ROUTER_DECISION",
                source="commander",
                payload={
                    "utterance": text,
                    "kind": decision.kind,
                    "rule": decision.rule,
                    "ack": decision.ack,
                    "needs_resnapshot": decision.needs_resnapshot,
                    "task_status": task_status,
                    "browser_alive": browser_alive,
                },
                correlation_id=event.correlation_id,
            )
        )

        # A4: waiting_user -> ANY non-control utterance is delivered as the answer (never queued!)
        if decision.kind == "ANSWER" and self.agent_loop is not None:
            if decision.ack:
                await self.bus.emit(Event(priority=95, type="SPEAK", source="commander", payload={"message": decision.ack}))
            if hasattr(self.agent_loop, "resolve_user_reply"):
                self.agent_loop.resolve_user_reply(text)
            else:
                self.agent_loop.resolve_confirmation(True)
            return

        # Explicit correction phrases OR running task steering
        if (routed.kind == "correction" or decision.kind == "STEER") and self.agent_loop is not None and task_active:
            await self.bus.emit(Event(priority=100, type="TASK_CORRECTION", source="commander", payload={"text": text}))
            return

        # A5: Kill hidden queue — reject unrelated NEW goal while active unless user said "switch"
        if task_active and decision.kind == "NEW":
            if decision.rule == "explicit_switch" and self.agent_loop is not None:
                self.agent_loop.cancel_active("Switched to a new task by user.")
                await asyncio.sleep(0.05)
                # Strip leading "switch to"/"switch"
                new_goal = text.split(" ", 1)[1].strip() if " " in text else text
                if new_goal.lower().startswith("to "):
                    new_goal = new_goal[3:].strip()
                text = new_goal or text
            else:
                cur_goal = active_task.goal if active_task is not None else "the current task"
                msg = f"I'm still working on '{cur_goal}'; say 'switch' to replace it."
                await self.bus.emit(Event(priority=100, type="SPEAK", source="commander", payload={"message": msg}))
                await self.bus.emit(Event(priority=90, type="TASK_REJECTED", source="commander", payload={"utterance": text, "reason": msg}, correlation_id=event.correlation_id))
                return

        if decision.kind == "CHAT":
            await self.bus.emit(
                Event(
                    priority=80,
                    type="EXECUTE_STEP",
                    source="commander",
                    payload={"task_id": "chat_session", "step_id": "chat_step", "worker": "ChatWorker", "params": {"user_query": text}},
                    correlation_id=event.correlation_id,
                )
            )
            return

        if self.agent_loop is not None:
            await self.bus.emit(Event(priority=80, type="GOAL_READY", source="commander", payload={"goal": text}, correlation_id=event.correlation_id))
            if decision.ack:
                await self.bus.emit(Event(priority=95, type="SPEAK", source="commander", payload={"message": decision.ack}))

            # B6: Zero-LLM fast lane for unambiguous single-step commands
            if self.enable_fast_lane and self.tool_dispatcher is not None and not decision.needs_resnapshot:
                fast = match_fast_lane(text, browser_alive=browser_alive)
                if fast is not None:
                    self._active_bg_task = asyncio.create_task(self._run_fast_lane(text, fast, event.correlation_id))
                    return

            self._active_bg_task = asyncio.create_task(
                self._run_agent_goal(text, event.correlation_id, needs_resnapshot=decision.needs_resnapshot)
            )
            return

    async def _run_fast_lane(self, goal: str, fast, correlation_id: str) -> None:
        token = create_task_token()
        try:
            res = await self.tool_dispatcher(fast.tool, fast.arguments, token)
            if res.get("success"):
                if self.session is not None:
                    self.session.record_task(goal, "completed", fast.description, actor="fast_lane")
                await self.bus.emit(
                    Event(
                        priority=90,
                        type="PROGRESS",
                        source="fast_lane",
                        payload={"step": 1, "tool": fast.tool, "outcome": "ok", "fast_lane": True, "duration_ms": 0},
                        correlation_id=correlation_id,
                    )
                )
                await self.bus.emit(
                    Event(
                        priority=90,
                        type="TASK_COMPLETED",
                        source="fast_lane",
                        payload={"goal": goal, "message": fast.description, "fast_lane": True},
                        correlation_id=correlation_id,
                    )
                )
                return
        except Exception:
            pass
        # Fall back cleanly to full TaskEngine if fast lane failed
        await self._run_agent_goal(goal, correlation_id, needs_resnapshot=False)

    async def _run_agent_goal(self, goal: str, correlation_id: str, *, needs_resnapshot: bool = False) -> None:
        state = await self.agent_loop.run_task(goal, session=self.session, needs_resnapshot=needs_resnapshot)
        if state.status == "completed":
            await self.bus.emit(
                Event(priority=90, type="TASK_COMPLETED", source="agent_loop", payload={"goal": goal, "message": state.last_observation or "Done."}, correlation_id=correlation_id)
            )
        elif state.status == "cancelled":
            await self.bus.emit(
                Event(priority=90, type="TASK_CANCELLED", source="agent_loop", payload={"goal": goal, "reason": state.failure_reason or "Cancelled."}, correlation_id=correlation_id)
            )
        elif state.status == "paused":
            await self.bus.emit(
                Event(priority=95, type="TASK_PAUSED", source="agent_loop", payload={"goal": goal, "reason": state.last_observation or "Paused."}, correlation_id=correlation_id)
            )
        elif state.status == "failed":
            await self.bus.emit(
                Event(priority=100, type="TASK_FAILED", source="agent_loop", payload={"goal": goal, "reason": state.failure_reason or "Task failed."}, correlation_id=correlation_id)
            )
