"""Interrupt and confirmation controller for Jarvis 2.0 live tasks."""

from __future__ import annotations

from typing import Optional


class InterruptController:
    """
    Routes stop, pause, resume, correction, and explicit confirmation signals
    to the active AgentLoop (using per-task CancelTokens) and EventBus.
    """

    def __init__(self, event_bus, agent_loop=None):
        self.bus = event_bus
        self.agent_loop = agent_loop
        self.is_paused = False

    def attach_agent_loop(self, agent_loop) -> None:
        self.agent_loop = agent_loop

    async def start(self):
        self.bus.subscribe("USER_INTERRUPT", self._handle_interrupt)
        self.bus.subscribe("CONFIRMATION_RECEIVED", self._handle_confirmation)
        self.bus.subscribe("TASK_CORRECTION", self._handle_correction)
        print("DEBUG [InterruptController]: Initialized.")

    async def _handle_interrupt(self, event):
        command = str(event.payload.get("command", "stop")).lower().strip()

        if command in ("stop", "cancel", "terminate", "abort"):
            print("DEBUG [InterruptController]: STOP received.")
            self.is_paused = False
            if self.agent_loop is not None:
                self.agent_loop.cancel_active("Cancelled by user.")
            await self.bus.emit(self._create_event("TASK_CANCEL_REQUEST", priority=100))
            await self.bus.emit(self._create_event("SPEAK", payload={"message": "Stopping the active task."}, priority=100))

        elif command in ("wait", "pause", "hold on", "hold up"):
            print("DEBUG [InterruptController]: PAUSE received.")
            self.is_paused = True
            if self.agent_loop is not None:
                self.agent_loop.pause_active()
            await self.bus.emit(self._create_event("TASK_PAUSE_REQUEST", priority=100))
            await self.bus.emit(self._create_event("SPEAK", payload={"message": "Paused. Say resume when ready."}, priority=100))

        elif command in ("resume", "continue", "go ahead", "carry on"):
            print("DEBUG [InterruptController]: RESUME received.")
            self.is_paused = False
            if self.agent_loop is not None:
                self.agent_loop.resume_active()
            await self.bus.emit(self._create_event("TASK_RESUME_REQUEST", priority=100))
            await self.bus.emit(self._create_event("SPEAK", payload={"message": "Resuming."}, priority=100))

    async def _handle_confirmation(self, event):
        choice = str(event.payload.get("choice", "")).lower().strip()
        if choice == "yes":
            self.is_paused = False
            if self.agent_loop is not None:
                if not self.agent_loop.resolve_confirmation(True):
                    self.agent_loop.resume_active()
            await self.bus.emit(self._create_event("TASK_RESUME_REQUEST", priority=100))
        elif choice == "no":
            if self.agent_loop is not None:
                if not self.agent_loop.resolve_confirmation(False):
                    self.agent_loop.cancel_active("Declined by user.")
            await self.bus.emit(self._create_event("TASK_CANCEL_REQUEST", priority=100))

    async def _handle_correction(self, event):
        new_goal = str(event.payload.get("text", "")).strip()
        if new_goal and self.agent_loop is not None:
            applied = self.agent_loop.apply_correction(new_goal)
            if applied:
                await self.bus.emit(
                    self._create_event("SPEAK", payload={"message": "Got it, updating the task."}, priority=100)
                )

    def _create_event(self, event_type, payload=None, priority=80):
        from .event_bus import Event
        return Event(type=event_type, source="interrupt_controller", payload=payload or {}, priority=priority)
