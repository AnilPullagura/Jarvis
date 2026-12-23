"""Command router and goal dispatcher for Jarvis 2.0 (voice + text force CLI)."""

from __future__ import annotations

import asyncio
from typing import Optional

from jarvis2.core.command_router import route_command
from jarvis2.core.event_bus import Event


class Commander:
    def __init__(self, event_bus, llm_service, agent_loop=None, course_runner=None):
        self.bus = event_bus
        self.llm = llm_service
        self.agent_loop = agent_loop
        self.course_runner = course_runner
        self.conversation_mode = False
        self._active_bg_task: Optional[asyncio.Task] = None

    def attach_agent_loop(self, agent_loop) -> None:
        self.agent_loop = agent_loop

    async def start(self):
        self.bus.subscribe("USER_SPEECH", self._on_user_speech)
        print("DEBUG [Commander]: Initialized.")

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
        waiting_confirm = bool(
            self.agent_loop
            and self.agent_loop.active_task
            and self.agent_loop.active_task.status in ("waiting_confirmation", "waiting_user")
        )
        routed = route_command(text, task_active=task_active, waiting_confirmation=waiting_confirm)

        if routed.kind == "course_command" and self.course_runner is not None:
            res = self.course_runner.control(routed.subcommand)
            await self.bus.emit(Event(priority=100, type="SPEAK", source="commander", payload={"message": str(res.get("message") or res)}))
            return

        if routed.kind in ("stop", "pause", "resume"):
            await self.bus.emit(Event(priority=100, type="USER_INTERRUPT", source="commander", payload={"command": routed.kind}))
            return

        if routed.kind == "confirm_yes":
            await self.bus.emit(Event(priority=100, type="CONFIRMATION_RECEIVED", source="commander", payload={"choice": "yes"}))
            return

        if routed.kind == "confirm_no":
            await self.bus.emit(Event(priority=100, type="CONFIRMATION_RECEIVED", source="commander", payload={"choice": "no"}))
            return

        if routed.kind == "status_question" and self.agent_loop is not None:
            await self.bus.emit(Event(priority=100, type="SPEAK", source="commander", payload={"message": self.agent_loop.get_status_summary()}))
            return

        if routed.kind == "correction" and self.agent_loop is not None:
            await self.bus.emit(Event(priority=100, type="TASK_CORRECTION", source="commander", payload={"text": text}))
            return

        if self.conversation_mode:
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
            if task_active:
                await self.bus.emit(Event(priority=90, type="SPEAK", source="commander", payload={"message": "Queued behind the active task."}))
            self._active_bg_task = asyncio.create_task(self._run_agent_goal(text, event.correlation_id))
            return

    async def _run_agent_goal(self, goal: str, correlation_id: str) -> None:
        state = await self.agent_loop.run_task(goal)
        if state.status == "completed":
            await self.bus.emit(
                Event(priority=90, type="TASK_COMPLETED", source="agent_loop", payload={"goal": goal, "message": state.last_observation or "Done."}, correlation_id=correlation_id)
            )
        elif state.status == "cancelled":
            await self.bus.emit(
                Event(priority=90, type="TASK_CANCELLED", source="agent_loop", payload={"goal": goal, "reason": state.failure_reason or "Cancelled."}, correlation_id=correlation_id)
            )
        elif state.status == "failed":
            await self.bus.emit(
                Event(priority=100, type="TASK_FAILED", source="agent_loop", payload={"goal": goal, "reason": state.failure_reason or "Task failed."}, correlation_id=correlation_id)
            )
