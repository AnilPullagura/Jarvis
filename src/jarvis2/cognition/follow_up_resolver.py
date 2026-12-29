"""FollowUpResolver: decides FOLLOWUP / NEW / CHAT / STEER / ANSWER (Plan v3 A2)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal, Optional

from jarvis2.cognition.session_context import SessionContext

ResolutionKind = Literal["ANSWER", "STEER", "FOLLOWUP", "NEW", "CHAT"]

_URL_OR_DOMAIN_RE = re.compile(r"(https?://\S+|\b[a-z0-9-]+\.(com|org|net|io|dev|edu|gov|local|ai)\b)", re.IGNORECASE)
_PAGE_ACTION_PREFIXES = (
    "play",
    "click",
    "tap",
    "scroll",
    "open the first",
    "open first",
    "open the second",
    "next",
    "previous",
    "back",
    "pause",
    "resume",
    "mute",
    "unmute",
    "search for",
    "search ",
    "select",
    "fill",
    "type",
    "submit",
    "watch",
    "go back",
)
_EXPLICIT_NEW_VERBS = (
    "open ",
    "go to ",
    "navigate to ",
    "launch ",
    "create a file",
    "write a file",
    "research ",
    "list files",
)
_CHAT_STARTERS = (
    "hi",
    "hello",
    "hey",
    "how are you",
    "what is ",
    "who is ",
    "tell me a joke",
    "thank",
    "thanks",
)


@dataclass
class FollowUpDecision:
    kind: ResolutionKind
    rule: str
    ack: str = ""
    needs_resnapshot: bool = False


class FollowUpResolver:
    """
    Cheap deterministic-first follow-up classifier:
    1) waiting_user -> ANSWER (never queued behind _task_lock!)
    2) running task -> STEER unless explicit new site/app target
    3) alive & fresh browser + page/media verb + no new URL/site -> FOLLOWUP on current page
    4) stale browser (> TTL) + page verb -> FOLLOWUP with needs_resnapshot=True
    5) optional tiny LLM fallback (never blocks)
    """

    def __init__(self, llm_service=None):
        self.llm = llm_service

    def resolve_sync(
        self,
        utterance: str,
        session: Optional[SessionContext],
        *,
        task_status: Optional[str] = None,
        now: Optional[float] = None,
    ) -> FollowUpDecision:
        raw = (utterance or "").strip()
        lower = raw.lower()
        lower = re.sub(r"^jarvis[\s,]+", "", lower).strip()

        # Rule 1a: waiting_user -> ANY non-control utterance is the answer (A4)
        if task_status == "waiting_user":
            return FollowUpDecision(
                kind="ANSWER",
                rule="waiting_user_is_answer",
                ack="Got your reply, continuing.",
            )

        # Rule 1b: running task -> STEER unless explicit new URL/site/switch
        has_url = bool(_URL_OR_DOMAIN_RE.search(lower))
        if task_status in ("running", "paused"):
            if lower.startswith("switch ") or lower.startswith("switch to "):
                return FollowUpDecision(kind="NEW", rule="explicit_switch", ack="Switching task.")
            if has_url and lower.startswith(_EXPLICIT_NEW_VERBS):
                return FollowUpDecision(kind="NEW", rule="running_explicit_new_url", ack="Starting new target.")
            return FollowUpDecision(kind="STEER", rule="running_task_steer", ack="Updating the active task.")

        # Check explicit new site / URL first
        if has_url and lower.startswith(("open ", "go to ", "navigate to ")):
            return FollowUpDecision(kind="NEW", rule="explicit_new_url")

        # Rule 2: Browser alive + page/media verb + no new URL -> FOLLOWUP
        if session is not None and session.active_browser.alive:
            is_page_verb = any(lower == p or lower.startswith(p) for p in _PAGE_ACTION_PREFIXES)
            # Exclude "open <site>" when not referencing ordinal/page item
            explicit_other = lower.startswith(("launch ", "research ", "list files", "create file", "write file"))
            if is_page_verb and not has_url and not explicit_other:
                fresh = session.is_browser_fresh(now=now)
                host = session.active_browser.host or "current page"
                if fresh:
                    return FollowUpDecision(
                        kind="FOLLOWUP",
                        rule="fresh_browser_page_verb",
                        ack=f"On {host}, {raw}.",
                        needs_resnapshot=False,
                    )
                return FollowUpDecision(
                    kind="FOLLOWUP",
                    rule="stale_browser_needs_resnapshot",
                    ack=f"The browser tab on {host} is older than the TTL; checking it first.",
                    needs_resnapshot=True,
                )

        # Rule 3: obvious casual chat
        if any(lower == c or lower.startswith(c) for c in _CHAT_STARTERS) and not has_url:
            return FollowUpDecision(kind="CHAT", rule="chat_starter")

        return FollowUpDecision(kind="NEW", rule="default_new_task")
