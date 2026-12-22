"""Multi-source local SearXNG ResearchWorker (no hosted search APIs or Google wait)."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

import requests
from bs4 import BeautifulSoup

from jarvis2.config import load_config
from jarvis2.core.cancel_token import CancelToken, token as global_token
from jarvis2.workers.base_worker import BaseWorker, WorkerResult
from jarvis2.workers.browser_session import BrowserSession, validate_http_url


def _extract_readable_text(html: str) -> str:
    if not html:
        return ""
    try:
        from readability import Document
        doc = Document(html)
        soup = BeautifulSoup(doc.summary(), "lxml")
        text = soup.get_text(separator=" ", strip=True)
        text = re.sub(r"\s+", " ", text).strip()
        if len(text) >= 120:
            return text
    except Exception:
        pass

    try:
        soup = BeautifulSoup(html, "lxml")
        for tag in soup(["script", "style", "nav", "footer", "header", "aside", "noscript"]):
            tag.decompose()
        text = soup.get_text(separator=" ", strip=True)
        return re.sub(r"\s+", " ", text).strip()
    except Exception:
        return ""


class ResearchWorker(BaseWorker):
    """
    Deterministic multi-source researcher backed by a local SearXNG instance.
    Skips failing sources, falls back to Playwright for JS-rendered pages,
    cites source URLs in the report, and saves through FileWorker.
    """

    def __init__(
        self,
        event_bus,
        *,
        browser_session: Optional[BrowserSession] = None,
        file_worker=None,
        llm_service=None,
        config: Optional[Dict[str, Any]] = None,
        searxng_url: Optional[str] = None,
        max_sources: Optional[int] = None,
    ):
        super().__init__(event_bus)
        cfg = config if config is not None else load_config()
        r_cfg = cfg.get("research", {})
        self.searxng_url = (searxng_url or r_cfg.get("searxng_url", "http://127.0.0.1:8080")).rstrip("/")
        self.max_sources = int(max_sources if max_sources is not None else r_cfg.get("max_sources", 4))
        self.fetch_timeout = float(r_cfg.get("fetch_timeout_seconds", 15))
        self.browser_session = browser_session
        self.file_worker = file_worker
        self.llm_service = llm_service
        self.bus.subscribe("EXECUTE_STEP", self._on_execute_step)

    async def validate(self, params: Dict[str, Any]) -> bool:
        return bool(str(params.get("topic") or params.get("query") or "").strip())

    def _query_searxng(self, topic: str, max_sources: int) -> List[Dict[str, str]]:
        endpoint = f"{self.searxng_url}/search"
        resp = requests.get(
            endpoint,
            params={"q": topic, "format": "json"},
            timeout=self.fetch_timeout,
            headers={"Accept": "application/json"},
        )
        resp.raise_for_status()
        payload = resp.json()
        raw_results = payload.get("results") or []
        results: List[Dict[str, str]] = []
        seen = set()
        for item in raw_results:
            url = validate_http_url(str(item.get("url", "")))
            if not url or url in seen:
                continue
            seen.add(url)
            results.append(
                {
                    "title": str(item.get("title") or url).strip(),
                    "url": url,
                    "snippet": str(item.get("content") or "").strip(),
                }
            )
            if len(results) >= max_sources:
                break
        return results

    def _fetch_http_source(self, url: str) -> Dict[str, str]:
        resp = requests.get(
            url,
            timeout=self.fetch_timeout,
            headers={"User-Agent": "JarvisLocalAssistant/2.0"},
        )
        resp.raise_for_status()
        html = resp.text
        title = url
        try:
            soup = BeautifulSoup(html, "lxml")
            if soup.title and soup.title.string:
                title = soup.title.string.strip()
        except Exception:
            pass
        text = _extract_readable_text(html)
        return {"url": resp.url or url, "title": title, "text": text}

    async def _fetch_source(
        self,
        candidate: Dict[str, str],
        cancel_token: Optional[CancelToken],
    ) -> Optional[Dict[str, str]]:
        url = candidate["url"]
        loop = asyncio.get_running_loop()
        extracted: Optional[Dict[str, str]] = None

        # 1. Fast HTTP fetch + readability/bs4
        try:
            extracted = await loop.run_in_executor(None, self._fetch_http_source, url)
        except Exception:
            extracted = None

        # 2. Playwright JS fallback if HTTP failed or yielded very little text
        if (not extracted or len(extracted.get("text", "")) < 150) and self.browser_session is not None:
            try:
                js_data = await self.browser_session.fetch_page_text_js(url, cancel_token=cancel_token)
                text = js_data.get("text", "").strip()
                if not text and js_data.get("html"):
                    text = _extract_readable_text(js_data["html"])
                if text:
                    extracted = {
                        "url": js_data.get("url", url),
                        "title": js_data.get("title") or candidate.get("title") or url,
                        "text": text,
                    }
            except Exception:
                pass

        if extracted and extracted.get("text"):
            return {
                "title": extracted.get("title") or candidate.get("title") or url,
                "url": extracted.get("url") or url,
                "content": extracted["text"][:4000],
            }
        return None

    async def execute(
        self,
        params: Dict[str, Any],
        cancel_token: Optional[CancelToken] = None,
    ) -> WorkerResult:
        ct = cancel_token or global_token
        if ct.is_cancelled():
            return WorkerResult(success=False, error="Task cancelled by user.")

        topic = str(params.get("topic") or params.get("query") or "").strip()
        if not topic:
            return WorkerResult(success=False, error="Missing research topic.", recoverable=False)

        max_sources = int(params.get("max_sources") or self.max_sources)
        save_report = bool(params.get("save_report", True))

        await self.bus.emit(self._create_event("TASK_STARTED", payload={"action": f"Researching {topic}."}))

        # 1. Query local SearXNG
        loop = asyncio.get_running_loop()
        try:
            candidates = await loop.run_in_executor(None, self._query_searxng, topic, max_sources)
        except Exception as e:
            return WorkerResult(
                success=False,
                error=f"Local search (SearXNG) is unavailable at {self.searxng_url}: {e}",
                recoverable=True,
            )

        if not candidates:
            return WorkerResult(
                success=False,
                error=f"No search results found for '{topic}' from local SearXNG.",
                recoverable=False,
            )

        # 2. Fetch up to max_sources, skipping failed ones
        sources: List[Dict[str, str]] = []
        failed_urls: List[str] = []
        for candidate in candidates:
            if ct.is_cancelled():
                return WorkerResult(success=False, error="Task cancelled by user.")
            src = await self._fetch_source(candidate, cancel_token=ct)
            if src:
                sources.append(src)
            else:
                failed_urls.append(candidate["url"])

        if not sources:
            return WorkerResult(
                success=False,
                error=f"Failed to extract readable content from all {len(candidates)} source(s).",
                data={"topic": topic, "failed_urls": failed_urls},
                recoverable=True,
            )

        # 3. Summarize via local LLM when available, otherwise compose structured extract
        summary_body = ""
        if self.llm_service is not None:
            source_blob = "\n\n".join(
                f"Source: {s['title']} ({s['url']})\n{s['content'][:1500]}"
                for s in sources
            )
            try:
                summary_body = await self.llm_service.generate(
                    "Summarize the research sources concisely and accurately. Include inline references to the source titles.",
                    f"Topic: {topic}\n\n{source_blob}",
                )
            except Exception:
                summary_body = ""

        if not summary_body or summary_body.startswith("Error:"):
            summary_body = "\n\n".join(
                f"- **{s['title']}**: {s['content'][:400]}"
                for s in sources
            )

        sources_md = "\n".join(f"- [{s['title']}]({s['url']})" for s in sources)
        report = (
            f"# Research Report: {topic}\n\n"
            f"Generated: {datetime.now().isoformat(timespec='seconds')}\n\n"
            f"## Summary\n\n{summary_body}\n\n"
            f"## Sources\n\n{sources_md}\n"
        )

        safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", topic).strip("_").lower()[:40] or "topic"
        filename = params.get("output_path") or f"research_{safe_slug}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"
        saved_path: Optional[str] = None

        if save_report and self.file_worker is not None:
            save_res = await self.file_worker.execute(
                {"action": "write", "path": filename, "content": report, "confirmed": False},
                cancel_token=ct,
            )
            if save_res.success and save_res.data:
                saved_path = save_res.data.get("path")

        return WorkerResult(
            success=True,
            data={
                "topic": topic,
                "summary": summary_body,
                "content": report,
                "sources": [{"title": s["title"], "url": s["url"]} for s in sources],
                "failed_urls": failed_urls,
                "suggested_filename": filename,
                "report_path": saved_path,
            },
        )

    async def _on_execute_step(self, event):
        worker_name = event.payload.get("worker")
        if worker_name != "ResearchWorker":
            return

        params = event.payload.get("params", {})
        if not await self.validate(params):
            await self.bus.emit(
                self._create_event(
                    "STEP_RESULT",
                    payload={
                        "task_id": event.payload["task_id"],
                        "step_id": event.payload["step_id"],
                        "success": False,
                        "error": "Missing research topic.",
                        "recoverable": False,
                    },
                    priority=100,
                    correlation_id=event.correlation_id,
                )
            )
            return

        result = await self.execute(params)
        await self.bus.emit(
            self._create_event(
                "STEP_RESULT",
                payload={
                    "task_id": event.payload["task_id"],
                    "step_id": event.payload["step_id"],
                    "success": result.success,
                    "data": result.data,
                    "error": result.error,
                    "recoverable": result.recoverable,
                },
                priority=80,
                correlation_id=event.correlation_id,
            )
        )
