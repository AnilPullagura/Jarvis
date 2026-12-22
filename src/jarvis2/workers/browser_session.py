"""Persistent Playwright Chromium session manager with snapshot/ref validation."""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from jarvis2.config import load_config, resolve_path
from jarvis2.core.cancel_token import CancelToken, token as global_token
from jarvis2.core.diagnostics import log_diagnostic

_SNAPSHOT_JS = """
(maxElements) => {
  const INTERACTIVE_SELECTOR = [
    'a[href]',
    'button',
    'input:not([type="hidden"])',
    'textarea',
    'select',
    '[role="button"]',
    '[role="link"]',
    '[role="searchbox"]',
    '[role="textbox"]',
    '[role="checkbox"]',
    '[role="radio"]',
    '[role="tab"]',
    '[role="menuitem"]',
    '[role="combobox"]',
    '[role="slider"]',
    'video',
    'audio'
  ].join(',');

  // Clear stale refs
  document.querySelectorAll('[data-jarvis-ref]').forEach(el => el.removeAttribute('data-jarvis-ref'));

  const isVisible = (el) => {
    const style = window.getComputedStyle(el);
    if (!style || style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') === 0) {
      return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };

  const getRole = (el) => {
    const explicit = el.getAttribute('role');
    if (explicit) return explicit;
    const tag = el.tagName.toLowerCase();
    if (tag === 'a') return 'link';
    if (tag === 'button') return 'button';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'select') return 'combobox';
    if (tag === 'video') return 'video';
    if (tag === 'audio') return 'audio';
    if (tag === 'input') {
      const t = (el.getAttribute('type') || 'text').toLowerCase();
      if (t === 'search') return 'searchbox';
      if (t === 'checkbox') return 'checkbox';
      if (t === 'radio') return 'radio';
      if (t === 'submit' || t === 'button') return 'button';
      return 'textbox';
    }
    return tag;
  };

  const getAccessibleName = (el) => {
    const ariaLabel = el.getAttribute('aria-label');
    if (ariaLabel && ariaLabel.trim()) return ariaLabel.trim();
    const labelledBy = el.getAttribute('aria-labelledby');
    if (labelledBy) {
      const refEl = document.getElementById(labelledBy);
      if (refEl && refEl.innerText.trim()) return refEl.innerText.trim();
    }
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl && lbl.innerText.trim()) return lbl.innerText.trim();
    }
    const placeholder = el.getAttribute('placeholder');
    if (placeholder && placeholder.trim()) return placeholder.trim();
    const title = el.getAttribute('title');
    if (title && title.trim()) return title.trim();
    const alt = el.getAttribute('alt');
    if (alt && alt.trim()) return alt.trim();
    const text = (el.innerText || el.value || '').trim().replace(/\\s+/g, ' ');
    return text.slice(0, 120);
  };

  const nodes = Array.from(document.querySelectorAll(INTERACTIVE_SELECTOR));
  const elements = [];
  let truncated = false;
  let counter = 1;

  for (const el of nodes) {
    if (!isVisible(el)) continue;
    if (elements.length >= maxElements) {
      truncated = true;
      break;
    }
    const ref = `e${counter++}`;
    el.setAttribute('data-jarvis-ref', ref);
    const info = {
      ref,
      role: getRole(el),
      name: getAccessibleName(el),
    };
    const tag = el.tagName.toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select') {
      const t = (el.getAttribute('type') || '').toLowerCase();
      if (t !== 'password') {
        if (el.value !== undefined && String(el.value).length > 0) {
          info.value = String(el.value).slice(0, 120);
        }
      }
      if (t === 'checkbox' || t === 'radio') {
        info.checked = Boolean(el.checked);
      }
    }
    if (el.getAttribute('aria-expanded') !== null) {
      info.expanded = el.getAttribute('aria-expanded') === 'true';
    }
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') {
      info.disabled = true;
    }
    if (tag === 'a' && el.getAttribute('href')) {
      info.href = el.getAttribute('href').slice(0, 200);
    }
    if (tag === 'video') {
      info.paused = Boolean(el.paused);
      info.muted = Boolean(el.muted);
    }
    elements.push(info);
  }

  return {
    url: window.location.href,
    title: document.title || '',
    elements,
    truncated,
  };
}
"""


def validate_http_url(url: str) -> Optional[str]:
    """Validate and normalize URLs, allowing strictly http and https schemes."""
    if not url or not isinstance(url, str):
        return None
    raw = url.strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    if not parsed.scheme:
        # Only prepend https:// if it looks like a hostname without another scheme
        if "://" in raw:
            return None
        raw = f"https://{raw}"
        parsed = urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https"):
        return None
    if not parsed.netloc:
        return None
    return raw


@dataclass
class SnapshotState:
    snapshot_id: str
    url: str
    title: str
    elements: List[Dict[str, Any]] = field(default_factory=list)
    truncated: bool = False
    ref_map: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "snapshot_id": self.snapshot_id,
            "url": self.url,
            "title": self.title,
            "elements": self.elements,
        }
        if self.truncated:
            data["truncated"] = True
        return data


class BrowserSession:
    """
    Persistent Playwright Chromium session shared by BrowserWorker, MediaWorker,
    and ResearchWorker. Serializes all actions on the active page with an asyncio.Lock.
    """

    def __init__(
        self,
        config: Optional[Dict[str, Any]] = None,
        *,
        profile_dir: Optional[str | Path] = None,
        headless: Optional[bool] = None,
        action_timeout_ms: Optional[int] = None,
        max_snapshot_elements: Optional[int] = None,
    ):
        cfg = config if config is not None else load_config()
        b_cfg = cfg.get("browser", {})
        self.profile_dir = (
            Path(profile_dir).expanduser().resolve()
            if profile_dir is not None
            else resolve_path(b_cfg.get("profile_dir", "data/browser-profile"))
        )
        self.headless = bool(b_cfg.get("headless", False)) if headless is None else bool(headless)
        self.action_timeout_ms = (
            int(b_cfg.get("action_timeout_ms", 15000))
            if action_timeout_ms is None
            else int(action_timeout_ms)
        )
        self.max_snapshot_elements = (
            int(b_cfg.get("max_snapshot_elements", 120))
            if max_snapshot_elements is None
            else int(max_snapshot_elements)
        )
        self.screenshot_dir = resolve_path("logs/screenshots")

        self._lock = asyncio.Lock()
        self._playwright = None
        self._context = None
        self._page = None
        self._snapshot_counter = 0
        self._latest_snapshot: Optional[SnapshotState] = None

    @property
    def latest_snapshot(self) -> Optional[SnapshotState]:
        return self._latest_snapshot

    @property
    def is_started(self) -> bool:
        return self._context is not None and self._page is not None and not self._page.is_closed()

    def _check_cancelled(self, cancel_token: Optional[CancelToken]) -> None:
        ct = cancel_token or global_token
        if ct.is_cancelled():
            raise asyncio.CancelledError(ct.reason or "Browser action cancelled.")

    async def ensure_started(self) -> Any:
        if self.is_started:
            return self._page

        from playwright.async_api import async_playwright

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        if self._playwright is None:
            self._playwright = await async_playwright().start()

        if self._context is None:
            self._context = await self._playwright.chromium.launch_persistent_context(
                user_data_dir=str(self.profile_dir),
                headless=self.headless,
                args=["--disable-blink-features=AutomationControlled"],
            )
            self._context.set_default_timeout(self.action_timeout_ms)

        pages = [p for p in self._context.pages if not p.is_closed()]
        if pages:
            self._page = pages[-1]
        else:
            self._page = await self._context.new_page()
        return self._page

    async def _capture_snapshot_unlocked(self, page: Any) -> SnapshotState:
        raw = await page.evaluate(_SNAPSHOT_JS, self.max_snapshot_elements)
        self._snapshot_counter += 1
        snap_id = f"snap-{self._snapshot_counter}"
        elements = raw.get("elements", [])
        ref_map = {el["ref"]: el for el in elements if "ref" in el}
        snap = SnapshotState(
            snapshot_id=snap_id,
            url=raw.get("url", page.url),
            title=raw.get("title", ""),
            elements=elements,
            truncated=bool(raw.get("truncated", False)),
            ref_map=ref_map,
        )
        self._latest_snapshot = snap
        return snap

    def _validate_ref_unlocked(self, ref: str, snapshot_id: str) -> Dict[str, Any]:
        if self._latest_snapshot is None:
            raise ValueError("No browser snapshot exists yet. Capture a snapshot first.")
        if snapshot_id != self._latest_snapshot.snapshot_id:
            raise ValueError(
                f"Stale snapshot_id '{snapshot_id}'. Latest snapshot is '{self._latest_snapshot.snapshot_id}'."
            )
        el = self._latest_snapshot.ref_map.get(ref)
        if el is None:
            raise ValueError(
                f"Unknown element ref '{ref}' in snapshot '{snapshot_id}'."
            )
        return el

    async def _wait_for_settle(self, page: Any) -> None:
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=min(self.action_timeout_ms, 8000))
        except Exception:
            pass

    async def _locate_ref_unlocked(self, page: Any, ref: str, el_info: Dict[str, Any]):
        loc = page.locator(f'[data-jarvis-ref="{ref}"]')
        if await loc.count() > 0:
            return loc.first
        # Fallback to accessible role + name
        role = el_info.get("role")
        name = el_info.get("name")
        if role and name:
            role_loc = page.get_by_role(role, name=name)
            if await role_loc.count() > 0:
                return role_loc.first
        raise ValueError(f"Element ref '{ref}' is no longer attached to the page.")

    async def navigate(self, url: str, cancel_token: Optional[CancelToken] = None) -> Dict[str, Any]:
        safe_url = validate_http_url(url)
        if not safe_url:
            raise ValueError(f"Only http and https URLs are allowed (got: {url!r}).")

        t0 = time.perf_counter()
        async with self._lock:
            self._check_cancelled(cancel_token)
            page = await self.ensure_started()
            await page.goto(safe_url, wait_until="domcontentloaded", timeout=self.action_timeout_ms)
            self._check_cancelled(cancel_token)
            snap = await self._capture_snapshot_unlocked(page)
            log_diagnostic(
                "browser_action",
                action="navigate",
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                outcome="ok",
                payload={"url": snap.url, "snapshot_id": snap.snapshot_id},
            )
            return snap.to_dict()

    async def snapshot(self, cancel_token: Optional[CancelToken] = None) -> Dict[str, Any]:
        async with self._lock:
            self._check_cancelled(cancel_token)
            page = await self.ensure_started()
            snap = await self._capture_snapshot_unlocked(page)
            return snap.to_dict()

    async def click(
        self,
        ref: str,
        snapshot_id: str,
        cancel_token: Optional[CancelToken] = None,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        async with self._lock:
            self._check_cancelled(cancel_token)
            page = await self.ensure_started()
            el_info = self._validate_ref_unlocked(ref, snapshot_id)
            loc = await self._locate_ref_unlocked(page, ref, el_info)
            await loc.click(timeout=self.action_timeout_ms)
            await self._wait_for_settle(page)
            self._check_cancelled(cancel_token)
            snap = await self._capture_snapshot_unlocked(page)
            log_diagnostic(
                "browser_action",
                action="click",
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                outcome="ok",
                payload={"ref": ref, "url": snap.url, "snapshot_id": snap.snapshot_id},
            )
            return snap.to_dict()

    async def fill(
        self,
        ref: str,
        snapshot_id: str,
        text: str,
        cancel_token: Optional[CancelToken] = None,
    ) -> Dict[str, Any]:
        async with self._lock:
            self._check_cancelled(cancel_token)
            page = await self.ensure_started()
            el_info = self._validate_ref_unlocked(ref, snapshot_id)
            loc = await self._locate_ref_unlocked(page, ref, el_info)
            await loc.fill(text, timeout=self.action_timeout_ms)
            self._check_cancelled(cancel_token)
            snap = await self._capture_snapshot_unlocked(page)
            return snap.to_dict()

    async def select(
        self,
        ref: str,
        snapshot_id: str,
        value: str,
        cancel_token: Optional[CancelToken] = None,
    ) -> Dict[str, Any]:
        async with self._lock:
            self._check_cancelled(cancel_token)
            page = await self.ensure_started()
            el_info = self._validate_ref_unlocked(ref, snapshot_id)
            loc = await self._locate_ref_unlocked(page, ref, el_info)
            await loc.select_option(value, timeout=self.action_timeout_ms)
            self._check_cancelled(cancel_token)
            snap = await self._capture_snapshot_unlocked(page)
            return snap.to_dict()

    async def press(self, key: str, cancel_token: Optional[CancelToken] = None) -> Dict[str, Any]:
        async with self._lock:
            self._check_cancelled(cancel_token)
            page = await self.ensure_started()
            await page.keyboard.press(key)
            await self._wait_for_settle(page)
            self._check_cancelled(cancel_token)
            snap = await self._capture_snapshot_unlocked(page)
            return snap.to_dict()

    async def scroll(
        self,
        direction: str = "down",
        amount: int = 600,
        cancel_token: Optional[CancelToken] = None,
    ) -> Dict[str, Any]:
        async with self._lock:
            self._check_cancelled(cancel_token)
            page = await self.ensure_started()
            d = direction.lower()
            if d == "down":
                await page.evaluate(f"window.scrollBy(0, {int(amount)})")
            elif d == "up":
                await page.evaluate(f"window.scrollBy(0, {-int(amount)})")
            elif d == "top":
                await page.evaluate("window.scrollTo(0, 0)")
            elif d == "bottom":
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            else:
                raise ValueError(f"Unsupported scroll direction: {direction}")
            self._check_cancelled(cancel_token)
            snap = await self._capture_snapshot_unlocked(page)
            return snap.to_dict()

    async def back(self, cancel_token: Optional[CancelToken] = None) -> Dict[str, Any]:
        async with self._lock:
            self._check_cancelled(cancel_token)
            page = await self.ensure_started()
            await page.go_back(wait_until="domcontentloaded", timeout=self.action_timeout_ms)
            self._check_cancelled(cancel_token)
            snap = await self._capture_snapshot_unlocked(page)
            return snap.to_dict()

    async def tabs(
        self,
        action: str,
        index: Optional[int] = None,
        url: Optional[str] = None,
        cancel_token: Optional[CancelToken] = None,
    ) -> Dict[str, Any]:
        async with self._lock:
            self._check_cancelled(cancel_token)
            await self.ensure_started()
            pages = [p for p in self._context.pages if not p.is_closed()]
            act = action.lower()

            if act == "new":
                new_page = await self._context.new_page()
                if url:
                    safe_url = validate_http_url(url)
                    if not safe_url:
                        await new_page.close()
                        raise ValueError(f"Only http and https URLs are allowed (got: {url!r}).")
                    await new_page.goto(safe_url, wait_until="domcontentloaded", timeout=self.action_timeout_ms)
                self._page = new_page
                pages = [p for p in self._context.pages if not p.is_closed()]
                self._latest_snapshot = None
            elif act == "switch":
                if index is None or index < 0 or index >= len(pages):
                    raise ValueError(f"Invalid tab index {index}. Open tabs: {len(pages)}.")
                self._page = pages[index]
                await self._page.bring_to_front()
                self._latest_snapshot = None
            elif act == "close":
                target_idx = index if index is not None else (pages.index(self._page) if self._page in pages else -1)
                if target_idx < 0 or target_idx >= len(pages):
                    raise ValueError(f"Invalid tab index {target_idx}.")
                await pages[target_idx].close()
                pages = [p for p in self._context.pages if not p.is_closed()]
                if pages:
                    self._page = pages[-1]
                else:
                    self._page = await self._context.new_page()
                    pages = [self._page]
                self._latest_snapshot = None
            elif act != "list":
                raise ValueError(f"Unsupported tabs action: {action}")

            tab_list = []
            for i, p in enumerate(pages):
                try:
                    title = await p.title()
                except Exception:
                    title = ""
                tab_list.append(
                    {
                        "index": i,
                        "url": p.url,
                        "title": title,
                        "active": p == self._page,
                    }
                )
            return {"tabs": tab_list, "count": len(tab_list)}

    async def screenshot(self, cancel_token: Optional[CancelToken] = None) -> Dict[str, Any]:
        async with self._lock:
            self._check_cancelled(cancel_token)
            page = await self.ensure_started()
            self.screenshot_dir.mkdir(parents=True, exist_ok=True)
            out_path = self.screenshot_dir / f"browser_{int(time.time() * 1000)}.png"
            await page.screenshot(path=str(out_path), full_page=False)
            return {"path": str(out_path), "url": page.url}

    async def read_text(
        self,
        ref: Optional[str] = None,
        snapshot_id: Optional[str] = None,
        cancel_token: Optional[CancelToken] = None,
    ) -> Dict[str, Any]:
        async with self._lock:
            self._check_cancelled(cancel_token)
            page = await self.ensure_started()
            if ref is not None:
                snap_id = snapshot_id or (self._latest_snapshot.snapshot_id if self._latest_snapshot else "")
                el_info = self._validate_ref_unlocked(ref, snap_id)
                loc = await self._locate_ref_unlocked(page, ref, el_info)
                text = (await loc.inner_text(timeout=self.action_timeout_ms)).strip()
            else:
                text = (await page.inner_text("body", timeout=self.action_timeout_ms)).strip()
            return {"url": page.url, "title": await page.title(), "content": text}

    async def evaluate(self, script: str, arg: Any = None, cancel_token: Optional[CancelToken] = None) -> Any:
        async with self._lock:
            self._check_cancelled(cancel_token)
            page = await self.ensure_started()
            if arg is None:
                return await page.evaluate(script)
            return await page.evaluate(script, arg)

    async def fetch_page_text_js(
        self,
        url: str,
        cancel_token: Optional[CancelToken] = None,
    ) -> Dict[str, str]:
        """Open a URL in a temporary tab, extract rendered text/title, then close the tab."""
        safe_url = validate_http_url(url)
        if not safe_url:
            raise ValueError(f"Only http and https URLs are allowed (got: {url!r}).")

        async with self._lock:
            self._check_cancelled(cancel_token)
            await self.ensure_started()
            temp_page = await self._context.new_page()
            try:
                await temp_page.goto(safe_url, wait_until="domcontentloaded", timeout=self.action_timeout_ms)
                self._check_cancelled(cancel_token)
                title = await temp_page.title()
                html = await temp_page.content()
                text = (await temp_page.inner_text("body")).strip()
                return {"url": temp_page.url, "title": title, "html": html, "text": text}
            finally:
                try:
                    await temp_page.close()
                except Exception:
                    pass

    async def close(self) -> None:
        async with self._lock:
            if self._context is not None:
                try:
                    await self._context.close()
                except Exception:
                    pass
                self._context = None
                self._page = None
            if self._playwright is not None:
                try:
                    await self._playwright.stop()
                except Exception:
                    pass
                self._playwright = None
            self._latest_snapshot = None
