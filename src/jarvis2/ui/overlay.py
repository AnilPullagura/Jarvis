"""Click-through teaching/presence overlay controller (Phase 10.5, G27)."""

from __future__ import annotations

from typing import Any, Dict, List


class OverlayController:
    """
    Tracks overlay annotations (pointer ring, teach arrows/circles/notes, control border)
    and publishes OVERLAY_UPDATE events to UIAdapter / optional PyQt6 window.
    """

    def __init__(self, event_bus=None):
        self.bus = event_bus
        self.active_annotations: List[Dict[str, Any]] = []

    async def _emit(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.active_annotations.append(payload)
        if len(self.active_annotations) > 20:
            self.active_annotations.pop(0)
        if self.bus is not None:
            from jarvis2.core.event_bus import Event
            await self.bus.emit(Event(type="OVERLAY_UPDATE", source="overlay", priority=90, payload=payload))
        return payload

    async def point(self, x: int, y: int, label: str = "") -> Dict[str, Any]:
        return await self._emit({"kind": "point", "x": x, "y": y, "label": label})

    async def circle(self, x: int, y: int, width: int, height: int, label: str = "") -> Dict[str, Any]:
        return await self._emit({"kind": "circle", "x": x, "y": y, "width": width, "height": height, "label": label})

    async def note(self, text: str, x: int = 40, y: int = 40) -> Dict[str, Any]:
        return await self._emit({"kind": "note", "text": text, "x": x, "y": y})

    def clear(self) -> None:
        self.active_annotations.clear()
