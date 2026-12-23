"""Conversation mode ChatWorker with rule-based chat/chat_deep routing & thinking strip (6.4b)."""

from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

from jarvis2.config import load_config
from jarvis2.core.cancel_token import token as global_token
from jarvis2.services.llm_service import strip_thinking
from jarvis2.workers.base_worker import BaseWorker, WorkerResult

_STABLE_PERSONA = (
    "You are Jarvis, a concise, helpful, voice-first local AI assistant. "
    "Respond in 1 to 3 short spoken sentences unless the user asks for detail. "
    "Output only plain spoken text — no markdown, lists, asterisks, JSON, or thinking tags."
)


def route_chat_profile(query: str, config: Optional[Dict[str, Any]] = None) -> str:
    """Route short/simple chat to 'chat' (fast, no-think) and analytical queries to 'chat_deep'."""
    cfg = config if config is not None else load_config()
    routing = cfg.get("llm", {}).get("chat_routing", {})
    deep_words = int(routing.get("deep_if_words_over", 40))
    keywords = [str(k).lower() for k in routing.get("deep_keywords", [])]
    text = (query or "").strip()
    lower = text.lower()
    if "think about it" in lower or len(text.split()) > deep_words:
        return "chat_deep"
    if any(kw in lower for kw in keywords):
        return "chat_deep"
    return "chat"


class ChatWorker(BaseWorker):
    def __init__(self, event_bus, llm_service, memory_layer, config: Optional[Dict[str, Any]] = None):
        super().__init__(event_bus)
        self.llm = llm_service
        self.memory = memory_layer
        self.config = config if config is not None else load_config()
        self.bus.subscribe("EXECUTE_STEP", self._on_execute_step)

    async def validate(self, params: Dict[str, Any]) -> bool:
        return bool(params.get("user_query"))

    async def execute(self, params: Dict[str, Any]) -> WorkerResult:
        if global_token.is_cancelled():
            return WorkerResult(success=False, error="Task cancelled by user.")

        user_query = str(params.get("user_query", "")).strip()
        profile = route_chat_profile(user_query, self.config)

        # Prefix-cacheable order: stable persona -> retrieved memories (<=3) -> last <=6 turns
        ltm = self.memory.semantic_search(user_query, n_results=3) if self.memory else []
        recent = self.memory.get_context(limit=6) if self.memory else []

        system_prompt = _STABLE_PERSONA
        if ltm:
            system_prompt += "\n\nRELEVANT MEMORY:\n" + "\n".join(f"- {m[:240]}" for m in ltm)

        history = [{"role": e["role"], "content": e["content"]} for e in recent if e.get("role") in ("user", "assistant")]

        if self.memory:
            self.memory.add_to_stm("user", user_query)

        try:
            chunks = []
            if hasattr(self.llm, "stream_chat"):
                async for chunk in self.llm.stream_chat(system_prompt, user_query, history=history, profile=profile):
                    chunks.append(chunk)
                response = strip_thinking("".join(chunks))
            else:
                response = strip_thinking(await self.llm.generate(system_prompt, user_query, profile=profile))

            if not response:
                raise ValueError("Empty response from LLM")

            if self.memory:
                self.memory.add_to_stm("assistant", response)

            await self.bus.emit(self._create_event("SPEAK", payload={"message": response}, priority=90))
            return WorkerResult(success=True, data={"response": response, "profile": profile})
        except Exception as e:
            print(f"ERROR [ChatWorker]: {e}")
            await self.bus.emit(self._create_event("SPEAK", payload={"message": "I hit an error generating a reply."}))
            return WorkerResult(success=False, error=str(e))

    async def _on_execute_step(self, event):
        if event.payload.get("worker") != "ChatWorker":
            return
        params = event.payload.get("params", {})
        if not await self.validate(params):
            await self.bus.emit(
                self._create_event(
                    "STEP_RESULT",
                    payload={"task_id": event.payload["task_id"], "step_id": event.payload["step_id"], "success": False, "error": "No user query provided."},
                    priority=100,
                )
            )
            return
        result = await self.execute(params)
        await self.bus.emit(
            self._create_event(
                "STEP_RESULT",
                payload={"task_id": event.payload["task_id"], "step_id": event.payload["step_id"], "success": result.success, "data": result.data, "error": result.error},
                priority=80,
                correlation_id=event.correlation_id,
            )
        )

    def _create_event(self, event_type, payload=None, priority=80, correlation_id=""):
        from jarvis2.core.event_bus import Event
        return Event(type=event_type, source="chat_worker", payload=payload or {}, priority=priority, correlation_id=correlation_id)
