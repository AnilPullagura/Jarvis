"""Blocker taxonomy and deterministic-first classifier (Phase 2.5 & 10.11)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

BLOCKER_RECOVERY_ORDER: Dict[str, List[str]] = {
    "popup_overlay": ["popup_rules", "dom_patch", "playbook", "llm"],
    "login_required": ["escalate"],
    "captcha_or_2fa": ["escalate"],
    "selector_drift": ["re_snapshot", "role_name_locate", "llm"],
    "video_stalled": ["seek_nudge", "play", "reload_at_checkpoint", "escalate"],
    "network_down": ["backoff_retry", "escalate"],
    "browser_crashed": ["relaunch_restore_tabs"],
    "unexpected_navigation": ["back", "re_navigate_checkpoint"],
    "paywall_or_locked_lesson": ["skip_and_notify"],
    "llm_unavailable": ["backoff_retry", "escalate"],
    "disk_low": ["pause_recording_and_notify"],
    "window_not_found": ["refocus", "launch_or_escalate"],
    "dialog_unexpected": ["classify_dialog", "escalate"],
    "element_not_found_uia": ["uia_resnapshot", "vision_locate", "escalate"],
    "screen_stuck": ["refocus", "retry", "escalate"],
    "focus_stolen": ["refocus", "retry"],
    "uac_prompt": ["escalate"],
    "unknown": ["llm_diagnose", "escalate"],
}


@dataclass
class Blocker:
    blocker_type: str
    detail: str
    recovery_order: List[str]
    needs_escalation: bool = False


def classify_blocker(
    error_text: str = "",
    *,
    url: str = "",
    page_text: str = "",
    media_stalled: bool = False,
    disk_low: bool = False,
    error_type: str = "",
) -> Blocker:
    """Deterministic rules-first blocker classification."""
    err = (error_text or "").lower()
    txt = (page_text or "").lower()
    u = (url or "").lower()

    if disk_low or "disk" in err and "low" in err:
        return Blocker("disk_low", error_text or "Free disk below threshold", BLOCKER_RECOVERY_ORDER["disk_low"], needs_escalation=True)

    if error_type == "browser_crashed" or "target closed" in err or "browser crashed" in err or "disconnected" in err:
        return Blocker("browser_crashed", error_text or "Browser crashed/disconnected", BLOCKER_RECOVERY_ORDER["browser_crashed"])

    if any(k in txt or k in err for k in ("captcha", "verify you are human", "recaptcha", "hcaptcha", "enter otp", "two-factor", "2fa")):
        return Blocker("captcha_or_2fa", "CAPTCHA or 2FA challenge detected", BLOCKER_RECOVERY_ORDER["captcha_or_2fa"], needs_escalation=True)

    if any(k in u for k in ("/login", "/signin", "/sign-in")) or "401 unauthorized" in err or ("sign in" in txt and "password" in txt):
        return Blocker("login_required", "User sign-in required", BLOCKER_RECOVERY_ORDER["login_required"], needs_escalation=True)

    if media_stalled or "stalled" in err:
        return Blocker("video_stalled", error_text or "Video playback stalled", BLOCKER_RECOVERY_ORDER["video_stalled"])

    if any(k in err for k in ("intercepts pointer events", "overlay", "modal")) or "still watching" in txt or "cookie" in err:
        return Blocker("popup_overlay", error_text or "Overlay/modal blocking target", BLOCKER_RECOVERY_ORDER["popup_overlay"])

    if any(k in err for k in ("stale snapshot", "unknown element ref", "not attached", "element not found")):
        return Blocker("selector_drift", error_text or "Element ref/selector drifted", BLOCKER_RECOVERY_ORDER["selector_drift"])

    if any(k in err for k in ("ollama", "connection refused", "llm_unavailable")):
        return Blocker("llm_unavailable", error_text or "Local LLM unavailable", BLOCKER_RECOVERY_ORDER["llm_unavailable"])

    if any(k in err for k in ("timeout", "err_internet_disconnected", "net::err", "network")):
        return Blocker("network_down", error_text or "Network timeout/error", BLOCKER_RECOVERY_ORDER["network_down"])

    if any(k in txt or k in err for k in ("locked lesson", "upgrade to unlock", "paywall")):
        return Blocker("paywall_or_locked_lesson", error_text or "Lesson is locked/paywalled", BLOCKER_RECOVERY_ORDER["paywall_or_locked_lesson"])

    if "uac" in err or "secure desktop" in err:
        return Blocker("uac_prompt", error_text or "UAC prompt requires user", BLOCKER_RECOVERY_ORDER["uac_prompt"], needs_escalation=True)

    if "window not found" in err:
        return Blocker("window_not_found", error_text, BLOCKER_RECOVERY_ORDER["window_not_found"])

    if "focus" in err:
        return Blocker("focus_stolen", error_text, BLOCKER_RECOVERY_ORDER["focus_stolen"])

    if "uia" in err:
        return Blocker("element_not_found_uia", error_text, BLOCKER_RECOVERY_ORDER["element_not_found_uia"])

    return Blocker("unknown", error_text or "Unclassified failure", BLOCKER_RECOVERY_ORDER["unknown"])
