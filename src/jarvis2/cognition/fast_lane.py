"""Deterministic zero-LLM Intent Fast Lane (Plan v3 B6)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Optional

_URL_RE = re.compile(r"^(?:open|go to|navigate to)\s+(https?://\S+|\b[a-z0-9-]+\.(?:com|org|net|io|dev|edu|gov|local|ai)(?:/\S*)?)\s*$", re.IGNORECASE)
_SCROLL_RE = re.compile(r"^scroll\s+(up|down|top|bottom)\s*$", re.IGNORECASE)
_PLAY_YT_RE = re.compile(r"^play\s+(.+?)\s+on\s+youtube\s*$", re.IGNORECASE)
_KNOWN_SITES = {
    "youtube": "https://www.youtube.com",
    "github": "https://github.com",
    "google": "https://www.google.com",
}


@dataclass
class FastLaneAction:
    tool: str
    arguments: Dict[str, Any]
    description: str


def match_fast_lane(utterance: str, *, browser_alive: bool = False) -> Optional[FastLaneAction]:
    """
    Match strictly unambiguous single-step intents for zero-LLM execution.
    Returns None for anything compound, ambiguous, or multi-step.
    """
    text = re.sub(r"^jarvis[\s,]+", "", (utterance or "").strip(), flags=re.IGNORECASE).strip()
    lower = text.lower()
    if not text or any(sep in lower for sep in (" and ", " then ", " after ")):
        return None

    m = _URL_RE.match(text)
    if m:
        url = m.group(1)
        if not url.lower().startswith(("http://", "https://")):
            url = f"https://{url}"
        return FastLaneAction("browser_navigate", {"url": url}, f"Opening {url}")

    if lower.startswith("open "):
        site = lower[5:].strip().rstrip(".")
        if site in _KNOWN_SITES:
            return FastLaneAction("browser_navigate", {"url": _KNOWN_SITES[site]}, f"Opening {site}")

    m = _SCROLL_RE.match(text)
    if m and browser_alive:
        direction = m.group(1).lower()
        return FastLaneAction("browser_scroll", {"direction": direction}, f"Scrolling {direction}")

    if lower in ("go back", "back") and browser_alive:
        return FastLaneAction("browser_back", {}, "Going back")

    if lower in ("pause video", "pause playback") and browser_alive:
        return FastLaneAction("youtube_control", {"action": "pause"}, "Pausing video")

    if lower in ("resume video", "unpause video") and browser_alive:
        return FastLaneAction("youtube_control", {"action": "play"}, "Resuming video")

    m = _PLAY_YT_RE.match(text)
    if m:
        q = m.group(1).strip()
        return FastLaneAction("youtube_play", {"query": q}, f"Playing {q} on YouTube")

    if lower in ("list files", "list files in current directory"):
        return FastLaneAction("file_list", {"path": "."}, "Listing files")

    return None
