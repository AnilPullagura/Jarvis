import asyncio
import time

class State:
    DORMANT = "DORMANT"
    SESSION = "SESSION"
    PASSIVE_COGNITION = "PASSIVE_COGNITION"

class StateMachine:
    """
    Manages Jarvis 2.0 interaction states.
    Strictly controls hardware ownership (mic listeners).
    """
    SESSION_LIMIT = 1200  # 20 minutes
    IDLE_TIMEOUT = 900   # 15 minutes

    def __init__(self, event_bus):
        self.bus = event_bus
        self.current_state = None # Force transition on first call
        self.last_interaction_time = time.time()
        self.session_start_time = 0
        self.is_speaking = False
        self.last_speech_end_time = 0
        self._loop_task = None
        self.conversation_mode = False

    async def start(self):
        self._loop_task = asyncio.create_task(self._process_idle_loop())
        # Subscribe to relevant events
        self.bus.subscribe("WAKE_WORD_DETECTED", self._on_wake)
        self.bus.subscribe("USER_COMMAND", self._on_speech)
        self.bus.subscribe("SYSTEM_EVENT", self._on_system_event)
        self.bus.subscribe("TTS_DONE", self._on_tts_done)
        self.bus.subscribe("TASK_COMPLETED", self._on_task_finished)
        self.bus.subscribe("TASK_FAILED", self._on_task_finished)
        self.bus.subscribe("MODE_CHANGED", self._on_mode_changed)
        
        # Initial hardware activation
        await self.transition(State.DORMANT)

    async def _on_mode_changed(self, event):
        self.conversation_mode = event.payload.get("conversation_mode", False)

    async def transition(self, new_state):
        if self.current_state == new_state:
            return
        
        # Hardware Ownership Rules
        if new_state == State.SESSION:
            await self.bus.emit(self._create_event("STOP_WAKE_LISTENER", priority=100))
            if getattr(self, "conversation_mode", False):
                # In conversation mode, skip "Yes?" and start listening immediately for fluidity
                await self.bus.emit(self._create_event("START_SPEECH_LISTENER", priority=100))
            else:
                # Sequencing: Speak "Yes?" first. SpeechListener start is deferred to _on_tts_done
                await self.bus.emit(self._create_event("SPEAK", payload={"message": "Yes?"}, priority=100))
            self.session_start_time = time.time()
        
        elif new_state == State.DORMANT:
            await self.bus.emit(self._create_event("STOP_SPEECH_LISTENER", priority=100))
            await self.bus.emit(self._create_event("START_WAKE_LISTENER", priority=100))
        
        elif new_state == State.PASSIVE_COGNITION:
            # Passive cognition never allows microphone access
            await self.bus.emit(self._create_event("STOP_WAKE_LISTENER", priority=100))
            await self.bus.emit(self._create_event("STOP_SPEECH_LISTENER", priority=100))

        self.current_state = new_state
        self.last_interaction_time = time.time()
        
        # Inform system of change
        await self.bus.emit(self._create_event("STATE_CHANGED", payload={"state": new_state}, priority=100))

    async def _on_wake(self, event):
        await self.transition(State.SESSION)

    async def _on_speech(self, event):
        # Update timer on activity
        self.last_interaction_time = time.time()
        if self.current_state == State.DORMANT:
             # Should not happen if listeners are correctly gated, but for safety:
             await self.transition(State.SESSION)

    async def _on_system_event(self, event):
        # System events trigger passive cognition if dormant
        if self.current_state == State.DORMANT:
            await self.transition(State.PASSIVE_COGNITION)

    async def _on_tts_done(self, event):
        self.is_speaking = False
        self.last_speech_end_time = time.time()
        # Sequencing: If we are in SESSION and just said "Yes?", now start listening
        if self.current_state == State.SESSION:
             await self.bus.emit(self._create_event("START_SPEECH_LISTENER", priority=100))

    async def _on_task_finished(self, event):
        """Auto-return to dormant after task work is done."""
        if self.current_state == State.SESSION:
            await self.transition(State.DORMANT)

    async def _process_idle_loop(self):
        while True:
            await asyncio.sleep(10) # Check every 10 seconds
            now = time.time()
            
            if self.current_state == State.SESSION:
                # 1. Check for 15m silence
                if now - self.last_interaction_time > self.IDLE_TIMEOUT:
                    await self.transition(State.DORMANT)
                
                # 2. Check for 20m session limit
                elif now - self.session_start_time > self.SESSION_LIMIT:
                    await self.transition(State.DORMANT)
            
            elif self.current_state == State.PASSIVE_COGNITION:
                # If passive cognition has no work or after some time, return to dormant?
                # For now, stay in passive until a wake word (manual or event driven)
                pass

    def _create_event(self, event_type, payload=None, priority=60):
        from .event_bus import Event
        return Event(type=event_type, source="state_machine", payload=payload or {}, priority=priority)
