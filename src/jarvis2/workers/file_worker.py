import os
import asyncio
from typing import Dict, Any
from jarvis2.workers.base_worker import BaseWorker, WorkerResult

class FileWorker(BaseWorker):
    """
    Deterministic Worker for File Operations in Jarvis 2.0.
    Handles CREATE_FILE and APPEND_TO_FILE equivalent logic via atomic steps.
    """
    def __init__(self, event_bus):
        super().__init__(event_bus)
        self.bus.subscribe("EXECUTE_STEP", self._on_execute_step)
        self.base_dir = os.path.join(os.path.expanduser("~"), "Downloads", "Jarvis 2.0")
        os.makedirs(self.base_dir, exist_ok=True)

    async def validate(self, params: Dict[str, Any]) -> bool:
        path = params.get("path") or params.get("suggested_filename")
        if not path:
            return False
            
        # Allow relative paths (they will be joined to base_dir)
        if not os.path.isabs(path):
            return True
        
        # Safe directory check for absolute paths
        safe_dirs = ["Downloads", "Documents", "Desktop", "tmp"]
        return any(d in path for d in safe_dirs)

    async def execute(self, params: Dict[str, Any]) -> WorkerResult:
        path = params.get("path") or params.get("suggested_filename")
        if not path:
             return WorkerResult(success=False, error="No path or filename provided.")
             
        # Resolve relative paths to base_dir
        if not os.path.isabs(path):
            path = os.path.join(self.base_dir, path)
            
        content = params.get("content", "")
        mode = params.get("mode", "write") # write or append

        try:
            # Section 5.3: Speech intent
            intent = "Saving your report." if mode == "write" else "Updating file."
            await self.bus.emit(self._create_event("TASK_STARTED", payload={"action": intent}))
            
            # Ensure directory exists
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            
            write_mode = "w" if mode == "write" else "a"
            with open(path, write_mode, encoding="utf-8") as f:
                f.write(content)
            
            return WorkerResult(success=True, data={"path": path, "action": mode})
        except Exception as e:
            return WorkerResult(success=False, error=str(e), recoverable=True)

    async def _on_execute_step(self, event):
        worker_name = event.payload.get("worker")
        if worker_name != "FileWorker":
            return

        print(f"DEBUG [FileWorker]: Executing step for {event.payload.get('step_id')}")
        params = event.payload.get("params", {})
        
        # 1. Validate
        if not await self.validate(params):
            await self.bus.emit(self._create_event("STEP_RESULT", payload={
                "task_id": event.payload["task_id"],
                "step_id": event.payload["step_id"],
                "success": False,
                "error": "Path validation failed (Sandbox violation).",
                "recoverable": False
            }, priority=100, correlation_id=event.correlation_id))
            return

        # 2. Execute
        result = await self.execute(params)
        
        # 3. Emit result (ObservationEngine will verify)
        await self.bus.emit(self._create_event("STEP_RESULT", payload={
            "task_id": event.payload["task_id"],
            "step_id": event.payload["step_id"],
            "success": result.success,
            "data": result.data,
            "error": result.error,
            "recoverable": result.recoverable
        }, priority=80, correlation_id=event.correlation_id))
