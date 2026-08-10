import asyncio
import os

class ObservationEngine:
    """
    Central verification authority for Jarvis 2.0.
    Workers report results, but the ObservationEngine determines reality.
    """
    def __init__(self, event_bus):
        self.bus = event_bus

    async def start(self):
        self.bus.subscribe("STEP_RESULT", self._on_step_result)
        self.bus.subscribe("DIAGNOSTIC_REPORT", self._on_diagnostic_report)
        os.makedirs("logs", exist_ok=True)
        print("DEBUG [ObservationEngine]: Started.")

    async def _on_diagnostic_report(self, event):
        """Section 13: Log structured diagnostics."""
        await self._log_diagnostic(event.payload)

    async def _on_step_result(self, event):
        """Triggered when a worker finishes a step."""
        success = event.payload.get("success", False)
        worker = event.source
        data = event.payload.get("data", {})
        
        # Central Verification Logic
        if success:
            verification = await self._verify_reality(worker, data)
            if verification:
                print(f"DEBUG [ObservationEngine]: Step CONFIRMED for {worker}")
                await self.bus.emit(self._create_event("STEP_CONFIRMED", payload=event.payload, priority=80, correlation_id=event.correlation_id))
            else:
                print(f"DEBUG [ObservationEngine]: Step FAILED verification for {worker}. Data: {data}")
                payload = event.payload.copy()
                payload["error"] = f"Verification failed for {worker}"
                payload["worker"] = worker
                await self.bus.emit(self._create_event("STEP_FAILED", payload=payload, priority=100, correlation_id=event.correlation_id))
                await self._log_diagnostic(payload)
        else:
            await self.bus.emit(self._create_event("STEP_FAILED", payload=event.payload, priority=100, correlation_id=event.correlation_id))
            await self._log_diagnostic(event.payload)

    async def _verify_reality(self, worker, data):
        """Perform real-world checks with strict path verification (Section 3.9)."""
        # Section 3.9: Path Verification
        output_dir = os.path.abspath(os.getcwd()) # For skeleton, use project root

        # 1. FileWorker Verification
        if worker == "FileWorker":
            file_path = data.get("path")
            if not file_path: return False
            
            abs_path = os.path.abspath(file_path)
            print(f"DEBUG [ObservationEngine]: Verifying path: {abs_path}")
            
            # 1. Must exist
            if not os.path.exists(abs_path): return False
            # 2. Correct directory (Section 3.9)
            if not abs_path.startswith(output_dir):
                print(f"ERROR [ObservationEngine]: Path escape detected! {abs_path}")
                return False
            # 3. Size > 0
            if os.path.getsize(abs_path) == 0:
                print(f"ERROR [ObservationEngine]: Empty file rejected.")
                return False
            return True
        
        # 2. ResearchWorker Verification
        if worker == "ResearchWorker":
            # Validation: We have content and a topic
            return bool(data.get("content") and data.get("topic"))

        # 3. BrowserWorker Verification
        if worker == "BrowserWorker":
            if "content" in data:
                return bool(data["content"])
            return True

        # 4. SystemWorker Verification
        if worker == "SystemWorker":
            action = data.get("action")
            if action == "find_file":
                return bool(data.get("file_path") and os.path.exists(data["file_path"]))
            return True # open_app is hard to verify instantly without process name

        # 5. MediaWorker Verification
        if worker == "MediaWorker":
            # Just verify we have a URL
            return bool(data.get("url"))
        
        return True

    async def _log_diagnostic(self, payload):
        """Append failure/diagnostic to logs/diagnostics.jsonl (Section 13.5)."""
        import json
        import time
        entry = {
            "timestamp": time.time(),
            "data": payload
        }
        try:
            with open("logs/diagnostics.jsonl", "a") as f:
                f.write(json.dumps(entry) + "\n")
        except Exception as e:
            print(f"ERROR [ObservationEngine]: Failed to write log: {e}")

    def _create_event(self, event_type, payload=None, priority=80, correlation_id=""):
        from jarvis2.core.event_bus import Event
        return Event(type=event_type, source="observation_engine", payload=payload or {}, priority=priority, correlation_id=correlation_id)
