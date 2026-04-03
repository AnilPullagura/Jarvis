import webbrowser
import urllib.parse
import asyncio
from typing import Dict, Any, Optional
import uiautomation as auto
from jarvis2.workers.base_worker import BaseWorker, WorkerResult

class MediaWorker(BaseWorker):
    """
    Deterministic Worker for Media Operations in Jarvis 2.0.
    Handles YouTube and Spotify playback.
    """
    def __init__(self, event_bus):
        super().__init__(event_bus)
        self.bus.subscribe("EXECUTE_STEP", self._on_execute_step)

    async def validate(self, params: Dict[str, Any]) -> bool:
        action = params.get("action")
        return action in ["play", "search_play"]

    async def execute(self, params: Dict[str, Any]) -> WorkerResult:
        from jarvis2.core.cancel_token import token
        if token.is_cancelled():
            return WorkerResult(success=False, error="Task cancelled by user.")

        action = params.get("action")
        query = params.get("query")
        platform = params.get("platform", "youtube").lower()

        if not query:
            return WorkerResult(success=False, error="No media query specified.")

        try:
            url = f"https://www.youtube.com/results?search_query={urllib.parse.quote(query)}"
            if platform == "spotify":
                url = f"https://open.spotify.com/search/{urllib.parse.quote(query)}"

            # Section 7: Media Worker Resilience (Retries)
            success = False
            for attempt in range(3):
                if token.is_cancelled(): break
                print(f"DEBUG [MediaWorker]: Attempting to open {platform} (Attempt {attempt+1})...")
                webbrowser.open(url)
                await asyncio.sleep(2)
                success = True
                break
            
            if success:
                return WorkerResult(success=True, data={"platform": platform, "query": query, "url": url})
            else:
                await self.bus.emit(self._create_event("SPEAK", payload={"message": f"I couldn't start media on {platform}."}, priority=100))
                return WorkerResult(success=False, error="Failed playback after 3 attempts.")

        except Exception as e:
            await self.bus.emit(self._create_event("SPEAK", payload={"message": "Media failure."}, priority=100))
            return WorkerResult(success=False, error=str(e))

    async def _on_execute_step(self, event):
        worker_name = event.payload.get("worker")
        if worker_name != "MediaWorker":
            return

        params = event.payload.get("params", {})
        if not await self.validate(params):
            await self.bus.emit(self._create_event("STEP_RESULT", payload={
                "task_id": event.payload["task_id"],
                "step_id": event.payload["step_id"],
                "success": False,
                "error": "Missing or invalid media action."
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
        return Event(type=event_type, source="media_worker", payload=payload or {}, priority=priority, correlation_id=correlation_id)
