import asyncio
import time
from typing import Dict, Any, Callable, Optional
from dataclasses import dataclass
from jarvis2.core.event_bus import Event

@dataclass
class ReasoningTask:
    task_type: str
    prompt: str
    future: asyncio.Future
    timestamp: float = time.time()

class ReasoningQueue:
    """
    Centralized Serializer for all LLM reasoning in Jarvis 2.0.
    Ensures FIFO processing and enforces cooldowns.
    """
    def __init__(self, event_bus):
        self.bus = event_bus
        self.queue = asyncio.Queue()
        self._active = False
        self._last_completion_time = 0
        self._cooldown = 20  # seconds as per contract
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
        """Submit a task and wait for result."""
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        task = ReasoningTask(task_type, prompt, future)
        await self.queue.put(task)
        print(f"DEBUG [ReasoningQueue]: Submitted {task_type} task.")
        return await future

    async def _process_loop(self):
        while self._active:
            task = await self.queue.get()
            
            # Enforce centralized cooldown
            elapsed = time.time() - self._last_completion_time
            if elapsed < self._cooldown:
                wait_time = self._cooldown - elapsed
                print(f"DEBUG [ReasoningQueue]: Cooldown active. Waiting {wait_time:.1f}s...")
                await asyncio.sleep(wait_time)

            print(f"DEBUG [ReasoningQueue]: Executing {task.task_type}...")
            try:
                # We emit a REASONING_REQUEST event for the actual LLMService to pick up
                # Or we call it directly if shared. As per contract 3.2: 
                # "Commander, Planner, Evaluator, SelfModel MUST NOT call LLM directly."
                
                # We'll use the LLMService instance here (managed by engine)
                from jarvis2.services.llm_service import LLMService
                llm = LLMService(event_bus=self.bus) 
                
                # Generate
                result = await llm.generate("You are Jarvis Reasoning Engine.", task.prompt)
                task.future.set_result(result)
            except Exception as e:
                task.future.set_exception(e)
            finally:
                self._last_completion_time = time.time()
                self.queue.task_done()
