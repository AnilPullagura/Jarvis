import asyncio
import time
import uuid
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, field

@dataclass
class TaskStep:
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    worker_name: str = ""
    params: Dict[str, Any] = field(default_factory=dict)
    status: str = "pending" # pending, running, completed, failed
    result: Any = None
    error: Optional[str] = None

@dataclass
class Task:
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    goal: str = ""
    steps: List[TaskStep] = field(default_factory=list)
    priority: int = 80
    correlation_id: str = ""
    status: str = "pending" # pending, running, waiting_user, failed, completed
    current_step_index: int = 0
    context: Dict[str, Any] = field(default_factory=dict)

class TaskQueue:
    """
    Priority-based, resumable Task Queue for Jarvis 2.0.
    Enforces the single-agent execution lock.
    """
    def __init__(self, event_bus):
        self.bus = event_bus
        self.queue = asyncio.PriorityQueue()
        self.active_task: Optional[Task] = None
        self.task_start_time: float = 0
        self.execution_lock = asyncio.Lock()
        self._running = False
        self._paused = False

    def is_busy(self) -> bool:
        return self.active_task is not None

    def get_busy_time(self) -> float:
        if self.active_task:
            return time.time() - self.task_start_time
        return 0

    async def start(self):
        self._running = True
        self.bus.subscribe("PLAN_READY", self._on_plan_ready)
        self.bus.subscribe("TASK_PAUSE_REQUEST", self._on_pause)
        self.bus.subscribe("TASK_RESUME_REQUEST", self._on_resume)
        self.bus.subscribe("TASK_CANCEL_REQUEST", self._on_cancel)
        self.bus.subscribe("STEP_CONFIRMED", self._on_step_confirmed)
        self.bus.subscribe("STEP_FAILED", self._on_step_failed)
        self._step_futures = {} # step_id: Future
        asyncio.create_task(self._process_loop())
        print("DEBUG [TaskQueue]: Started.")

    async def _on_plan_ready(self, event):
        """Triggered when the Planner finishes decomposition."""
        goal = event.payload.get("goal")
        steps_data = event.payload.get("steps", [])
        correlation_id = event.correlation_id
        
        steps = [TaskStep(worker_name=s["worker"], params=s["params"]) for s in steps_data]
        task = Task(goal=goal, steps=steps, priority=event.priority, correlation_id=correlation_id)
        
        # Priority mapping: Lower value in PriorityQueue = Higher priority
        # We add time.time() to resolve priority ties without comparing Task objects.
        print(f"DEBUG [TaskQueue]: Putting task into queue: {task.goal}", flush=True)
        await self.queue.put((-task.priority, time.time(), task))
        print(f"DEBUG [TaskQueue]: Task enqueued: {goal} ({len(steps)} steps)", flush=True)
        for i, s in enumerate(steps):
             print(f"  Step {i+1}: {s.worker_name} -> {s.params}", flush=True)

    async def _on_pause(self, event):
        self._paused = True
        print("DEBUG [TaskQueue]: Execution paused.")

    async def _on_resume(self, event):
        self._paused = False
        print("DEBUG [TaskQueue]: Execution resumed.")

    async def _on_cancel(self, event):
        if self.active_task:
            self.active_task.status = "failed"
            print(f"DEBUG [TaskQueue]: Active task cancelled: {self.active_task.goal}")
            self.active_task = None
        # Drain queue if needed or just mark as handled

    async def _on_step_confirmed(self, event):
        step_id = event.payload.get("step_id")
        if step_id in self._step_futures:
            self._step_futures[step_id].set_result({
                "success": True, 
                "data": event.payload.get("data", {})
            })

    async def _on_step_failed(self, event):
        step_id = event.payload.get("step_id")
        if step_id in self._step_futures:
            error = event.payload.get("error", "Unknown error")
            self._step_futures[step_id].set_result({"success": False, "error": error})

    async def _process_loop(self):
        while self._running:
            if self._paused or self.active_task:
                await asyncio.sleep(1)
                continue

            try:
                # Wait for next task if none active
                # Unpack (-priority, timestamp, task)
                priority_neg, ts, task = await self.queue.get()
                async with self.execution_lock:
                    self.active_task = task
                    await self._run_task(task)
                    self.active_task = None
                
                self.queue.task_done()
            except Exception as e:
                print(f"ERROR [TaskQueue]: Loop error: {e}")
                await asyncio.sleep(1)

    async def _run_task(self, task: Task):
        print(f"DEBUG [TaskQueue]: Starting task: {task.goal}")
        task.status = "running"
        self.task_start_time = time.time()
        
        while task.current_step_index < len(task.steps):
            if self._paused:
                await asyncio.sleep(1)
                continue
            
            # If task was cancelled from under us
            from .cancel_token import token
            if self.active_task is None or self.active_task.id != task.id or token.is_cancelled():
                print(f"DEBUG [TaskQueue]: Terminating Task Loop for {task.goal} (Cancelled)")
                task.status = "failed"
                return
            
            step = task.steps[task.current_step_index]
            step.status = "running"
            
            # Merge step params with task context (Task context has priority for piped data)
            merged_params = {**step.params, **task.context}
            
            # Emit execution request to workers
            await self.bus.emit(self._create_event("EXECUTE_STEP", payload={
                "task_id": task.id,
                "step_id": step.id,
                "worker": step.worker_name,
                "params": merged_params
            }, priority=task.priority, correlation_id=task.correlation_id))

            # Wait for ObservationEngine to confirm result
            # In Batch 2, we simulate this expectation or wait for an event.
            # Real implementation will wait for STEP_CONFIRMED or STEP_FAILED.
            # For skeleton, we'll wait for a specific internal signal.
            result = await self._wait_for_step_result(step.id)
            
            if result["success"]:
                step.status = "completed"
                # Pipe data into task context for next steps
                task.context.update(result.get("data", {}))
                task.current_step_index += 1
            else:
                step.status = "failed"
                task.status = "failed"
                print(f"DEBUG [TaskQueue]: Step failed: {step.error}")
                break
        
        if task.status != "failed":
            task.status = "completed"
            await self.bus.emit(self._create_event("TASK_COMPLETED", payload={"goal": task.goal, "message": "Task completed successfully."}, priority=100))
        else:
            await self.bus.emit(self._create_event("TASK_FAILED", payload={"goal": task.goal, "reason": "Task execution failed."}, priority=100))

    async def _wait_for_step_result(self, step_id, timeout=120.0):
        """Wait for ObservationEngine to report back via the EventBus."""
        loop = asyncio.get_running_loop()
        self._step_futures[step_id] = loop.create_future()
        try:
            result = await asyncio.wait_for(self._step_futures[step_id], timeout=timeout)
            return result
        except asyncio.TimeoutError:
            print(f"ERROR [TaskQueue]: Step {step_id} timed out after {timeout}s.")
            return {"success": False, "error": f"Step timed out waiting for ObservationEngine."}
        finally:
            if step_id in self._step_futures:
                del self._step_futures[step_id]

    def _create_event(self, event_type, payload=None, priority=80, correlation_id=""):
        from jarvis2.core.event_bus import Event
        return Event(type=event_type, source="task_queue", payload=payload or {}, priority=priority, correlation_id=correlation_id)
        from jarvis2.core.event_bus import Event
        return Event(type=event_type, source="task_queue", payload=payload or {}, priority=priority, correlation_id=correlation_id)
