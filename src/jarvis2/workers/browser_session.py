"""Persistent Playwright Chromium session manager: CDP attach, frames/shadow DOM, state_hash, tools."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from jarvis2.config import get_default_output_dir, load_config, resolve_path
from jarvis2.core.cancel_token import CancelToken, token as global_token
from jarvis2.core.diagnostics import log_diagnostic
from jarvis2.workers.browser_guards import (
    PopupWatcher,
    is_sensitive_element,
    is_sensitive_page,
    validate_css_selector,
)

# Walks open shadow roots recursively and tags elements with data-jarvis-ref
_FRAME_SNAPSHOT_JS = """
({frameId, maxElements}) => {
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

  const clearRefs = (root) => {
    try {
      root.querySelectorAll('[data-jarvis-ref]').forEach(el => el.removeAttribute('data-jarvis-ref'));
      root.querySelectorAll('*').forEach(el => {
        if (el.shadowRoot) clearRefs(el.shadowRoot);
      });
    } catch (e) {}
  };
  clearRefs(document);

  const isVisible = (el) => {
    try {
      const style = window.getComputedStyle(el);
      if (!style || style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') === 0) {
        return false;
      }
      const rect = el.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0;
    } catch (e) {
      return false;
    }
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

  const collected = [];
  const walk = (root, inShadow) => {
    let nodes = [];
    try { nodes = Array.from(root.querySelectorAll(INTERACTIVE_SELECTOR)); } catch (e) {}
    for (const el of nodes) {
      if (isVisible(el)) {
        const rect = el.getBoundingClientRect();
        const inViewport = rect.bottom >= 0 && rect.top <= (window.innerHeight || 1080);
        collected.push({ el, inShadow, inViewport });
      }
    }
    let all = [];
    try { all = Array.from(root.querySelectorAll('*')); } catch (e) {}
    for (const el of all) {
      if (el.shadowRoot) walk(el.shadowRoot, true);
    }
  };
  walk(document, false);

  // Viewport-first ordering (adaptive cap)
  collected.sort((a, b) => (a.inViewport === b.inViewport ? 0 : (a.inViewport ? -1 : 1)));

  const elements = [];
  let truncated = false;
  let counter = 1;
  let mediaState = null;

  for (const item of collected) {
    if (elements.length >= maxElements) {
      truncated = true;
      break;
    }
    const el = item.el;
    const localRef = `e${counter++}`;
    const fullRef = frameId === 'f0' ? localRef : `${frameId}:${localRef}`;
    el.setAttribute('data-jarvis-ref', localRef);
    const tag = el.tagName.toLowerCase();
    const info = {
      ref: fullRef,
      frame_id: frameId,
      role: getRole(el),
      name: getAccessibleName(el),
    };
    if (item.inShadow) info.shadow = true;
    if (tag === 'input' || tag === 'textarea' || tag === 'select') {
      const t = (el.getAttribute('type') || 'text').toLowerCase();
      info.input_type = t;
      if (t !== 'password' && el.value !== undefined && String(el.value).length > 0) {
        info.value = String(el.value).slice(0, 120);
      }
      if (t === 'checkbox' || t === 'radio') info.checked = Boolean(el.checked);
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
      mediaState = {
        paused: Boolean(el.paused),
        muted: Boolean(el.muted),
        ended: Boolean(el.ended),
        current_time: Number((el.currentTime || 0).toFixed(2)),
        duration: Number.isFinite(el.duration) ? Number(el.duration.toFixed(2)) : 0,
      };
      info.paused = mediaState.paused;
      info.muted = mediaState.muted;
    }
    elements.push(info);
  }

  return { elements, truncated, media_state: mediaState };
}
"""

_DEEP_FIND_REF_JS = """
(localRef) => {
  const search = (root) => {
    try {
      const hit = root.querySelector(`[data-jarvis-ref="${localRef}"]`);
      if (hit) return hit;
      const all = root.querySelectorAll('*');
      for (const el of all) {
        if (el.shadowRoot) {
          const inner = search(el.shadowRoot);
          if (inner) return inner;
        }
      }
    } catch (e) {}
    return null;
  };
  return search(document);
}
"""


def validate_http_url(url: str) -> Optional[str]:
    if not url or not isinstance(url, str):
        return None
    raw = url.strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    if not parsed.scheme:
        if "://" in raw:
            return None
        raw = f"https://{raw}"
        parsed = urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https"):
        return None
    if not parsed.netloc:
        return None
    return raw


def compute_state_hash(url: str, elements: List[Dict[str, Any]], media_state: Optional[Dict[str, Any]] = None) -> str:
    norm_els = [
        (e.get("role", ""), e.get("name", ""), e.get("value", ""), bool(e.get("disabled", False)))
        for e in elements
    ]
    blob = json.dumps({"url": url, "els": norm_els, "media": media_state}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def compute_snapshot_diff(prev: Optional["SnapshotState"], curr: "SnapshotState") -> Dict[str, Any]:
    if prev is None:
        return {"changed": True, "needs_full_snapshot": True}
    changed = prev.state_hash != curr.state_hash
    prev_keys = {(e.get("role"), e.get("name")) for e in prev.elements}
    curr_keys = {(e.get("role"), e.get("name")) for e in curr.elements}
    appeared = [f"{r}:{n}" for (r, n) in sorted(curr_keys - prev_keys)][:15]
    disappeared = [f"{r}:{n}" for (r, n) in sorted(prev_keys - curr_keys)][:15]
    return {
        "changed": changed,
        "url_changed": prev.url != curr.url,
        "appeared": appeared,
        "disappeared": disappeared,
        "needs_full_snapshot": prev.url != curr.url,
    }


@dataclass
class SnapshotState:
    snapshot_id: str
    url: str
    title: str
    state_hash: str
    elements: List[Dict[str, Any]] = field(default_factory=list)
    truncated: bool = False
    media_state: Optional[Dict[str, Any]] = None
    ref_map: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    frame_map: Dict[str, Any] = field(default_factory=dict)
    diff: Optional[Dict[str, Any]] = None
    dialogs: List[Dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "snapshot_id": self.snapshot_id,
            "state_hash": self.state_hash,
            "url": self.url,
            "title": self.title,
            "elements": self.elements,
        }
        if self.truncated:
            data["truncated"] = True
        if self.media_state is not None:
            data["media_state"] = self.media_state
        if self.diff is not None:
            data["diff"] = self.diff
        if self.dialogs:
            data["dialogs"] = self.dialogs
        return data


class BrowserSession:
    """
    Persistent Playwright Chromium session supporting:
    - mode="launch" (default persistent profile) or mode="cdp" (attach to debug Chromium)
    - iframes (f1:e2) and open shadow DOM piercing
    - state_hash + post-action diffs
    - wait_for, dom_query, allow-listed dom_patch, restricted eval, download_wait
    - auto dialog handling, crash detection/recovery, popup watcher
    """

    def __init__(
        self,
        config: Optional[Dict[str, Any]] = None,
        *,
        profile_dir: Optional[str | Path] = None,
        headless: Optional[bool] = None,
        action_timeout_ms: Optional[int] = None,
        max_snapshot_elements: Optional[int] = None,
        mode: Optional[str] = None,
        cdp_url: Optional[str] = None,
        allow_eval: Optional[bool] = None,
    ):
        cfg = config if config is not None else load_config()
        b_cfg = cfg.get("browser", {})
        self.mode = str(mode or b_cfg.get("mode", "launch")).lower()
        self.cdp_url = str(cdp_url or b_cfg.get("cdp_url", "http://127.0.0.1:9222")).rstrip("/")
        self.allow_eval = bool(b_cfg.get("allow_eval", False)) if allow_eval is None else bool(allow_eval)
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
        self.downloads_dir = get_default_output_dir(cfg) / "downloads"
        self.popup_watcher = PopupWatcher(b_cfg.get("popup_rules"))

        self._lock = asyncio.Lock()
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None
        self._snapshot_counter = 0
        self._latest_snapshot: Optional[SnapshotState] = None
        self._degraded = False
        self._last_activity = 0.0
        self._last_tab_urls: List[str] = []
        self._dialog_log: Deque[Dict[str, str]] = deque(maxlen=20)
        self._screenshot_ring: Deque[bytes] = deque(maxlen=10)
        self._attached_via_cdp = False

    @property
    def latest_snapshot(self) -> Optional[SnapshotState]:
        return self._latest_snapshot

    @property
    def is_started(self) -> bool:
        return (
            not self._degraded
            and self._context is not None
            and self._page is not None
            and not self._page.is_closed()
        )

    @property
    def screenshot_ring(self) -> List[bytes]:
        return list(self._screenshot_ring)

    def health(self) -> Dict[str, Any]:
        tabs = 0
        url = ""
        try:
            if self._context is not None:
                tabs = len([p for p in self._context.pages if not p.is_closed()])
            if self._page is not None and not self._page.is_closed():
                url = self._page.url
        except Exception:
            pass
        return {
            "alive": self.is_started,
            "mode": self.mode,
            "degraded": self._degraded,
            "url": url,
            "tabs": tabs,
            "last_activity": self._last_activity,
        }

    def _check_cancelled(self, cancel_token: Optional[CancelToken]) -> None:
        ct = cancel_token or global_token
        if ct.is_cancelled():
            raise asyncio.CancelledError(ct.reason or "Browser action cancelled.")

    def _attach_page_listeners(self, page: Any) -> None:
        def _on_dialog(dialog):
            dtype = getattr(dialog, "type", "alert")
            msg = getattr(dialog, "message", "")[:200]
            self._dialog_log.append({"type": dtype, "message": msg})
            if dtype == "beforeunload":
                asyncio.create_task(dialog.accept())
            else:
                asyncio.create_task(dialog.dismiss())

        def _on_crash(*_args):
            self._degraded = True
            log_diagnostic("browser_crash", outcome="degraded", payload={"url": getattr(page, "url", "")})

        try:
            page.on("dialog", _on_dialog)
            page.on("crash", _on_crash)
        except Exception:
            pass

    async def ensure_started(self) -> Any:
        if self.is_started:
            return self._page

        from playwright.async_api import async_playwright

        self._degraded = False
        if self._playwright is None:
            self._playwright = await async_playwright().start()

        if self.mode == "cdp":
            self._browser = await self._playwright.chromium.connect_over_cdp(self.cdp_url)
            self._attached_via_cdp = True
            self._browser.on("disconnected", lambda *_: setattr(self, "_degraded", True))
            if self._browser.contexts:
                self._context = self._browser.contexts[0]
            else:
                self._context = await self._browser.new_context()
            self._context.set_default_timeout(self.action_timeout_ms)
        else:
            self.profile_dir.mkdir(parents=True, exist_ok=True)
            if self._context is None:
                self._context = await self._playwright.chromium.launch_persistent_context(
                    user_data_dir=str(self.profile_dir),
                    headless=self.headless,
                    args=["--disable-blink-features=AutomationControlled"],
                )
                self._context.set_default_timeout(self.action_timeout_ms)
                self._context.on("close", lambda *_: setattr(self, "_degraded", True))

        pages = [p for p in self._context.pages if not p.is_closed()]
        if pages:
            self._page = pages[-1]
        else:
            self._page = await self._context.new_page()
            # Restore tabs from last checkpoint if recovering from crash
            if self._last_tab_urls:
                first = self._last_tab_urls[0]
                if validate_http_url(first):
                    try:
                        await self._page.goto(first, wait_until="domcontentloaded", timeout=self.action_timeout_ms)
                    except Exception:
                        pass
        self._attach_page_listeners(self._page)
        self._last_activity = time.time()
        return self._page

    async def _capture_snapshot_unlocked(self, page: Any) -> SnapshotState:
        all_elements: List[Dict[str, Any]] = []
        truncated = False
        media_state: Optional[Dict[str, Any]] = None
        frame_map: Dict[str, Any] = {}
        remaining = self.max_snapshot_elements

        frames = [page.main_frame] + [f for f in page.frames if f != page.main_frame]
        for idx, frame in enumerate(frames):
            if remaining <= 0:
                truncated = True
                break
            fid = f"f{idx}"
            frame_map[fid] = frame
            try:
                res = await frame.evaluate(_FRAME_SNAPSHOT_JS, {"frameId": fid, "maxElements": remaining})
                els = res.get("elements") or []
                all_elements.extend(els)
                remaining -= len(els)
                if res.get("truncated"):
                    truncated = True
                if media_state is None and res.get("media_state") is not None:
                    media_state = res["media_state"]
            except Exception:
                continue

        self._snapshot_counter += 1
        snap_id = f"snap-{self._snapshot_counter}"
        url = page.url
        try:
            title = await page.title()
        except Exception:
            title = ""
        state_hash = compute_state_hash(url, all_elements, media_state)
        ref_map = {el["ref"]: el for el in all_elements if "ref" in el}
        recent_dialogs = list(self._dialog_log)
        self._dialog_log.clear()

        snap = SnapshotState(
            snapshot_id=snap_id,
            url=url,
            title=title,
            state_hash=state_hash,
            elements=all_elements,
            truncated=truncated,
            media_state=media_state,
            ref_map=ref_map,
            frame_map=frame_map,
            dialogs=recent_dialogs,
        )
        snap.diff = compute_snapshot_diff(self._latest_snapshot, snap)
        self._latest_snapshot = snap
        self._last_activity = time.time()
        try:
            self._last_tab_urls = [p.url for p in self._context.pages if not p.is_closed() and p.url.startswith("http")]
        except Exception:
            pass
        return snap

    def _validate_ref_unlocked(self, ref: str, snapshot_id: Optional[str]) -> Dict[str, Any]:
        if self._latest_snapshot is None:
            raise ValueError("No browser snapshot exists yet. Capture a snapshot first.")
        # Allow engine to omit snapshot_id (G14) by defaulting to latest ONLY when None
        if snapshot_id is not None and snapshot_id != self._latest_snapshot.snapshot_id:
            raise ValueError(
                f"Stale snapshot_id '{snapshot_id}'. Latest snapshot is '{self._latest_snapshot.snapshot_id}'."
            )
        el = self._latest_snapshot.ref_map.get(ref)
        if el is None:
            raise ValueError(f"Unknown element ref '{ref}' in snapshot '{self._latest_snapshot.snapshot_id}'.")
        return el

    async def _locate_ref_unlocked(self, page: Any, ref: str, el_info: Dict[str, Any]) -> Tuple[Any, Any]:
        frame_id = el_info.get("frame_id", "f0")
        local_ref = ref.split(":", 1)[1] if ":" in ref else ref
        frame = (self._latest_snapshot.frame_map.get(frame_id) if self._latest_snapshot else None) or page.main_frame

        # Regular DOM locator first
        loc = frame.locator(f'[data-jarvis-ref="{local_ref}"]')
        try:
            if await loc.count() > 0:
                return frame, loc.first
        except Exception:
            pass

        # Shadow DOM deep handle fallback
        if el_info.get("shadow"):
            handle = await frame.evaluate_handle(_DEEP_FIND_REF_JS, local_ref)
            el_handle = handle.as_element()
            if el_handle is not None:
                return frame, el_handle

        # Accessible role + name fallback
        role = el_info.get("role")
        name = el_info.get("name")
        if role and name:
            role_loc = frame.get_by_role(role, name=name)
            try:
                if await role_loc.count() > 0:
                    return frame, role_loc.first
            except Exception:
                pass
        raise ValueError(f"Element ref '{ref}' is no longer attached to the page.")

    async def _wait_for_settle(self, page: Any) -> None:
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=min(self.action_timeout_ms, 8000))
        except Exception:
            pass

    async def _capture_ring_screenshot_unlocked(self, page: Any) -> None:
        try:
            raw = await page.screenshot(type="jpeg", quality=60, full_page=False, timeout=5000)
            self._screenshot_ring.append(raw)
        except Exception:
            pass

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
        snapshot_id: Optional[str] = None,
        cancel_token: Optional[CancelToken] = None,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        async with self._lock:
            self._check_cancelled(cancel_token)
            page = await self.ensure_started()
            el_info = self._validate_ref_unlocked(ref, snapshot_id)
            _, target = await self._locate_ref_unlocked(page, ref, el_info)
            await target.click(timeout=self.action_timeout_ms)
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
        snapshot_id: Optional[str],
        text: str,
        cancel_token: Optional[CancelToken] = None,
    ) -> Dict[str, Any]:
        async with self._lock:
            self._check_cancelled(cancel_token)
            page = await self.ensure_started()
            el_info = self._validate_ref_unlocked(ref, snapshot_id)
            if is_sensitive_element(el_info):
                raise PermissionError("Refusing to fill password or payment card field (§6.6).")
            _, target = await self._locate_ref_unlocked(page, ref, el_info)
            await target.fill(text, timeout=self.action_timeout_ms)
            self._check_cancelled(cancel_token)
            snap = await self._capture_snapshot_unlocked(page)
            return snap.to_dict()

    async def select(
        self,
        ref: str,
        snapshot_id: Optional[str],
        value: str,
        cancel_token: Optional[CancelToken] = None,
    ) -> Dict[str, Any]:
        async with self._lock:
            self._check_cancelled(cancel_token)
            page = await self.ensure_started()
            el_info = self._validate_ref_unlocked(ref, snapshot_id)
            _, target = await self._locate_ref_unlocked(page, ref, el_info)
            await target.select_option(value, timeout=self.action_timeout_ms)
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

    async def wait_for(
        self,
        condition: str,
        value: Optional[str] = None,
        timeout_ms: int = 15000,
        cancel_token: Optional[CancelToken] = None,
    ) -> Dict[str, Any]:
        """Cancel-aware wait for page/media conditions (Phase 1.4)."""
        cond = condition.lower()
        deadline = time.time() + (min(int(timeout_ms), 120000) / 1000.0)
        async with self._lock:
            page = await self.ensure_started()
            if cond == "network_idle":
                await page.wait_for_load_state("networkidle", timeout=timeout_ms)
                return (await self._capture_snapshot_unlocked(page)).to_dict()

            while time.time() < deadline:
                self._check_cancelled(cancel_token)
                try:
                    if cond == "selector_visible" and value:
                        if await page.locator(value).first.is_visible():
                            return (await self._capture_snapshot_unlocked(page)).to_dict()
                    elif cond == "selector_hidden" and value:
                        loc = page.locator(value)
                        if await loc.count() == 0 or not await loc.first.is_visible():
                            return (await self._capture_snapshot_unlocked(page)).to_dict()
                    elif cond == "text_present" and value:
                        body = await page.inner_text("body")
                        if value.lower() in body.lower():
                            return (await self._capture_snapshot_unlocked(page)).to_dict()
                    elif cond == "url_matches" and value:
                        import re
                        if re.search(value, page.url):
                            return (await self._capture_snapshot_unlocked(page)).to_dict()
                    elif cond in ("media_playing", "media_ended", "media_time_gte"):
                        st = await self._read_media_state_any_frame(page)
                        if cond == "media_playing" and st.get("has_video") and not st.get("paused"):
                            return {"matched": True, "media_state": st}
                        if cond == "media_ended" and st.get("has_video") and st.get("ended"):
                            return {"matched": True, "media_state": st}
                        if cond == "media_time_gte" and st.get("has_video"):
                            target_t = float(value or 0)
                            if float(st.get("current_time", 0)) >= target_t:
                                return {"matched": True, "media_state": st}
                    else:
                        raise ValueError(f"Unsupported wait condition '{condition}' or missing value.")
                except ValueError:
                    raise
                except Exception:
                    pass
                await asyncio.sleep(0.25)

            raise TimeoutError(f"wait_for({condition}={value!r}) timed out after {timeout_ms}ms.")

    async def _read_media_state_any_frame(self, page: Any) -> Dict[str, Any]:
        js = """() => {
          const v = document.querySelector('video');
          if (!v) return { has_video: false };
          return {
            has_video: true,
            paused: Boolean(v.paused),
            muted: Boolean(v.muted),
            ended: Boolean(v.ended),
            current_time: Number(v.currentTime || 0),
            duration: Number.isFinite(v.duration) ? Number(v.duration) : 0,
            ready_state: Number(v.readyState || 0),
            url: window.location.href
          };
        }"""
        frames = [page.main_frame] + [f for f in page.frames if f != page.main_frame]
        for f in frames:
            try:
                st = await f.evaluate(js)
                if st and st.get("has_video"):
                    return st
            except Exception:
                continue
        return {"has_video": False, "url": page.url}

    async def read_media_state(self, cancel_token: Optional[CancelToken] = None) -> Dict[str, Any]:
        async with self._lock:
            self._check_cancelled(cancel_token)
            page = await self.ensure_started()
            return await self._read_media_state_any_frame(page)

    async def dom_query(
        self,
        selector: str,
        limit: int = 10,
        attrs: Optional[List[str]] = None,
        cancel_token: Optional[CancelToken] = None,
    ) -> Dict[str, Any]:
        if not validate_css_selector(selector):
            raise ValueError(f"Invalid CSS selector: {selector!r}")
        async with self._lock:
            self._check_cancelled(cancel_token)
            page = await self.ensure_started()
            matches = await page.evaluate(
                """({selector, limit, attrs}) => {
                  const nodes = Array.from(document.querySelectorAll(selector)).slice(0, limit);
                  return nodes.map(el => {
                    const item = { tag: el.tagName.toLowerCase(), text: (el.innerText || '').trim().slice(0, 120) };
                    if (attrs && attrs.length) {
                      item.attrs = {};
                      for (const a of attrs) item.attrs[a] = el.getAttribute(a);
                    }
                    return item;
                  });
                }""",
                {"selector": selector, "limit": min(int(limit), 25), "attrs": list(attrs or [])},
            )
            return {"selector": selector, "count": len(matches), "matches": matches}

    async def dom_patch(
        self,
        ops: List[Dict[str, Any]],
        cancel_token: Optional[CancelToken] = None,
    ) -> Dict[str, Any]:
        """Allow-listed DOM overlay modifications (max 10 ops, validated & logged)."""
        if len(ops) > 10:
            raise ValueError("dom_patch accepts at most 10 operations per call.")
        allowed_ops = {"remove", "hide", "set_attr", "click_js"}
        for op in ops:
            if op.get("op") not in allowed_ops:
                raise ValueError(f"Unsupported dom_patch op: {op.get('op')!r}")
            if not validate_css_selector(str(op.get("selector", ""))):
                raise ValueError(f"Invalid selector in dom_patch: {op.get('selector')!r}")

        async with self._lock:
            self._check_cancelled(cancel_token)
            page = await self.ensure_started()
            applied = await page.evaluate(
                """(ops) => {
                  let count = 0;
                  for (const item of ops) {
                    const els = Array.from(document.querySelectorAll(item.selector));
                    for (const el of els) {
                      if (item.op === 'remove') { el.remove(); count++; }
                      else if (item.op === 'hide') { el.style.display = 'none'; count++; }
                      else if (item.op === 'set_attr' && item.attr) { el.setAttribute(item.attr, item.value || ''); count++; }
                      else if (item.op === 'click_js') { el.click(); count++; }
                    }
                  }
                  return count;
                }""",
                ops,
            )
            log_diagnostic("browser_dom_patch", outcome="ok", payload={"ops": ops, "applied": applied, "url": page.url})
            snap = await self._capture_snapshot_unlocked(page)
            return {"applied": applied, "snapshot": snap.to_dict()}

    async def eval_js(
        self,
        script: str,
        cancel_token: Optional[CancelToken] = None,
    ) -> Dict[str, Any]:
        """Restricted JS execution: disabled unless browser.allow_eval=true, blocked on sensitive pages."""
        if not self.allow_eval:
            raise PermissionError("browser_eval is disabled by default (set browser.allow_eval: true).")
        async with self._lock:
            self._check_cancelled(cancel_token)
            page = await self.ensure_started()
            if is_sensitive_page(page.url):
                raise PermissionError("browser_eval is blocked on login/payment pages.")
            res = await page.evaluate(script)
            text = json.dumps(res, ensure_ascii=False, default=str)[:4096]
            log_diagnostic("browser_eval", outcome="ok", payload={"url": page.url, "script": script[:200], "result": text[:500]})
            return {"url": page.url, "result": text}

    async def download_wait(
        self,
        timeout_ms: int = 30000,
        cancel_token: Optional[CancelToken] = None,
    ) -> Dict[str, Any]:
        self.downloads_dir.mkdir(parents=True, exist_ok=True)
        async with self._lock:
            self._check_cancelled(cancel_token)
            page = await self.ensure_started()
            async with page.expect_download(timeout=min(int(timeout_ms), 120000)) as dl_info:
                download = await dl_info.value
            suggested = Path(download.suggested_filename).name
            dest = (self.downloads_dir / suggested).resolve()
            if not dest.is_relative_to(self.downloads_dir.resolve()):
                raise PermissionError("Download filename escaped downloads directory.")
            await download.save_as(str(dest))
            return {"path": str(dest), "size_bytes": dest.stat().st_size, "filename": suggested}

    async def sweep_popups(self) -> List[str]:
        async with self._lock:
            if not self.is_started:
                return []
            return await self.popup_watcher.sweep_page(self._page)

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
                self._attach_page_listeners(new_page)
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
                self._page = pages[-1] if pages else await self._context.new_page()
                pages = [p for p in self._context.pages if not p.is_closed()]
                self._latest_snapshot = None
            elif act != "list":
                raise ValueError(f"Unsupported tabs action: {action}")

            tab_list = []
            for i, p in enumerate(pages):
                try:
                    title = await p.title()
                except Exception:
                    title = ""
                tab_list.append({"index": i, "url": p.url, "title": title, "active": p == self._page})
            return {"tabs": tab_list, "count": len(tab_list)}

    async def screenshot(self, cancel_token: Optional[CancelToken] = None) -> Dict[str, Any]:
        async with self._lock:
            self._check_cancelled(cancel_token)
            page = await self.ensure_started()
            self.screenshot_dir.mkdir(parents=True, exist_ok=True)
            out_path = self.screenshot_dir / f"browser_{int(time.time() * 1000)}.png"
            await page.screenshot(path=str(out_path), full_page=False)
            await self._capture_ring_screenshot_unlocked(page)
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
                el_info = self._validate_ref_unlocked(ref, snapshot_id)
                _, target = await self._locate_ref_unlocked(page, ref, el_info)
                text = (await target.inner_text(timeout=self.action_timeout_ms)).strip()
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

    async def expose_binding(self, name: str, callback: Any) -> None:
        async with self._lock:
            page = await self.ensure_started()
            await page.context.expose_binding(name, callback)

    async def fetch_page_text_js(
        self,
        url: str,
        cancel_token: Optional[CancelToken] = None,
    ) -> Dict[str, str]:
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
        """Close launched browser cleanly; NEVER kill a CDP-attached user browser (9.8)."""
        async with self._lock:
            if not self._attached_via_cdp and self._context is not None:
                try:
                    await self._context.close()
                except Exception:
                    pass
            self._context = None
            self._page = None
            self._browser = None
            if self._playwright is not None:
                try:
                    await self._playwright.stop()
                except Exception:
                    pass
                self._playwright = None
            self._latest_snapshot = None
            self._attached_via_cdp = False
