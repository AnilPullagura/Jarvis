"""Command router and TTS echo suppression for live task control."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

CommandKind = Literal[
    "stop",
    "pause",
    "resume",
    "confirm_yes",
    "confirm_no",
    "status_question",
    "correction",
    "new_task",
]


@dataclass
class RoutedCommand:
    kind: CommandKind
    text: str


_STOP_PHRASES = ("stop", "cancel", "terminate", "abort", "stop that", "cancel task", "stop task")
_PAUSE_PHRASES = ("pause", "wait", "hold on", "pause task", "hold up")
_RESUME_PHRASES = ("resume", "continue", "keep going", "go ahead", "carry on", "resume task")
_YES_PHRASES = ("yes", "yeah", "yep", "confirm", "approved", "approve", "proceed", "do it", "yes please")
_NO_PHRASES = ("no", "nope", "deny", "reject", "don't", "do not", "cancel that")
_STATUS_PATTERNS = (
    "what are you doing",
    "what's happening",
    "whats happening",
    "status",
    "progress",
    "how far",
    "are you still",
    "where are you",
)
_CORRECTION_PATTERNS = (
    "instead",
    "actually,",
    "actually ",
    "change that to",
    "change it to",
    "no, open",
    "not that",
    "rather than",
    "switch to",
)


def _normalize(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def is_echo(recognized_text: str, spoken_text: str, overlap_threshold: float = 0.7) -> bool:
    """
    Detect whether recognized microphone text is likely Jarvis's own TTS playback.
    Returns True if normalized text matches or heavily overlaps spoken_text.
    """
    rec = _normalize(recognized_text)
    spk = _normalize(spoken_text)
    if not rec or not spk:
        return False
    if rec == spk:
        return True
    if len(rec) >= 8 and rec in spk:
        return True
    rec_tokens = set(rec.split())
    spk_tokens = set(spk.split())
    if not rec_tokens or not spk_tokens:
        return False
    overlap = len(rec_tokens & spk_tokens) / len(rec_tokens)
    return len(rec_tokens) >= 2 and overlap >= overlap_threshold


def route_command(
    text: str,
    *,
    task_active: bool = False,
    waiting_confirmation: bool = False,
) -> RoutedCommand:
    """
    Route a user utterance into a control command, correction, status query, or new task.
    """
    raw = (text or "").strip()
    norm = _normalize(raw)
    if not norm:
        return RoutedCommand(kind="new_task", text=raw)

    # Strip optional leading "jarvis"
    stripped = re.sub(r"^jarvis\s+", "", norm).strip()

    if waiting_confirmation:
        if stripped in _YES_PHRASES or stripped.startswith("yes "):
            return RoutedCommand(kind="confirm_yes", text=raw)
        if stripped in _NO_PHRASES or stripped.startswith("no "):
            return RoutedCommand(kind="confirm_no", text=raw)

    if stripped in _STOP_PHRASES or (task_active and stripped.startswith(("stop ", "cancel "))):
        return RoutedCommand(kind="stop", text=raw)

    if stripped in _PAUSE_PHRASES:
        return RoutedCommand(kind="pause", text=raw)

    if stripped in _RESUME_PHRASES:
        return RoutedCommand(kind="resume", text=raw)

    if task_active:
        if any(pat in stripped for pat in _STATUS_PATTERNS):
            return RoutedCommand(kind="status_question", text=raw)
        if any(pat in raw.lower() for pat in _CORRECTION_PATTERNS):
            return RoutedCommand(kind="correction", text=raw)

    return RoutedCommand(kind="new_task", text=raw)
