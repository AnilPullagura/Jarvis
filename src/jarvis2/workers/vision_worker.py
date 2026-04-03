import asyncio
import base64
import os
from typing import Dict, Any
import mss
import ollama

from jarvis2.workers.base_worker import BaseWorker, WorkerResult

class VisionWorker(BaseWorker):
    """
    The Watcher: Multi-modal Vision Worker for Jarvis 2.0.
    Captures the screen and uses an offline vision model (e.g., moondream)
    to analyze errors or answer queries about the user's screen.
    """
    def __init__(self, event_bus):
        super().__init__(event_bus)
        self.bus.subscribe("EXECUTE_STEP", self._on_execute_step)
        # Default to moondream for offline, lightweight vision
        self.vision_model = "moondream"

    async def validate(self, params: Dict[str, Any]) -> bool:
        action = params.get("action")
        return action in ["analyze_screen", "find_error"]

    def _capture_screen_base64(self) -> str:
        """Silently captures the primary monitor and returns base64 string."""
        screenshot_path = "tmp_vision_capture.png"
        try:
            with mss.mss() as sct:
                # monitor 1 is usually the primary
                monitor = sct.monitors[1]
                sct.shot(mon=1, output=screenshot_path)
            
            with open(screenshot_path, "rb") as img_file:
                encoded = base64.b64encode(img_file.read()).decode('utf-8')
                
            # Clean up the temp file
            if os.path.exists(screenshot_path):
                os.remove(screenshot_path)
                
            return encoded
        except Exception as e:
            print(f"ERROR [VisionWorker]: Failed to capture screen: {e}")
            if os.path.exists(screenshot_path):
                os.remove(screenshot_path)
            return ""

    async def execute(self, params: Dict[str, Any]) -> WorkerResult:
        from jarvis2.core.cancel_token import token
        if token.is_cancelled():
            return WorkerResult(success=False, error="Task cancelled by user.")

        query = params.get("query", "Look at this screen. I am getting an error in my code. What am I missing? Be concise.")
        
        await self.bus.emit(self._create_event("TASK_STARTED", payload={"action": "Analyzing your screen now."}))

        # 1. Capture screen
        base64_image = self._capture_screen_base64()
        if not base64_image:
            await self.bus.emit(self._create_event("SPEAK", payload={"message": "I was unable to capture your screen."}))
            return WorkerResult(success=False, error="Screen capture failed.")

        # 2. Query Offline Vision Model
        try:
            print(f"DEBUG [VisionWorker]: Sending image to {self.vision_model}...")
            
            # Run the blocking ollama call in an executor so it doesn't freeze the event loop
            loop = asyncio.get_event_loop()
            
            def _ask_ollama():
                return ollama.chat(
                    model=self.vision_model,
                    messages=[{
                        'role': 'user',
                        'content': f"You are Jarvis, a helpful AI assistant. Answer this query based ONLY on the provided image: {query} Keep your answer brief, conversational, and helpful.",
                        'images': [base64_image]
                    }]
                )

            response = await loop.run_in_executor(None, _ask_ollama)
            answer = response.get('message', {}).get('content', "I couldn't analyze the image clearly.")

            # 3. Speak the result
            await self.bus.emit(self._create_event("SPEAK", payload={"message": answer}))
            
            return WorkerResult(success=True, data={"vision_analysis": answer})

        except Exception as e:
            error_msg = f"Vision analysis failed: {e}. Is the {self.vision_model} model installed?"
            print(f"ERROR [VisionWorker]: {error_msg}")
            await self.bus.emit(self._create_event("SPEAK", payload={"message": "I'm sorry, my vision model encountered an error."}))
            return WorkerResult(success=False, error=str(e))

    async def _on_execute_step(self, event):
        worker_name = event.payload.get("worker")
        if worker_name != "VisionWorker":
            return

        params = event.payload.get("params", {})
        if not await self.validate(params):
            await self.bus.emit(self._create_event("STEP_RESULT", payload={
                "task_id": event.payload["task_id"],
                "step_id": event.payload["step_id"],
                "success": False,
                "error": "Invalid vision parameters."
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
        return Event(type=event_type, source="vision_worker", payload=payload or {}, priority=priority, correlation_id=correlation_id)
