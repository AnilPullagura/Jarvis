"""Browser safety guards and deterministic popup/overlay dismissal rules (Phase 1.6, §6.6)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import yaml

from jarvis2.config import load_config, resolve_path

_SENSITIVE_URL_PARTS = ("/login", "/signin", "/sign-in", "/checkout", "/payment", "/billing", "/account/security")
_SENSITIVE_FIELD_NAMES = ("password", "passwd", "cc-number", "cardnumber", "cvv", "cvc", "otp", "totp")


def is_sensitive_page(url: str) -> bool:
    parsed = urlparse(url or "")
    path_lower = (parsed.path or "").lower()
    return any(part in path_lower for part in _SENSITIVE_URL_PARTS)


def is_sensitive_element(el_info: Dict[str, Any]) -> bool:
    el_type = str(el_info.get("input_type", "")).lower()
    name = str(el_info.get("name", "")).lower()
    if el_type in ("password", "cc-number"):
        return True
    return any(part in name for part in _SENSITIVE_FIELD_NAMES)


def validate_css_selector(selector: str) -> bool:
    if not selector or not isinstance(selector, str):
        return False
    s = selector.strip()
    if len(s) > 300 or "\x00" in s:
        return False
    # Disallow obvious script/html injection chars in selectors
    return not bool(re.search(r"[<>`]", s))


class PopupWatcher:
    """Loads config/popup_rules.yaml and applies safe deterministic dismissals (0 LLM calls)."""

    def __init__(self, rules_path: Optional[str | Path] = None):
        cfg = load_config()
        raw_path = rules_path or cfg.get("browser", {}).get("popup_rules", "config/popup_rules.yaml")
        self.rules_path = resolve_path(raw_path)
        self.rules: List[Dict[str, Any]] = self._load_rules()
        self.dismiss_log: List[Dict[str, Any]] = []

    def _load_rules(self) -> List[Dict[str, Any]]:
        if not self.rules_path.exists():
            return []
        try:
            with open(self.rules_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            rules = data.get("rules", [])
            return [r for r in rules if isinstance(r, dict)]
        except Exception:
            return []

    async def sweep_page(self, page: Any) -> List[str]:
        """Run all configured popup rules against page (and frames); return names of triggered rules."""
        triggered: List[str] = []
        frames = [page.main_frame] + [f for f in getattr(page, "frames", []) if f != page.main_frame]
        for rule in self.rules:
            rule_name = str(rule.get("name", "unnamed"))
            selectors = rule.get("selectors") or []
            for sel in selectors:
                if not validate_css_selector(sel):
                    continue
                for frame in frames:
                    try:
                        loc = frame.locator(sel)
                        if await loc.count() > 0 and await loc.first.is_visible():
                            await loc.first.click(timeout=1500)
                            triggered.append(rule_name)
                            self.dismiss_log.append({"rule": rule_name, "selector": sel, "url": page.url})
                            break
                    except Exception:
                        continue
                if rule_name in triggered:
                    break
        return triggered
