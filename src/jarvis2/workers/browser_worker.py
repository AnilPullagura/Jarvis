"""Deterministic BrowserWorker backed by persistent Playwright BrowserSession."""

from __future__ import annotations

import asyncio
import urllib.parse
from typing import Any, Dict, Optional

from jarvis2.core.cancel_token import CancelToken, token as global_token
from jarvis2.workers.base_worker import BaseWorker, WorkerResult
from jarvis2.workers.browser_session import BrowserSession, validate_http_url
from jarvis2.workers.github_ops import GitHubOperations


class BrowserWorker(BaseWorker):
    """
    Controls a real persistent Chromium window through Playwright, plus
    GitHub repository navigation and confirmed PR preparation/creation.
    """

    def __init__(
        self,
        event_bus,
        session: Optional[BrowserSession] = None,
        github_ops: Optional[GitHubOperations] = None,
    ):
        super().__init__(event_bus)
        self.session = session if session is not None else BrowserSession()
        self.github = github_ops if github_ops is not None else GitHubOperations()
        self.bus.subscribe("EXECUTE_STEP", self._on_execute_step)

    async def validate(self, params: Dict[str, Any]) -> bool:
        action = str(params.get("action", "open")).lower()
        if action in ("open", "navigate", "browser_navigate"):
            return validate_http_url(str(params.get("url", ""))) is not None
        if action in ("snapshot", "browser_snapshot", "back", "browser_back", "screenshot", "browser_screenshot"):
            return True
        if action in ("click", "browser_click"):
            return bool(params.get("ref") and params.get("snapshot_id"))
        if action in ("fill", "browser_fill"):
            return bool(params.get("ref") and params.get("snapshot_id") and "text" in params)
        if action in ("select", "browser_select"):
            return bool(params.get("ref") and params.get("snapshot_id") and "value" in params)
        if action in ("press", "browser_press"):
            return bool(params.get("key"))
        if action in ("scroll", "browser_scroll"):
            return True
        if action in ("tabs", "browser_tabs"):
            return params.get("tabs_action") or params.get("subaction") in ("list", "switch", "close", "new") or action == "browser_tabs"
        if action in ("read_text", "browser_read_text", "scrape"):
            return True
        if action == "search":
            return bool(params.get("query"))
        if action in ("github_open_repo", "github_open_commits"):
            return bool(params.get("repo") or params.get("url"))
        if action == "github_read_file":
            return bool(params.get("path") and (params.get("repo") or params.get("url")))
        if action in ("github_prepare_pr", "github_create_pr"):
            return bool(params.get("title"))
        return False

    async def execute(
        self,
        params: Dict[str, Any],
        cancel_token: Optional[CancelToken] = None,
    ) -> WorkerResult:
        ct = cancel_token or global_token
        if ct.is_cancelled():
            return WorkerResult(success=False, error="Task cancelled by user.")

        action = str(params.get("action", "open")).lower()
        try:
            if action in ("open", "navigate", "browser_navigate"):
                url = str(params.get("url", ""))
                data = await self.session.navigate(url, cancel_token=ct)
                return WorkerResult(success=True, data=data)

            if action == "search":
                query = str(params.get("query", ""))
                search_url = f"https://www.google.com/search?q={urllib.parse.quote(query)}"
                data = await self.session.navigate(search_url, cancel_token=ct)
                data["query"] = query
                return WorkerResult(success=True, data=data)

            if action in ("snapshot", "browser_snapshot"):
                data = await self.session.snapshot(cancel_token=ct)
                return WorkerResult(success=True, data=data)

            if action in ("click", "browser_click"):
                data = await self.session.click(
                    str(params["ref"]),
                    str(params["snapshot_id"]),
                    cancel_token=ct,
                )
                return WorkerResult(success=True, data=data)

            if action in ("fill", "browser_fill"):
                data = await self.session.fill(
                    str(params["ref"]),
                    str(params["snapshot_id"]),
                    str(params["text"]),
                    cancel_token=ct,
                )
                return WorkerResult(success=True, data=data)

            if action in ("select", "browser_select"):
                data = await self.session.select(
                    str(params["ref"]),
                    str(params["snapshot_id"]),
                    str(params["value"]),
                    cancel_token=ct,
                )
                return WorkerResult(success=True, data=data)

            if action in ("press", "browser_press"):
                data = await self.session.press(str(params["key"]), cancel_token=ct)
                return WorkerResult(success=True, data=data)

            if action in ("scroll", "browser_scroll"):
                data = await self.session.scroll(
                    str(params.get("direction", "down")),
                    int(params.get("amount", 600)),
                    cancel_token=ct,
                )
                return WorkerResult(success=True, data=data)

            if action in ("back", "browser_back"):
                data = await self.session.back(cancel_token=ct)
                return WorkerResult(success=True, data=data)

            if action in ("tabs", "browser_tabs"):
                sub = str(params.get("tabs_action") or params.get("subaction") or "list")
                data = await self.session.tabs(
                    sub,
                    index=params.get("index"),
                    url=params.get("url"),
                    cancel_token=ct,
                )
                return WorkerResult(success=True, data=data)

            if action in ("screenshot", "browser_screenshot"):
                data = await self.session.screenshot(cancel_token=ct)
                return WorkerResult(success=True, data=data)

            if action in ("read_text", "browser_read_text"):
                data = await self.session.read_text(
                    ref=params.get("ref"),
                    snapshot_id=params.get("snapshot_id"),
                    cancel_token=ct,
                )
                return WorkerResult(success=True, data=data)

            if action == "scrape":
                url = params.get("url")
                if url:
                    data = await self.session.fetch_page_text_js(str(url), cancel_token=ct)
                    return WorkerResult(
                        success=bool(data.get("text")),
                        data={"url": data["url"], "title": data["title"], "content": data["text"]},
                        error=None if data.get("text") else "Page contained no readable text.",
                    )
                data = await self.session.read_text(cancel_token=ct)
                return WorkerResult(success=bool(data.get("content")), data=data)

            if action == "github_open_repo":
                target_url = self._build_github_repo_url(params.get("repo"), params.get("url"))
                data = await self.session.navigate(target_url, cancel_token=ct)
                return WorkerResult(success=True, data=data)

            if action == "github_open_commits":
                repo_url = self._build_github_repo_url(params.get("repo"), params.get("url"))
                commits_url = repo_url.rstrip("/")
                if "/commits" not in commits_url:
                    commits_url = f"{commits_url}/commits"
                data = await self.session.navigate(commits_url, cancel_token=ct)
                return WorkerResult(success=True, data=data)

            if action == "github_read_file":
                repo_url = self._build_github_repo_url(params.get("repo"), params.get("url")).rstrip("/")
                ref = params.get("ref") or "HEAD"
                file_path = str(params["path"]).lstrip("/")
                file_url = f"{repo_url}/blob/{ref}/{file_path}"
                await self.session.navigate(file_url, cancel_token=ct)
                data = await self.session.read_text(cancel_token=ct)
                return WorkerResult(success=True, data=data)

            if action == "github_prepare_pr":
                proposal = self.github.prepare_pr(
                    title=str(params["title"]),
                    body=str(params.get("body", "")),
                    base=str(params.get("base", "main")),
                    repo_path=params.get("repo_path"),
                )
                return WorkerResult(success=False, data=proposal, error="Awaiting confirmation before pushing or creating PR.")

            if action == "github_create_pr":
                confirmed = bool(params.get("confirmed", False))
                result = self.github.create_pr(
                    title=str(params["title"]),
                    body=str(params.get("body", "")),
                    base=str(params.get("base", "main")),
                    repo_path=params.get("repo_path"),
                    confirmed=confirmed,
                )
                if not confirmed:
                    return WorkerResult(
                        success=False,
                        data=result,
                        error="Pull request creation requires explicit user confirmation before pushing.",
                    )
                return WorkerResult(success=True, data=result)

            return WorkerResult(success=False, error=f"Unsupported browser action: {action}", recoverable=False)
        except asyncio.CancelledError:
            return WorkerResult(success=False, error="Browser action cancelled by user.")
        except ValueError as e:
            return WorkerResult(success=False, error=str(e), recoverable=False)
        except Exception as e:
            return WorkerResult(success=False, error=str(e), recoverable=True)

    def _build_github_repo_url(self, repo: Optional[str], url: Optional[str]) -> str:
        if url:
            validated = validate_http_url(str(url))
            if not validated:
                raise ValueError(f"Invalid GitHub URL: {url}")
            return validated
        if not repo:
            raise ValueError("Missing GitHub repository name or URL.")
        repo_str = str(repo).strip()
        if "/" in repo_str and " " not in repo_str:
            return f"https://github.com/{repo_str.strip('/')}"
        return f"https://github.com/search?q={urllib.parse.quote(repo_str)}&type=repositories"

    async def close(self) -> None:
        await self.session.close()

    async def _on_execute_step(self, event):
        worker_name = event.payload.get("worker")
        if worker_name != "BrowserWorker":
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
                        "error": "Validation failed for browser params.",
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
