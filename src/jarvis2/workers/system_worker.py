import os
import subprocess
import asyncio
import glob
from typing import Dict, Any, List
from jarvis2.workers.base_worker import BaseWorker, WorkerResult

class SystemWorker(BaseWorker):
    """
    Deterministic Worker for System Operations in Jarvis 2.0.
    Handles App launching and Fuzzy local file search.
    """
    def __init__(self, event_bus):
        super().__init__(event_bus)
        self.bus.subscribe("EXECUTE_STEP", self._on_execute_step)
        self.search_roots = [
            os.path.join(os.path.expanduser("~"), "Desktop"),
            os.path.join(os.path.expanduser("~"), "Documents"),
            os.path.join(os.path.expanduser("~"), "Downloads")
        ]

    async def validate(self, params: Dict[str, Any]) -> bool:
        action = params.get("action")
        return action in ["open_app", "find_file"]

    async def execute(self, params: Dict[str, Any]) -> WorkerResult:
        from jarvis2.core.cancel_token import token
        if token.is_cancelled():
            return WorkerResult(success=False, error="Task cancelled by user.")

        action = params.get("action")
        target = params.get("target") # App name or filename pattern

        if not target:
            return WorkerResult(success=False, error="No target specified for system action.")

        try:
            if action == "open_app":
                # Section 6: App Open Confidence Check
                candidate, score = self._calculate_confidence(target)
                if score < 0.65:
                    print(f"DEBUG [SystemWorker]: Low confidence ({score}) for '{target}'. Asking for confirmation.")
                    await self.bus.emit(self._create_event("TTS_SPEAK", payload={"text": f"I'm not exactly sure, but did you want to open {candidate}?"}, priority=100))
                    return WorkerResult(success=False, error=f"Low confidence ({score}) for app '{candidate}'.")
                
                return await self._open_app(candidate)
            elif action == "find_file":
                return await self._find_and_open_file(target)
            
            return WorkerResult(success=False, error=f"Unknown system action: {action}")
        except Exception as e:
            return WorkerResult(success=False, error=str(e))

    def _calculate_confidence(self, app_name: str) -> (str, float):
        """Simple confidence scoring for app names."""
        known_apps = {
            "notepad": 1.0, "calculator": 1.0, "chrome": 1.0, "edge": 1.0,
            "spotify": 1.0, "code": 0.8, "editor": 0.5, "browser": 0.4
        }
        name_lower = app_name.lower()
        if name_lower in known_apps:
            return app_name, known_apps[name_lower]
        
        # Simple fuzzy match
        for known, score in known_apps.items():
            if known in name_lower or name_lower in known:
                return known, score * 0.7
        return app_name, 0.3

    async def _open_app(self, app_name: str) -> WorkerResult:
        """Launches an app via Windows Start."""
        print(f"DEBUG [SystemWorker]: Launching app '{app_name}'...")
        try:
            # Use 'start' command via shell to let Windows handle fuzzy resolution
            # e.g., 'start notepad'
            subprocess.Popen(f"start {app_name}", shell=True)
            
            # Simple verification: wait a bit and hope no error occurred
            await asyncio.sleep(1)
            return WorkerResult(success=True, data={"app": app_name, "method": "shell_start"})
        except Exception as e:
            return WorkerResult(success=False, error=f"Failed to launch {app_name}: {e}")

    async def _find_and_open_file(self, pattern: str) -> WorkerResult:
        """Fuzzy searches for a file in common roots and opens the first match."""
        print(f"DEBUG [SystemWorker]: Searching for file matching '{pattern}'...")
        
        matches = []
        for root in self.search_roots:
            if not os.path.exists(root): continue
            # Recursive search (capped at depth 2 for speed)
            for ext in ["", ".txt", ".pdf", ".docx", ".xlsx", ".md"]:
                search_pattern = os.path.join(root, "**", f"*{pattern}*{ext}")
                matches.extend(glob.glob(search_pattern, recursive=True))
                if matches: break
            if matches: break

        if not matches:
            return WorkerResult(success=False, error=f"No file found matching '{pattern}' in common directories.")

        first_match = matches[0]
        print(f"DEBUG [SystemWorker]: Found match: {first_match}. Opening...")
        
        try:
            os.startfile(first_match)
            return WorkerResult(success=True, data={"file_path": first_match, "match_count": len(matches)})
        except Exception as e:
            return WorkerResult(success=False, error=f"Found file but failed to open: {e}")

    async def _on_execute_step(self, event):
        worker_name = event.payload.get("worker")
        if worker_name != "SystemWorker":
            return

        params = event.payload.get("params", {})
        if not await self.validate(params):
            await self.bus.emit(self._create_event("STEP_RESULT", payload={
                "task_id": event.payload["task_id"],
                "step_id": event.payload["step_id"],
                "success": False,
                "error": "Missing or invalid system action."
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
        return Event(type=event_type, source="system_worker", payload=payload or {}, priority=priority, correlation_id=correlation_id)
