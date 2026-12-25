"""Windows UI Automation grounding session with snapshot_id + refs (Phase 10.1)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from jarvis2.workers.desktop.policy import DesktopPolicy


@dataclass
class DesktopSnapshot:
    snapshot_id: str
    window: str
    state_hash: str
    elements: List[Dict[str, Any]] = field(default_factory=list)
    ref_map: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "window": self.window,
            "state_hash": self.state_hash,
            "elements": self.elements,
        }


class UIASession:
    """Wraps Windows uiautomation into the same snapshot/ref shape as BrowserSession."""

    def __init__(self, policy: Optional[DesktopPolicy] = None, max_elements: int = 80):
        self.policy = policy or DesktopPolicy()
        self.max_elements = max_elements
        self._counter = 0
        self.latest_snapshot: Optional[DesktopSnapshot] = None

    def snapshot(self, window_title: Optional[str] = None) -> Dict[str, Any]:
        import uiautomation as auto

        win = auto.GetForegroundControl()
        if window_title:
            cand = auto.WindowControl(searchDepth=1, SubName=window_title)
            if cand.Exists(1):
                win = cand
        if win is None:
            raise RuntimeError("window not found")

        win_name = getattr(win, "Name", "") or ""
        elements: List[Dict[str, Any]] = []
        ref_map: Dict[str, Any] = {}
        idx = 1

        def _walk(ctrl, depth: int = 0):
            nonlocal idx
            if depth > 4 or len(elements) >= self.max_elements:
                return
            try:
                ctype = str(getattr(ctrl, "ControlTypeName", "") or "").replace("Control", "").lower()
                name = (getattr(ctrl, "Name", "") or "").strip()
                if ctype in ("button", "edit", "combobox", "checkbox", "radio", "tabitem", "hyperlink", "menuitem", "listitem") and name:
                    ref = f"d{idx}"
                    idx += 1
                    rect = ctrl.BoundingRectangle
                    bbox = [rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top] if rect else [0, 0, 0, 0]
                    info: Dict[str, Any] = {
                        "ref": ref,
                        "role": ctype,
                        "name": name[:100],
                        "enabled": bool(getattr(ctrl, "IsEnabled", True)),
                        "bbox": bbox,
                    }
                    try:
                        info["is_password"] = bool(ctrl.IsPassword)
                    except Exception:
                        info["is_password"] = False
                    elements.append(info)
                    ref_map[ref] = (ctrl, info)
                for child in ctrl.GetChildren():
                    _walk(child, depth + 1)
            except Exception:
                return

        _walk(win)
        self._counter += 1
        snap_id = f"dsnap-{self._counter}"
        state_hash = hashlib.sha1(json.dumps({"w": win_name, "e": [(e["role"], e["name"]) for e in elements]}, sort_keys=True).encode()).hexdigest()[:16]
        snap = DesktopSnapshot(snapshot_id=snap_id, window=win_name, state_hash=state_hash, elements=elements, ref_map=ref_map)
        self.latest_snapshot = snap
        return snap.to_dict()

    def _get_ctrl(self, ref: str, snapshot_id: Optional[str]):
        if self.latest_snapshot is None:
            raise ValueError("No desktop snapshot exists yet.")
        if snapshot_id is not None and snapshot_id != self.latest_snapshot.snapshot_id:
            raise ValueError(f"Stale desktop snapshot_id '{snapshot_id}'.")
        pair = self.latest_snapshot.ref_map.get(ref)
        if not pair:
            raise ValueError(f"Unknown desktop ref '{ref}'.")
        return pair

    def click(self, ref: str, snapshot_id: Optional[str] = None) -> Dict[str, Any]:
        ctrl, info = self._get_ctrl(ref, snapshot_id)
        allowed, reason = self.policy.check_app(self.latest_snapshot.window)
        if not allowed:
            raise PermissionError(reason)
        try:
            ctrl.GetInvokePattern().Invoke()
        except Exception:
            ctrl.Click()
        return {"ok": True, "clicked": info["name"], "window": self.latest_snapshot.window}

    def type_text(self, text: str, ref: Optional[str] = None, snapshot_id: Optional[str] = None) -> Dict[str, Any]:
        if ref is not None:
            ctrl, info = self._get_ctrl(ref, snapshot_id)
            ok, reason = self.policy.check_app(self.latest_snapshot.window)
            if not ok:
                raise PermissionError(reason)
            ok_t, reason_t = self.policy.check_type_target(info["name"], is_password=info.get("is_password", False))
            if not ok_t:
                raise PermissionError(reason_t)
            try:
                ctrl.GetValuePattern().SetValue(text)
            except Exception:
                ctrl.SendKeys(text)
            return {"ok": True, "typed_into": info["name"]}
        import uiautomation as auto
        auto.SendKeys(text)
        return {"ok": True, "typed_into": "focused"}

    def focus_window(self, title: str) -> Dict[str, Any]:
        import uiautomation as auto
        allowed, reason = self.policy.check_app(title)
        if not allowed:
            raise PermissionError(reason)
        win = auto.WindowControl(searchDepth=1, SubName=title)
        if not win.Exists(2):
            raise RuntimeError(f"window not found: {title}")
        win.SetFocus()
        return {"ok": True, "window": win.Name}

    def send_key(self, combo: str) -> Dict[str, Any]:
        import uiautomation as auto
        auto.SendKeys(combo)
        return {"ok": True, "combo": combo}

    def wait_for(self, mode: str, value: Optional[str] = None, timeout_ms: int = 10000) -> Dict[str, Any]:
        """Wait for a desktop window, element name, or screen idle settle (A9)."""
        import time
        deadline = time.time() + (max(100, int(timeout_ms)) / 1000.0)
        m = mode.lower()
        if m == "idle":
            import mss
            from jarvis2.perception.screen_stream import ScreenDiffTracker
            tracker = ScreenDiffTracker(settle_ms=300, stuck_seconds=max(1.0, timeout_ms / 1000.0))
            with mss.mss() as sct:
                while time.time() < deadline:
                    raw = bytes(sct.grab(sct.monitors[1]).rgb)
                    ev = tracker.push_frame(raw)
                    if ev and ev.kind == "SCREEN_SETTLED":
                        return {"ok": True, "mode": "idle", "settled": True}
                    time.sleep(0.15)
            raise TimeoutError(f"desktop_wait_for(idle) timed out after {timeout_ms}ms")

        import uiautomation as auto
        while time.time() < deadline:
            if m == "window" and value:
                win = auto.WindowControl(searchDepth=1, SubName=value)
                if win.Exists(0):
                    return {"ok": True, "mode": "window", "window": win.Name}
            elif m == "element" and value:
                snap = self.snapshot()
                for el in snap["elements"]:
                    if value.lower() in el.get("name", "").lower():
                        return {"ok": True, "mode": "element", "element": el, "snapshot_id": snap["snapshot_id"]}
            else:
                raise ValueError(f"Unsupported desktop_wait_for mode '{mode}' or missing value.")
            time.sleep(0.25)
        raise TimeoutError(f"desktop_wait_for({mode}={value!r}) timed out after {timeout_ms}ms")
