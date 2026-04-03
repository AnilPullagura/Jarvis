import webbrowser
import urllib.parse
import asyncio
from typing import Dict, Any, Optional
import uiautomation as auto
from jarvis2.workers.base_worker import BaseWorker, WorkerResult

class BrowserWorker(BaseWorker):
    """
    Deterministic Worker for Browser Operations in Jarvis 2.0.
    Handles opening URLs, searching, and scraping.
    """
    def __init__(self, event_bus):
        super().__init__(event_bus)
        self.bus.subscribe("EXECUTE_STEP", self._on_execute_step)

    async def validate(self, params: Dict[str, Any]) -> bool:
        # Basic URL validation
        action = params.get("action", "open")
        if action == "scrape":
            return True
        return bool(params.get("url") or params.get("query"))

    def _get_browser_url(self) -> Optional[str]:
        """Attempts to extract the URL from the active browser window."""
        try:
            # Try to find Chrome or Edge
            browser_windows = [w for w in auto.GetRootControl().GetChildren() if "Chrome" in w.Name or "Edge" in w.Name]
            if not browser_windows:
                return None
            
            window = browser_windows[0]
            # Address bar search
            address_bar = window.EditControl(Name="Address and search bar")
            if not address_bar.Exists(0):
                # Universal fallback
                for control in window.GetChildren():
                    if control.ControlType == auto.ControlType.EditControl:
                        val = control.GetValuePattern().Value
                        if val and ("http" in val or "www" in val or "." in val):
                            return val
                return None

            return address_bar.GetValuePattern().Value
        except Exception:
            return None

    async def execute(self, params: Dict[str, Any]) -> WorkerResult:
        from jarvis2.core.cancel_token import token
        if token.is_cancelled():
            return WorkerResult(success=False, error="Task cancelled by user.")

        action = params.get("action", "open") # open, search, scrape
        url = params.get("url")
        query = params.get("query")

        # Section 3.8: Browser Session Cleanup
        await self._cleanup_sessions()

        try:
            if action == "open" and url:
                if not (url.startswith("http://") or url.startswith("https://")):
                    url = f"https://{url}"
                
                await self.bus.emit(self._create_event("TASK_STARTED", payload={"action": "Opening browser."}))
                webbrowser.open(url)
                return WorkerResult(success=True, data={"url": url})
            
            elif action == "search" and query:
                await self.bus.emit(self._create_event("TASK_STARTED", payload={"action": "Searching the web."}))
                search_url = f"https://www.google.com/search?q={urllib.parse.quote(str(query))}"
                webbrowser.open(search_url)
                return WorkerResult(success=True, data={"query": query, "url": search_url})
            
            elif action == "scrape":
                url = url or self._get_browser_url()
                if not url:
                    return WorkerResult(success=False, error="No active browser URL found.")
                
                await self.bus.emit(self._create_event("TASK_STARTED", payload={"action": "Reading the current page."}))
                print(f"DEBUG [BrowserWorker]: Scraping '{url}'...")
                loop = asyncio.get_event_loop()
                content = await loop.run_in_executor(None, self._robust_scrape, url)
                
                # Section 3.5: Minimum content requirement
                if not content or len(content) < 500:
                    return WorkerResult(success=False, error=f"Scrape failed or insufficient content ({len(content) if content else 0} chars).")
                
                return WorkerResult(success=True, data={
                    "url": url,
                    "content": content,
                    "title": "Captured Page"
                })
            
            return WorkerResult(success=False, error="Invalid browser action or missing params.")
        except Exception as e:
            return WorkerResult(success=False, error=str(e))

    def _is_navigation_heavy(self, text: str) -> bool:
        # Section 3.5: Scraping Quality Guard
        if not text: return True
        links = text.count("|") + text.count("Home") + text.count("Menu")
        return links > 0.2 * len(text.split())

    def _robust_scrape(self, url: str) -> Optional[str]:
        """Three-tier fallback scraping chain with quality guards (Section 3.5)."""
        if not url: return None
        if not url.startswith("http"): url = f"https://{url}"
        
        # 1. Newspaper3k
        try:
            from newspaper import Article
            article = Article(url)
            article.download()
            article.parse()
            if article.text and not self._is_navigation_heavy(article.text) and len(article.text) >= 500:
                return article.text
        except Exception as e:
            print(f"DEBUG [BrowserWorker]: Newspaper3k failed or quality low: {e}")

        # 2. Readability-lxml
        try:
            import requests
            from readability import Document
            response = requests.get(url, timeout=10)
            doc = Document(response.text)
            summary = doc.summary()
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(summary, "lxml")
            text = soup.get_text(separator=' ', strip=True)
            if text and not self._is_navigation_heavy(text) and len(text) >= 500:
                return text
        except Exception as e:
            print(f"DEBUG [BrowserWorker]: Readability failed or quality low: {e}")

        # 3. Visible DOM Extraction (BS4)
        try:
            import requests
            from bs4 import BeautifulSoup
            response = requests.get(url, timeout=10)
            soup = BeautifulSoup(response.text, "lxml")
            
            # Clean junk
            for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
                tag.decompose()
            
            text = soup.get_text(separator=' ', strip=True)
            # Basic cleaning of multiple spaces
            import re
            text = re.sub(r'\s+', ' ', text)
            if text and len(text) >= 500:
                return text
        except Exception as e:
            print(f"DEBUG [BrowserWorker]: BS4 fallback failed: {e}")

        return None

    async def _cleanup_sessions(self):
        """Mock session cleanup: close inactive tabs (Section 3.8)."""
        pass

    async def _on_execute_step(self, event):
        worker_name = event.payload.get("worker")
        if worker_name != "BrowserWorker":
            return

        print(f"DEBUG [BrowserWorker]: Executing step for {event.payload.get('step_id')}")
        params = event.payload.get("params", {})
        
        if not await self.validate(params):
            await self.bus.emit(self._create_event("STEP_RESULT", payload={
                "task_id": event.payload["task_id"],
                "step_id": event.payload["step_id"],
                "success": False,
                "error": "Validation failed for browser params."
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
