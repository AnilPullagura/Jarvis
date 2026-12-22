import asyncio
from typing import Dict, Any
from jarvis2.workers.base_worker import BaseWorker, WorkerResult

class ChatWorker(BaseWorker):
    """
    The Storyteller: Conversation Mode Worker for Jarvis 2.0.
    Handles fluid, continuous conversation using MemoryLayer context.
    Proactively offers logical next steps.
    """
    def __init__(self, event_bus, llm_service, memory_layer):
        super().__init__(event_bus)
        self.llm = llm_service
        self.memory = memory_layer
        self.bus.subscribe("EXECUTE_STEP", self._on_execute_step)

    async def validate(self, params: Dict[str, Any]) -> bool:
        return bool(params.get("user_query"))

    async def execute(self, params: Dict[str, Any]) -> WorkerResult:
        from jarvis2.core.cancel_token import token
        if token.is_cancelled():
            return WorkerResult(success=False, error="Task cancelled by user.")

        user_query = params.get("user_query")
        
        # 1. Save user query to STM so Jarvis remembers the current context
        self.memory.add_to_stm("user", user_query)
        
        # 2. Pull Context from Memory
        recent_history = self.memory.get_context(limit=6) # Last 3 turns (user+assistant)
        context_str = "\n".join([f"{entry['role'].capitalize()}: {entry['content']}" for entry in recent_history])
        
        long_term_memories = self.memory.semantic_search(user_query, n_results=2)
        ltm_str = ""
        if long_term_memories:
            ltm_str = "RELEVANT PAST KNOWLEDGE (From Long-Term Memory):\n" + "\n".join([f"- {mem}" for mem in long_term_memories])

        # 3. Build the Proactive Chat Prompt
        system_prompt = f"""
        You are Jarvis in CONVERSATION MODE. You are a highly intelligent, empathetic, voice-first assistant.
        
        {ltm_str}
        
        CRITICAL RULES:
        1. BE EXTREMELY CONCISE. Your response MUST be 1 to 3 short sentences maximum. Never output long paragraphs.
        2. DO NOT output JSON. Output only the spoken text you want to say.
        3. BE PROACTIVE: End your short response with a quick question suggesting a logical next step.
        4. Read the conversation history carefully. If the user says something short like "yes" or "ok", they are agreeing to YOUR LAST SUGGESTION in the history.
        5. Keep responses fluid and natural for text-to-speech. No lists, asterisks, markdown, or code blocks.
        
        RECENT CONVERSATION HISTORY (Pay close attention to what Assistant just offered before the User's latest reply):
        {context_str}
        """

        try:
            # 3. Generate Response
            print("DEBUG [ChatWorker]: Generating conversational response...")
            # Force brevity and context binding into the user prompt directly
            strict_query = f"User said: '{user_query}'\n(CRITICAL INSTRUCTION: Respond directly to this keeping the history in mind. Response MUST be 1-2 tiny sentences. End with a proactive question.)"
            response = await self.llm.generate(system_prompt, strict_query)
            
            if not response:
                raise ValueError("Empty response from LLM")
                
            # 5. Save JARVIS response to STM
            self.memory.add_to_stm("assistant", response)
                
            # 6. Speak the response
            await self.bus.emit(self._create_event("SPEAK", payload={"message": response}, priority=90))
            
            # 7. The Magic Trick: Force the SpeechListener back on!
            # Instead of going DORMANT, we trick the system into thinking we just heard the wake word.
            # This keeps the conversation flowing without needing to say "Jarvis" again.
            # Give VoiceWorker a tiny moment to finish speaking or start speaking
            async def _wake_after_delay():
                await asyncio.sleep(0.5)
                from jarvis2.core.event_bus import Event
                await self.bus.emit(Event(type="WAKE_WORD_DETECTED", source="chat_worker", priority=100))
                
            asyncio.create_task(_wake_after_delay())

            return WorkerResult(success=True, data={"response": response})

        except Exception as e:
            print(f"ERROR [ChatWorker]: Conversation failed: {e}")
            await self.bus.emit(self._create_event("SPEAK", payload={"message": "I lost my train of thought. Let's start over."}))
            return WorkerResult(success=False, error=str(e))

    async def _on_execute_step(self, event):
        worker_name = event.payload.get("worker")
        if worker_name != "ChatWorker":
            return

        params = event.payload.get("params", {})
        if not await self.validate(params):
            await self.bus.emit(self._create_event("STEP_RESULT", payload={
                "task_id": event.payload["task_id"],
                "step_id": event.payload["step_id"],
                "success": False,
                "error": "No user query provided."
            }, priority=100))
            return

        result = await self.execute(params)
        await self.bus.emit(self._create_event("STEP_RESULT", payload={
            "task_id": event.payload["task_id"],
            "step_id": event.payload["step_id"],
            "success": result.success,
            "data": result.data,
            "error": result.error
        }, priority=80, correlation_id=event.correlation_id))

    def _create_event(self, event_type, payload=None, priority=80, correlation_id=""):
        from jarvis2.core.event_bus import Event
        return Event(type=event_type, source="chat_worker", payload=payload or {}, priority=priority, correlation_id=correlation_id)
