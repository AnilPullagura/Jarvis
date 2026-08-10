import asyncio
import time
import json
from typing import Dict, Any, Optional
from jarvis2.core.event_bus import Event

class Commander:
    """
    Intelligence Module: Goal Extractor for Jarvis 2.0.
    Converts natural language into a structured GOAL object.
    """
    def __init__(self, event_bus, llm_service):
        self.bus = event_bus
        self.llm = llm_service
        self.conversation_mode = False

    async def start(self):
        self.bus.subscribe("USER_SPEECH", self._on_user_speech)
        print("DEBUG [Commander]: Initialized.")

    async def _on_user_speech(self, event):
        text = event.payload.get("text", "").strip().lower()
        # Ignore isolated wake words transcribed as commands
        if not text or text in ["jarvis", "jarvis.", "jarvis!"]:
            return

        print(f"Captured (Whisper): '{text}'")

        # Hallucination filter
        if "i am ready to serve the captain" in text or "serve the captain" in text:
            print("DEBUG [Commander]: Hallucination detected.")
            await self.bus.emit(Event(priority=100, type="SPEAK", source="commander", payload={
                "message": "Hallucination filtered. Standing by for next command."
            }))
            # Reset the system to dormant/session to wait for the next command
            await self.bus.emit(Event(type="TASK_COMPLETED", source="commander", priority=100))
            return

        if any(trigger in text for trigger in ["start conversation mode", "enter conversation mode", "open story teller mode", "open storyteller mode", "its story time", "it's story time"]):
            self.conversation_mode = True
            await self.bus.emit(Event(priority=100, type="MODE_CHANGED", source="commander", payload={"conversation_mode": True}))
            await self.bus.emit(Event(priority=100, type="SPEAK", source="commander", payload={
                "message": "Conversation mode activated. Let's chat."
            }))
            # Keep mic open proactively
            await asyncio.sleep(1.0)
            await self.bus.emit(Event(type="WAKE_WORD_DETECTED", source="commander", priority=100))
            return

        if any(trigger in text for trigger in ["back to normal", "exit conversation mode", "stop conversation"]):
            self.conversation_mode = False
            await self.bus.emit(Event(priority=100, type="MODE_CHANGED", source="commander", payload={"conversation_mode": False}))
            await self.bus.emit(Event(priority=100, type="SPEAK", source="commander", payload={
                "message": "Returning to standard operating protocols."
            }))
            # Let it go to DORMANT normally
            await self.bus.emit(Event(type="TASK_COMPLETED", source="commander", priority=100))
            return
            
        if any(trigger in text for trigger in ["jarvis shutdown", "jarvis switch off", "good bye jarvis", "shuts down system", "shut down system", "shutdown system", "shutdown jarvis", "switch off jarvis"]):
            await self.bus.emit(Event(priority=100, type="SPEAK", source="commander", payload={
                "message": "Shutting down. Goodbye, captain."
            }))
            # Give TTS time to speak before cutting power
            await asyncio.sleep(2.5)
            await self.bus.emit(Event(priority=100, type="SYSTEM_SHUTDOWN", source="commander"))
            return

        # 2. Route based on active mode
        if self.conversation_mode:
            # Bypass JSON goal extraction, just wrap it for the Planner/ChatWorker
            goal_data = {
                "goal": "chat",
                "constraints": {"user_query": text},
                "confidence": 1.0
            }
        else:
            goal_data = await self._extract_goal(text)
        
        if goal_data and goal_data.get("goal"):
            confidence = goal_data.get("confidence", 0)
            if confidence < 0.6:
                # Section 5.1: Low confidence feedback
                await self.bus.emit(Event(priority=100, type="SPEAK", source="commander", payload={
                    "message": "I didn't catch that clearly."
                }))
                return

            await self.bus.emit(Event(priority=80, type="GOAL_READY", payload=goal_data, correlation_id=event.correlation_id))
        else:
            # Prevent silent failures
            print(f"WARNING [Commander]: Goal extraction failed or empty JSON returned.")
            await self.bus.emit(Event(priority=100, type="SPEAK", source="commander", payload={
                "message": "I encountered an error processing that goal. Please try again."
            }))
            # Emit fail event to reset state machine
            await self.bus.emit(Event(priority=100, type="TASK_FAILED", source="commander", payload={"reason": "Goal extraction failed."}))

    async def _extract_goal(self, text: str) -> Optional[Dict[str, Any]]:
        system_prompt = """
        You are the Commander of Jarvis 2.0.
        Convert messy user speech into a structured GOAL.
        
        RULES:
        1. Output ONLY valid JSON.
        2. Extract high-level 'goal' as a clear sentence.
        3. Extract 'constraints' (filename, website, etc).
        4. Assign 'confidence' (0.0 to 1.0).
        """
        user_prompt = f"User said: {text}"
        
        try:
            return await self.llm.generate_json(system_prompt, user_prompt)
        except Exception as e:
            print(f"ERROR [Commander]: Extraction failed: {e}")
            return None
