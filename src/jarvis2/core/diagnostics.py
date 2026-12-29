"""Structured diagnostics logging with secret redaction and memory helpers."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

import psutil

from jarvis2.config import PROJECT_ROOT

DEFAULT_DIAGNOSTICS_PATH = PROJECT_ROOT / "logs" / "diagnostics.jsonl"

_SENSITIVE_KEY_PARTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "cookie",
    "authorization",
    "api_key",
    "apikey",
    "credential",
    "set-cookie",
)

_SECRET_VALUE_PATTERNS = [
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE),
    re.compile(r"(gh[pousr]_[A-Za-z0-9_]{20,})"),
    re.compile(r"(sk-[A-Za-z0-9_\-]{16,})"),
]

_log_lock = threading.Lock()


def redact_sensitive(obj: Any, max_str_len: int = 1000) -> Any:
    """Recursively redact secrets, tokens, cookies, passwords, and truncate huge strings."""
    if isinstance(obj, dict):
        cleaned: Dict[str, Any] = {}
        for k, v in obj.items():
            key_lower = str(k).lower()
            if any(part in key_lower for part in _SENSITIVE_KEY_PARTS) and not (
                key_lower
                in (
                    "prompt_tokens",
                    "completion_tokens",
                    "tokens_in",
                    "tokens_out",
                    "think_budget_tokens",
                    "context_tokens",
                    "num_predict",
                )
                and isinstance(v, (int, float))
            ):
                cleaned[str(k)] = "[REDACTED]"
            elif key_lower in ("html", "page_html", "cookies", "raw_page"):
                cleaned[str(k)] = "[OMITTED]"
            else:
                cleaned[str(k)] = redact_sensitive(v, max_str_len=max_str_len)
        return cleaned
    if isinstance(obj, list):
        return [redact_sensitive(item, max_str_len=max_str_len) for item in obj[:50]]
    if isinstance(obj, str):
        text = obj
        for pat in _SECRET_VALUE_PATTERNS:
            if pat.groups >= 1 and "Bearer" in pat.pattern:
                text = pat.sub(r"\1[REDACTED]", text)
            else:
                text = pat.sub("[REDACTED]", text)
        if len(text) > max_str_len:
            return text[:max_str_len] + "...[TRUNCATED]"
        return text
    if isinstance(obj, (int, float, bool)) or obj is None:
        return obj
    return redact_sensitive(str(obj), max_str_len=max_str_len)


def log_diagnostic(
    event_type: str,
    payload: Optional[Dict[str, Any]] = None,
    *,
    action: Optional[str] = None,
    duration_ms: Optional[float] = None,
    outcome: Optional[str] = None,
    error: Optional[str] = None,
    log_path: Optional[str | os.PathLike] = None,
) -> None:
    """Append a structured JSONL diagnostic record safely."""
    path = Path(log_path) if log_path else DEFAULT_DIAGNOSTICS_PATH
    entry: Dict[str, Any] = {
        "timestamp": time.time(),
        "event_type": event_type,
    }
    if action is not None:
        entry["action"] = action
    if duration_ms is not None:
        entry["duration_ms"] = round(duration_ms, 2)
    if outcome is not None:
        entry["outcome"] = outcome
    if error is not None:
        entry["error"] = redact_sensitive(str(error), max_str_len=500)
    if payload is not None:
        entry["data"] = redact_sensitive(payload)

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        with _log_lock:
            with open(path, "a", encoding="utf-8") as f:
                f.write(line)
    except Exception:
        # Logging must never crash the assistant
        pass


def get_available_memory_mb() -> float:
    """Return available system memory in megabytes."""
    return psutil.virtual_memory().available / (1024 * 1024)


def is_memory_low(min_available_mb: float = 1536.0) -> bool:
    """Return True if available RAM is below min_available_mb."""
    return get_available_memory_mb() < min_available_mb
