"""YouTube and media control routed through the persistent Playwright BrowserSession."""

from __future__ import annotations

import asyncio
import urllib.parse
from typing import Any, Dict, Optional

from jarvis2.core.cancel_token import CancelToken, token as global_token
from jarvis2.workers.base_worker import BaseWorker, WorkerResult
from jarvis2.workers.browser_session import BrowserSession

_MEDIA_STATE_JS = """
() => {
  const video = document.querySelector('video');
  if (!video) {
    return { has_video: false, paused: true, muted: false, fullscreen: false, current_time: 0, url: window.location.href };
  }
  return {
    has_video: true,
    paused: Boolean(video.paused),
    muted: Boolean(video.muted),
    fullscreen: Boolean(document.fullscreenElement),
    current_time: Number(video.currentTime || 0),
    ready_state: Number(video.readyState || 0),
    url: window.location.href
  };
}
"""

_FIND_FIRST_VIDEO_JS = """
() => {
  const selectors = ['a#video-title[href*="/watch"]', 'ytd-video-renderer a#thumbnail[href*="/watch"]', 'a[href*="/watch?v="]'];
  for (const sel of selectors) {
    const el = document.querySelector(sel);
    if (el && el.href) return el.href;
  }
  return null;
}
"""

_ENSURE_PLAYING_JS = """
async () => {
  const video = document.querySelector('video');
  if (!video) return { ok: false, reason: 'No video element found' };
  if (video.paused) {
    try { await video.play(); } catch (e) {}
  }
  return {
    ok: !video.paused,
    paused: Boolean(video.paused),
    muted: Boolean(video.muted),
    current_time: Number(video.currentTime || 0)
  };
}
"""

_PAUSE_VIDEO_JS = """
() => {
  const video = document.querySelector('video');
  if (!video) return { ok: false };
  video.pause();
  return { ok: true, paused: Boolean(video.paused) };
}
"""


class MediaWorker(BaseWorker):
    """
    Deterministic Worker for YouTube playback via Playwright BrowserSession.
    Opening a search results page alone is NOT considered successful playback;
    video element presence and playback state are verified.
    """

    def __init__(self, event_bus, session: Optional[BrowserSession] = None):
        super().__init__(event_bus)
        self.session = session
        self.bus.subscribe("EXECUTE_STEP", self._on_execute_step)

    def _get_session(self) -> BrowserSession:
        if self.session is None:
            self.session = BrowserSession()
        return self.session

    async def validate(self, params: Dict[str, Any]) -> bool:
        action = str(params.get("action", "")).lower()
        if action in ("play", "search_play"):
            return bool(params.get("query") or params.get("url"))
        if action in ("pause", "resume", "mute", "unmute", "fullscreen", "state"):
            return True
        return False

    async def execute(
        self,
        params: Dict[str, Any],
        cancel_token: Optional[CancelToken] = None,
    ) -> WorkerResult:
        ct = cancel_token or global_token
        if ct.is_cancelled():
            return WorkerResult(success=False, error="Task cancelled by user.")

        action = str(params.get("action", "search_play")).lower()
        platform = str(params.get("platform", "youtube")).lower()
        session = self._get_session()

        try:
            if action in ("play", "search_play"):
                query = str(params.get("query", "")).strip()
                direct_url = params.get("url")
                if platform == "spotify":
                    search_url = f"https://open.spotify.com/search/{urllib.parse.quote(query)}"
                    snap = await session.navigate(search_url, cancel_token=ct)
                    return WorkerResult(
                        success=True,
                        data={"action": "search", "platform": "spotify", "query": query, "url": snap["url"], "playing": False},
                    )

                if direct_url:
                    video_url = str(direct_url)
                    await session.navigate(video_url, cancel_token=ct)
                else:
                    search_url = f"https://www.youtube.com/results?search_query={urllib.parse.quote(query)}"
                    await session.navigate(search_url, cancel_token=ct)
                    video_url = await session.evaluate(_FIND_FIRST_VIDEO_JS, cancel_token=ct)
                    if not video_url:
                        return WorkerResult(
                            success=False,
                            error=f"No playable YouTube video found for '{query}'.",
                            data={"action": action, "platform": "youtube", "query": query, "url": search_url, "playing": False},
                        )
                    await session.navigate(video_url, cancel_token=ct)

                # Wait briefly for video element and attempt playback
                play_state = await session.evaluate(_MEDIA_STATE_JS, cancel_token=ct)
                if not play_state.get("has_video"):
                    return WorkerResult(
                        success=False,
                        error="YouTube video player not found on page.",
                        data={"action": action, "platform": "youtube", "url": play_state.get("url"), "playing": False},
                    )

                await session.evaluate(_ENSURE_PLAYING_JS, cancel_token=ct)
                if (await session.evaluate(_MEDIA_STATE_JS, cancel_token=ct)).get("paused", True):
                    await session.press("k", cancel_token=ct)

                final_state = await session.evaluate(_MEDIA_STATE_JS, cancel_token=ct)
                is_playing = bool(final_state.get("has_video") and not final_state.get("paused", True))
                return WorkerResult(
                    success=is_playing,
                    data={
                        "action": "play",
                        "platform": "youtube",
                        "query": query,
                        "url": final_state.get("url", video_url),
                        "playing": is_playing,
                        "paused": final_state.get("paused", True),
                        "muted": final_state.get("muted", False),
                    },
                    error=None if is_playing else "Video opened but playback did not start.",
                )

            if action == "pause":
                await session.evaluate(_PAUSE_VIDEO_JS, cancel_token=ct)
                state = await session.evaluate(_MEDIA_STATE_JS, cancel_token=ct)
                paused = bool(state.get("has_video") and state.get("paused", False))
                return WorkerResult(
                    success=paused,
                    data={"action": "pause", "url": state.get("url"), "paused": paused, "playing": not paused},
                    error=None if paused else "Could not verify video paused state.",
                )

            if action == "resume":
                await session.evaluate(_ENSURE_PLAYING_JS, cancel_token=ct)
                state = await session.evaluate(_MEDIA_STATE_JS, cancel_token=ct)
                playing = bool(state.get("has_video") and not state.get("paused", True))
                return WorkerResult(
                    success=playing,
                    data={"action": "resume", "url": state.get("url"), "playing": playing, "paused": not playing},
                    error=None if playing else "Could not verify video resumed state.",
                )

            if action in ("mute", "unmute"):
                target_muted = action == "mute"
                await session.evaluate(
                    f"() => {{ const v = document.querySelector('video'); if (v) v.muted = {str(target_muted).lower()}; }}",
                    cancel_token=ct,
                )
                state = await session.evaluate(_MEDIA_STATE_JS, cancel_token=ct)
                ok = bool(state.get("has_video") and state.get("muted") == target_muted)
                return WorkerResult(
                    success=ok,
                    data={"action": action, "url": state.get("url"), "muted": state.get("muted")},
                    error=None if ok else f"Could not verify {action} state.",
                )

            if action == "fullscreen":
                await session.press("f", cancel_token=ct)
                state = await session.evaluate(_MEDIA_STATE_JS, cancel_token=ct)
                return WorkerResult(
                    success=bool(state.get("has_video")),
                    data={"action": "fullscreen", "url": state.get("url"), "fullscreen": state.get("fullscreen")},
                )

            if action == "state":
                state = await session.evaluate(_MEDIA_STATE_JS, cancel_token=ct)
                return WorkerResult(success=True, data=state)

            return WorkerResult(success=False, error=f"Unsupported media action: {action}", recoverable=False)
        except asyncio.CancelledError:
            return WorkerResult(success=False, error="Media action cancelled by user.")
        except Exception as e:
            return WorkerResult(success=False, error=str(e), recoverable=True)

    async def _on_execute_step(self, event):
        worker_name = event.payload.get("worker")
        if worker_name != "MediaWorker":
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
                        "error": "Missing or invalid media action.",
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

    def _create_event(self, event_type, payload=None, priority=80, correlation_id=""):
        from jarvis2.core.event_bus import Event
        return Event(
            type=event_type,
            source="media_worker",
            payload=payload or {},
            priority=priority,
            correlation_id=correlation_id,
        )
