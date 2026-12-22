"""Serialized FIFO reasoning queue backed by shared local LLMService."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any, Optional


@dataclass
class ReasoningTask:
    task_type: str
    prompt: str
    future: asyncio.Future
    timestamp: float = time.time()


class ReasoningQueue:
    """Serializes local LLM calls without any artificial 20-second cooldown."""

    def __init__(self, event_bus, llm_service=None):
        self.bus = event_bus
        self.llm = llm_service
        self.queue: "asyncio.Queue[ReasoningTask]" = asyncio.Queue()
        self._active = False
        self._loop_task = None

    async def start(self):
        self._active = True
        self._loop_task = asyncio.create_task(self._process_loop())
        print("DEBUG [ReasoningQueue]: Loop started.")

    async def stop(self):
        self._active = False
        if self._loop_task:
            self._loop_task.cancel()

    async def submit(self, task_type: str, prompt: str) -> Any:
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        await self.queue.put(ReasoningTask(task_type, prompt, future))
        return await future

    async def _process_loop(self):
        while self._active:
            task = await self.queue.get()
            try:
                if self.llm is None:
                    from jarvis2.services.llm_service import LLMService
                    self.llm = LLMService(event_bus=self.bus)
                result = await self.llm.generate("You are Jarvis Reasoning Engine.", task.prompt)
                task.future.set_result(result)
            except Exception as e:
                task.future.set_exception(e)
            finally:
                self.queue.task_done()
