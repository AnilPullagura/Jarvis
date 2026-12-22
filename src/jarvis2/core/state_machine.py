"""Interaction state machine with continuous listening support during active tasks."""

from __future__ import annotations

import asyncio
import time
from typing import Optional

from jarvis2.config import load_config


class State:
    DORMANT = "DORMANT"
    SESSION = "SESSION"
    PASSIVE_COGNITION = "PASSIVE_COGNITION"


class StateMachine:
    """
    Manages Jarvis 2.0 interaction states.
    When speech.listen_during_tasks is True, SpeechListener stays active during running tasks
    so the user can issue stop, pause, resume, status, or correction commands.
    """

    SESSION_LIMIT = 1200  # 20 minutes
    IDLE_TIMEOUT = 300  # 5 minutes

    def __init__(self, event_bus, config: Optional[dict] = None):
        self.bus = event_bus
        cfg = config if config is not None else load_config()
        self.listen_during_tasks = bool(cfg.get("speech", {}).get("listen_during_tasks", True))
        self.current_state = None
        self.last_interaction_time = time.time()
        self.session_start_time = 0.0
        self.is_speaking = False
        self.last_speech_end_time = 0.0
        self._loop_task = None
        self.conversation_mode = False

    async def start(self):
        self._loop_task = asyncio.create_task(self._process_idle_loop())
        self.bus.subscribe("WAKE_WORD_DETECTED", self._on_wake)
        self.bus.subscribe("USER_COMMAND", self._on_speech)
        self.bus.subscribe("SYSTEM_EVENT", self._on_system_event)
        self.bus.subscribe("TTS_DONE", self._on_tts_done)
        self.bus.subscribe("TASK_COMPLETED", self._on_task_finished)
        self.bus.subscribe("TASK_FAILED", self._on_task_finished)
        self.bus.subscribe("MODE_CHANGED", self._on_mode_changed)
        await self.transition(State.DORMANT)

    async def _on_mode_changed(self, event):
        self.conversation_mode = bool(event.payload.get("conversation_mode", False))

    async def transition(self, new_state: str):
        if self.current_state == new_state:
            return

        if new_state == State.SESSION:
            await self.bus.emit(self._create_event("STOP_WAKE_LISTENER", priority=100))
            if self.listen_during_tasks or self.conversation_mode:
                await self.bus.emit(self._create_event("START_SPEECH_LISTENER", priority=100))
            else:
                await self.bus.emit(self._create_event("SPEAK", payload={"message": "Yes?"}, priority=100))
            self.session_start_time = time.time()

        elif new_state == State.DORMANT:
            if not self.listen_during_tasks:
                await self.bus.emit(self._create_event("STOP_SPEECH_LISTENER", priority=100))
            await self.bus.emit(self._create_event("START_WAKE_LISTENER", priority=100))

        elif new_state == State.PASSIVE_COGNITION:
            await self.bus.emit(self._create_event("STOP_WAKE_LISTENER", priority=100))
            await self.bus.emit(self._create_event("STOP_SPEECH_LISTENER", payload={"force": True}, priority=100))

        self.current_state = new_state
        self.last_interaction_time = time.time()
        await self.bus.emit(self._create_event("STATE_CHANGED", payload={"state": new_state}, priority=100))

    async def _on_wake(self, event):
        await self.transition(State.SESSION)

    async def _on_speech(self, event):
        self.last_interaction_time = time.time()
        if self.current_state == State.DORMANT:
            await self.transition(State.SESSION)

    async def _on_system_event(self, event):
        if self.current_state == State.DORMANT:
            await self.transition(State.PASSIVE_COGNITION)

    async def _on_tts_done(self, event):
        self.is_speaking = False
        self.last_speech_end_time = time.time()
        if self.current_state == State.SESSION:
            await self.bus.emit(self._create_event("START_SPEECH_LISTENER", priority=100))

    async def _on_task_finished(self, event):
        if self.current_state == State.SESSION:
            await self.transition(State.DORMANT)

    async def _process_idle_loop(self):
        while True:
            await asyncio.sleep(10)
            now = time.time()
            if self.current_state == State.SESSION:
                if now - self.last_interaction_time > self.IDLE_TIMEOUT:
                    await self.transition(State.DORMANT)
                elif now - self.session_start_time > self.SESSION_LIMIT:
                    await self.transition(State.DORMANT)

    def _create_event(self, event_type, payload=None, priority=60):
        from .event_bus import Event
        return Event(type=event_type, source="state_machine", payload=payload or {}, priority=priority)
