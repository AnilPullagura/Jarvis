import asyncio
from typing import Dict, Any
from jarvis2.workers.base_worker import BaseWorker, WorkerResult

class MockWorker(BaseWorker):
    """
    A simple mock worker for Batch 2 verification.
    """
    def __init__(self, event_bus):
        super().__init__(event_bus)
        self.bus.subscribe("EXECUTE_STEP", self._on_execute_step)

    async def validate(self, params: Dict[str, Any]) -> bool:
        return True

    async def execute(self, params: Dict[str, Any]) -> WorkerResult:
        # Simulate work
        sleep_time = params.get("sleep", 1)
        await asyncio.sleep(sleep_time)
        return WorkerResult(success=True, data={"status": "done"})

    async def _on_execute_step(self, event):
        worker_name = event.payload.get("worker")
        if worker_name != "MockWorker":
            return

        print(f"DEBUG [MockWorker]: Received execution request for {event.payload.get('step_id')}")
        result = await self.execute(event.payload.get("params", {}))
        
        # Emit result
        await self.bus.emit(self._create_event("STEP_RESULT", payload={
            "task_id": event.payload["task_id"],
            "step_id": event.payload["step_id"],
            "success": result.success,
            "data": result.data,
            "error": result.error,
            "recoverable": result.recoverable
        }, priority=80, correlation_id=event.correlation_id))
