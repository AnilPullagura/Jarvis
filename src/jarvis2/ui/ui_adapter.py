import os
import json
import asyncio
import websockets

class UIAdapter:
    """
    Bridge between Jarvis 2.0 EventBus and Web UI (Ultron).
    Starts a WebSocket server to push state changes to connected clients.
    """
    def __init__(self, event_bus, ui_components: dict = None):
        self.bus = event_bus
        self.clients = set()
        self.current_state = "DORMANT"
        self.ws_server = None

    def start(self):
        """Subscribe to core events and start WS server."""
        print("DEBUG [UIAdapter]: Connecting to EventBus and starting WS server...")
        
        # Subscribe to core events
        self.bus.subscribe("STATE_CHANGED", self._on_state_changed)
        self.bus.subscribe("PLAN_READY", self._on_plan_ready)
        self.bus.subscribe("TTS_START", self._on_tts_start)
        self.bus.subscribe("TTS_DONE", self._on_tts_done)
        self.bus.subscribe("STEP_FAILED", self._on_failure)
        self.bus.subscribe("SYSTEM_SHUTDOWN", self._on_system_shutdown)
        self.bus.subscribe("USER_SPEECH", self._on_user_speech)

        # We start the WebSocket server asynchronously
        asyncio.create_task(self._start_ws_server())

    async def _start_ws_server(self):
        try:
            self.ws_server = await websockets.serve(self._ws_handler, "localhost", 8765)
            print("DEBUG [UIAdapter]: WebSocket server running on ws://localhost:8765")
        except Exception as e:
            print(f"DEBUG [UIAdapter]: Failed to start WS server: {e}")

    async def _ws_handler(self, websocket):
        self.clients.add(websocket)
        try:
            # Send current state upon connection
            await websocket.send(json.dumps({"state": self.current_state}))
            async for message in websocket:
                pass # We don't process incoming messages yet
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            self.clients.remove(websocket)

    async def _broadcast(self, state: str):
        self.current_state = state
        if not self.clients:
            return
        
        message = json.dumps({"state": state})
        for client in list(self.clients):
            try:
                await client.send(message)
            except Exception:
                pass

    # --- Event Mappings ---

    async def _on_system_shutdown(self, event):
        print("DEBUG [UIAdapter]: Forcing process exit to prevent C-extension crashes...")
        os._exit(0)

    async def _on_state_changed(self, event):
        state = event.payload.get("state")
        if state == "SESSION":
            await self._broadcast("LISTENING")
        elif state == "DORMANT":
            await self._broadcast("DORMANT")

    async def _on_plan_ready(self, event):
        # Thinking state
        await self._broadcast("THINKING")

    async def _on_tts_start(self, event):
        # Speaking state
        await self._broadcast("SPEAKING")
        message = event.payload.get("message")
        if message:
            await self._broadcast_chat("jarvis", message)

    async def _on_tts_done(self, event):
        # Return to listening
        await self._broadcast("LISTENING")

    async def _on_failure(self, event):
        # Error state
        print("DEBUG [UIAdapter]: Core Failure observed by UI.")
        await self._broadcast("ERROR")

    async def _on_user_speech(self, event):
        text = event.payload.get("text")
        if text:
            await self._broadcast_chat("user", text)



    async def _broadcast_chat(self, speaker: str, text: str):
        if not self.clients:
            return
        message = json.dumps({"chat": {"speaker": speaker, "text": text}})
        for client in list(self.clients):
            try:
                await client.send(message)
            except Exception:
                pass
