"""Graceful WebSocket UIAdapter bridging Jarvis 2.0 EventBus and Ultron orb UI."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Dict, Optional

import websockets


class UIAdapter:
    def __init__(self, event_bus, ui_components: Optional[dict] = None):
        self.bus = event_bus
        self.clients = set()
        self.current_state = "DORMANT"
        self.ws_server = None
        self.last_status: Dict[str, Any] = {"state": "DORMANT"}

    def start(self):
        print("DEBUG [UIAdapter]: Connecting to EventBus and starting WS server...")
        self.bus.subscribe("STATE_CHANGED", self._on_state_changed)
        self.bus.subscribe("GOAL_READY", self._on_goal_ready)
        self.bus.subscribe("PLAN_READY", self._on_plan_ready)
        self.bus.subscribe("TTS_START", self._on_tts_start)
        self.bus.subscribe("TTS_DONE", self._on_tts_done)
        self.bus.subscribe("STEP_FAILED", self._on_failure)
        self.bus.subscribe("TASK_COMPLETED", self._on_task_completed)
        self.bus.subscribe("TASK_FAILED", self._on_failure)
        self.bus.subscribe("PROGRESS", self._on_progress)
        self.bus.subscribe("ESCALATION", self._on_escalation)
        self.bus.subscribe("CONFIRMATION_REQUIRED", self._on_confirmation_required)
        self.bus.subscribe("OVERLAY_UPDATE", self._on_overlay)
        self.bus.subscribe("USER_SPEECH", self._on_user_speech)
        asyncio.create_task(self._start_ws_server())

    async def stop(self):
        if self.ws_server is not None:
            try:
                self.ws_server.close()
                await self.ws_server.wait_closed()
            except Exception:
                pass
            self.ws_server = None

    async def _start_ws_server(self):
        try:
            self.ws_server = await websockets.serve(self._ws_handler, "localhost", 8765)
            print("DEBUG [UIAdapter]: WebSocket server running on ws://localhost:8765")
        except Exception as e:
            print(f"DEBUG [UIAdapter]: Failed to start WS server: {e}")

    async def _ws_handler(self, websocket):
        self.clients.add(websocket)
        try:
            await websocket.send(json.dumps(self.last_status))
            async for raw in websocket:
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if isinstance(msg, dict) and msg.get("action"):
                    await self._handle_ui_action(msg)
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            self.clients.discard(websocket)

    async def _handle_ui_action(self, msg: Dict[str, Any]) -> None:
        from jarvis2.core.event_bus import Event
        action = str(msg.get("action", "")).lower()
        if action in ("confirm_yes", "continue"):
            await self.bus.emit(Event(type="CONFIRMATION_RECEIVED", source="ui_adapter", priority=100, payload={"choice": "yes"}))
        elif action in ("confirm_no", "deny"):
            await self.bus.emit(Event(type="CONFIRMATION_RECEIVED", source="ui_adapter", priority=100, payload={"choice": "no"}))
        elif action in ("stop", "pause", "resume"):
            await self.bus.emit(Event(type="USER_INTERRUPT", source="ui_adapter", priority=100, payload={"command": action}))
        elif action == "command" and msg.get("text"):
            await self.bus.emit(Event(type="USER_SPEECH", source="ui_adapter", priority=60, payload={"text": str(msg["text"])}))

    async def _send_all(self, payload: Dict[str, Any]):
        if not self.clients:
            return
        message = json.dumps(payload)
        for client in list(self.clients):
            try:
                await client.send(message)
            except Exception:
                pass

    async def _broadcast(self, state: str):
        self.current_state = state
        self.last_status = {"state": state}
        await self._send_all({"state": state})

    async def _on_state_changed(self, event):
        state = event.payload.get("state")
        if state == "SESSION":
            await self._broadcast("LISTENING")
        elif state == "DORMANT":
            await self._broadcast("DORMANT")

    async def _on_goal_ready(self, event):
        await self._broadcast("THINKING")

    async def _on_plan_ready(self, event):
        await self._broadcast("THINKING")

    async def _on_tts_start(self, event):
        await self._broadcast("SPEAKING")
        message = event.payload.get("message")
        if message:
            await self._send_all({"chat": {"speaker": "jarvis", "text": message}})

    async def _on_tts_done(self, event):
        await self._broadcast("LISTENING")

    async def _on_task_completed(self, event):
        await self._broadcast("DORMANT")

    async def _on_failure(self, event):
        await self._broadcast("ERROR")

    async def _on_progress(self, event):
        await self._send_all({"progress": event.payload})

    async def _on_escalation(self, event):
        await self._send_all({"escalation": event.payload})

    async def _on_confirmation_required(self, event):
        await self._send_all({"confirmation": event.payload})

    async def _on_overlay(self, event):
        await self._send_all({"overlay": event.payload})

    async def _on_user_speech(self, event):
        text = event.payload.get("text")
        if text:
            await self._send_all({"chat": {"speaker": "user", "text": text}})
