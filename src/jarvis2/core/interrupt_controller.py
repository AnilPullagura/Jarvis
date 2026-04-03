import asyncio

class InterruptController:
    """
    Handles system-level interrupts and user confirmations for Jarvis 2.0.
    Ensures safe pausing and resuming of the task queue.
    """
    def __init__(self, event_bus):
        self.bus = event_bus
        self.is_paused = False
        self._current_interrupt = None

    async def start(self):
        self.bus.subscribe("USER_INTERRUPT", self._handle_interrupt)
        self.bus.subscribe("CONFIRMATION_RECEIVED", self._handle_confirmation)
        print("DEBUG [InterruptController]: Initialized.")

    async def _handle_interrupt(self, event):
        """Triggered when user says 'Jarvis STOP' or 'WAIT'."""
        command = event.payload.get("command", "stop").lower()
        
        if command in ["stop", "cancel", "terminate"]:
            print("DEBUG [InterruptController]: Critical STOP received.")
            from .cancel_token import token
            token.cancel()
            await self.bus.emit(self._create_event("TASK_CANCEL_REQUEST", priority=100))
            await self.bus.emit(self._create_event("TTS_SPEAK", payload={"text": "Stopping all tasks, Captain."}, priority=100))
        
        elif command in ["wait", "pause", "hold on"]:
            print("DEBUG [InterruptController]: PAUSE received.")
            self.is_paused = True
            await self.bus.emit(self._create_event("TASK_PAUSE_REQUEST", priority=100))
            await self.bus.emit(self._create_event("TTS_SPEAK", payload={"text": "Holding current operations."}, priority=100))

    async def _handle_confirmation(self, event):
        """Triggered by speech_listener when 'yes' or 'no' is detected during a wait."""
        choice = event.payload.get("choice")
        if choice == "yes":
            self.is_paused = False
            await self.bus.emit(self._create_event("TASK_RESUME_REQUEST", priority=100))
        elif choice == "no":
            await self.bus.emit(self._create_event("TASK_CANCEL_REQUEST", priority=100))

    def _create_event(self, event_type, payload=None, priority=80):
        from .event_bus import Event
        return Event(type=event_type, source="interrupt_controller", payload=payload or {}, priority=priority)
