"""Desktop computer-use safety policy (Phase 10.9 — stricter than reference)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from jarvis2.config import load_config

_PASSWORD_HINTS = ("password", "passcode", "pin", "cvv", "card number", "credit card", "secret")


class DesktopPolicy:
    """Enforces app allowlist, password-field refusal, and always-confirm actions."""

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        cfg = config if config is not None else load_config()
        d_cfg = cfg.get("desktop", {})
        self.enabled: bool = bool(d_cfg.get("enabled", False))
        self.allowed_apps: List[str] = [a.lower() for a in d_cfg.get("allowed_apps", ["chrome", "chromium", "explorer", "notepad"])]
        self.always_confirm: set[str] = set(d_cfg.get("always_confirm", []))
        self._session_approved_apps: set[str] = set()

    def approve_app(self, app_name: str) -> None:
        self._session_approved_apps.add(app_name.lower().strip())

    def check_app(self, window_title_or_process: str) -> Tuple[bool, str]:
        name = (window_title_or_process or "").lower()
        if not name:
            return False, "No target window identified."
        if any(a in name for a in self.allowed_apps) or any(a in name for a in self._session_approved_apps):
            return True, "allowed"
        return False, f"App '{window_title_or_process}' is not in desktop.allowed_apps; user approval required."

    def check_type_target(self, target_name: str, is_password: bool = False) -> Tuple[bool, str]:
        if is_password:
            return False, "Refusing to type into a password field."
        lower = (target_name or "").lower()
        if any(h in lower for h in _PASSWORD_HINTS):
            return False, f"Refusing to type into sensitive field '{target_name}'."
        return True, "allowed"

    def requires_confirmation(self, action_tag: str) -> bool:
        return action_tag in self.always_confirm
