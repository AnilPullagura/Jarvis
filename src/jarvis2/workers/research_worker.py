import asyncio
import time
from datetime import datetime
from typing import Dict, Any, Optional
import uiautomation as auto
from newspaper import Article
from jarvis2.workers.base_worker import BaseWorker, WorkerResult

class ResearchWorker(BaseWorker):
    """
    Deterministic Worker for Research Operations in Jarvis 2.0.
    Handles searching multiple sources or specialized scraping.
    STRICT: This worker performs NO reasoning.
    """
    def __init__(self, event_bus):
        super().__init__(event_bus)
        self.bus.subscribe("EXECUTE_STEP", self._on_execute_step)

    async def validate(self, params: Dict[str, Any]) -> bool:
        return bool(params.get("topic"))

    async def execute(self, params: Dict[str, Any]) -> WorkerResult:
        topic = params.get("topic")
        target_url = params.get("target_url")
        
        print(f"DEBUG [ResearchWorker]: Starting research on {topic}...")
        await self.bus.emit(self._create_event("TASK_STARTED", payload={"action": "Researching topic."}))
        
        # 1. Attempt Sourcing (Wikipedia or Direct)
        content = None
        url = target_url
        if not url:
            wiki_topic = topic.replace(" ", "_").title()
            url = f"https://en.wikipedia.org/wiki/{wiki_topic}"
        
        print(f"DEBUG [ResearchWorker]: Trying source: {url}")
        content = await self._smart_scrape_async(url)
        
        # 2. Fallback: Google Search + Interactive Capture
        if not content:
            print(f"DEBUG [ResearchWorker]: Direct source failed. Opening Google Search.")
            import webbrowser
            import urllib.parse
            search_url = f"https://www.google.com/search?q={urllib.parse.quote(str(topic))}"
            webbrowser.open(search_url)
            
            # Use SPEAK for direct instruction
            from jarvis2.core.event_bus import Event
            await self.bus.emit(Event(type="SPEAK", source="research_worker", payload={
                "message": "I couldn't find a direct source. I've opened a search; please click the best result and I'll capture it."
            }, priority=100))

            # Wait Loop (30s)
            start_wait = time.time()
            while (time.time() - start_wait) < 30:
                current_url = self._get_browser_url()
                if current_url and "google.com" not in current_url:
                    print(f"DEBUG [ResearchWorker]: Source detected: {current_url}. Capturing...")
                    content = await self._smart_scrape_async(current_url)
                    if content:
                        url = current_url
                        break
                await asyncio.sleep(2)
        
        if not content:
             return WorkerResult(success=False, error="Could not capture meaningful research data.")

        # 3. Success: Auto-name and return
        filename = f"research_{datetime.now().strftime('%Y_%m_%d_%H_%M')}.md"
        
        return WorkerResult(success=True, data={
            "topic": topic,
            "url": url,
            "content": content,
            "suggested_filename": filename
        })

    def _get_browser_url(self) -> Optional[str]:
        """UI Automation helper to get active URL."""
        try:
            browser_windows = [w for w in auto.GetRootControl().GetChildren() if "Chrome" in w.Name or "Edge" in w.Name]
            if not browser_windows: return None
            window = browser_windows[0]
            address_bar = window.EditControl(Name="Address and search bar")
            if not address_bar.Exists(0):
                for control in window.GetChildren():
                    if control.ControlType == auto.ControlType.EditControl:
                        val = control.GetValuePattern().Value
                        if val and ("http" in val or "www" in val or "." in val): return val
                return None
            return address_bar.GetValuePattern().Value
        except Exception:
            return None

    async def _smart_scrape_async(self, url: str) -> Optional[str]:
        """Thread-safe scraping."""
        def scrape():
            try:
                article = Article(url)
                article.download()
                article.parse()
                return article.text if article.text else None
            except: return None
        
        return await asyncio.get_event_loop().run_in_executor(None, scrape)

    async def _on_execute_step(self, event):
        worker_name = event.payload.get("worker")
        if worker_name != "ResearchWorker":
            return

        print(f"DEBUG [ResearchWorker]: Executing step for {event.payload.get('step_id')}")
        params = event.payload.get("params", {})
        
        if not await self.validate(params):
            await self.bus.emit(self._create_event("STEP_RESULT", payload={
                "task_id": event.payload["task_id"],
                "step_id": event.payload["step_id"],
                "success": False,
                "error": "Missing research topic."
            }, priority=100, correlation_id=event.correlation_id))
            return

        result = await self.execute(params)
        await self.bus.emit(self._create_event("STEP_RESULT", payload={
            "task_id": event.payload["task_id"],
            "step_id": event.payload["step_id"],
            "success": result.success,
            "data": result.data,
            "error": result.error
        }, priority=80, correlation_id=event.correlation_id))
