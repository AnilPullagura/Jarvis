"""On-demand VisionWorker with 1.5 GB available RAM guard and auto-unload."""

from __future__ import annotations

import asyncio
import base64
import os
import tempfile
from typing import Any, Dict, Optional

import mss
import ollama

from jarvis2.config import load_config
from jarvis2.core.cancel_token import CancelToken, token as global_token
from jarvis2.core.diagnostics import get_available_memory_mb, is_memory_low
from jarvis2.workers.base_worker import BaseWorker, WorkerResult


class VisionWorker(BaseWorker):
    """
    Captures the screen and queries local moondream on demand only.
    Refuses to load when available RAM falls below 1.5 GB, and unloads afterward.
    """

    def __init__(self, event_bus, config: Optional[Dict[str, Any]] = None):
        super().__init__(event_bus)
        cfg = config if config is not None else load_config()
        v_cfg = cfg.get("vision", {})
        self.vision_model = v_cfg.get("model", "moondream")
        self.min_available_memory_mb = float(v_cfg.get("min_available_memory_mb", 1536))
        self.ollama_host = cfg.get("llm", {}).get("host", "http://127.0.0.1:11434")
        self.bus.subscribe("EXECUTE_STEP", self._on_execute_step)

    async def validate(self, params: Dict[str, Any]) -> bool:
        action = str(params.get("action", "")).lower()
        return action in ("analyze_screen", "find_error", "locate")

    def _capture_screen_base64(self) -> str:
        fd, screenshot_path = tempfile.mkstemp(prefix="jarvis_vision_", suffix=".png")
        os.close(fd)
        try:
            with mss.mss() as sct:
                sct.shot(mon=1, output=screenshot_path)
            with open(screenshot_path, "rb") as img_file:
                return base64.b64encode(img_file.read()).decode("utf-8")
        except Exception as e:
            print(f"ERROR [VisionWorker]: Failed to capture screen: {e}")
            return ""
        finally:
            try:
                if os.path.exists(screenshot_path):
                    os.remove(screenshot_path)
            except Exception:
                pass

    async def execute(
        self,
        params: Dict[str, Any],
        cancel_token: Optional[CancelToken] = None,
    ) -> WorkerResult:
        ct = cancel_token or global_token
        if ct.is_cancelled():
            return WorkerResult(success=False, error="Task cancelled by user.")

        avail_mb = get_available_memory_mb()
        if is_memory_low(self.min_available_memory_mb):
            msg = (
                f"Skipping vision model load because available memory is low "
                f"({avail_mb:.0f} MB < {self.min_available_memory_mb:.0f} MB)."
            )
            await self.bus.emit(self._create_event("SPEAK", payload={"message": "Memory is too low to load the vision model right now."}))
            return WorkerResult(success=False, error=msg, recoverable=True)

        action = str(params.get("action", "analyze_screen")).lower()
        if action == "locate":
            return await self._locate_on_screen(str(params.get("query", "")))

        query = params.get("query", "Describe what is on this screen and identify any errors concisely.")
        await self.bus.emit(self._create_event("TASK_STARTED", payload={"action": "Analyzing your screen now."}))

        base64_image = self._capture_screen_base64()
        if not base64_image:
            await self.bus.emit(self._create_event("SPEAK", payload={"message": "I was unable to capture your screen."}))
            return WorkerResult(success=False, error="Screen capture failed.")

        try:
            loop = asyncio.get_running_loop()
            client = ollama.Client(host=self.ollama_host, timeout=60.0)

            def _ask_ollama():
                # keep_alive=0 unloads moondream immediately after answering to free shared RAM
                return client.chat(
                    model=self.vision_model,
                    messages=[
                        {
                            "role": "user",
                            "content": f"Answer concisely based only on the image: {query}",
                            "images": [base64_image],
                        }
                    ],
                    keep_alive=0,
                )

            response = await loop.run_in_executor(None, _ask_ollama)
            data = response.model_dump() if hasattr(response, "model_dump") else dict(response)
            answer = (data.get("message") or {}).get("content", "I couldn't analyze the image clearly.")
            await self.bus.emit(self._create_event("SPEAK", payload={"message": answer}))
            return WorkerResult(success=True, data={"vision_analysis": answer})
        except Exception as e:
            print(f"ERROR [VisionWorker]: Vision analysis failed: {e}")
            await self.bus.emit(self._create_event("SPEAK", payload={"message": "My local vision model encountered an error."}))
            return WorkerResult(success=False, error=str(e))

    async def _locate_on_screen(self, query: str) -> WorkerResult:
        """Tier-3 grounding (A9/C3): ask local vision model for a JSON bbox {x,y,width,height}."""
        if not query.strip():
            return WorkerResult(success=False, error="Missing locate query.", recoverable=False)
        b64 = self._capture_screen_base64()
        if not b64:
            return WorkerResult(success=False, error="Screen capture failed.")
        try:
            loop = asyncio.get_running_loop()
            client = ollama.Client(host=self.ollama_host, timeout=60.0)
            prompt = (
                f"Locate '{query}' in this screenshot. Return ONLY JSON: "
                '{"x": <int>, "y": <int>, "width": <int>, "height": <int>, "confidence": <0..1>}.'
            )
            resp = await loop.run_in_executor(
                None,
                lambda: client.chat(
                    model=self.vision_model,
                    messages=[{"role": "user", "content": prompt, "images": [b64]}],
                    keep_alive=0,
                ),
            )
            data = resp.model_dump() if hasattr(resp, "model_dump") else dict(resp)
            raw = str((data.get("message") or {}).get("content", ""))
            import json, re
            match = re.search(r"\{.*?\}", raw, re.DOTALL)
            if not match:
                return WorkerResult(success=False, error=f"Could not parse bbox from vision response: {raw[:120]}")
            bbox = json.loads(match.group(0))
            x = int(bbox.get("x", 0))
            y = int(bbox.get("y", 0))
            w = max(1, int(bbox.get("width", 1)))
            h = max(1, int(bbox.get("height", 1)))
            conf = float(bbox.get("confidence", 0.5))
            return WorkerResult(success=True, data={"x": x + w // 2, "y": y + h // 2, "bbox": [x, y, w, h], "confidence": conf})
        except Exception as e:
            return WorkerResult(success=False, error=f"vision_locate failed: {e}")

    async def _on_execute_step(self, event):
        worker_name = event.payload.get("worker")
        if worker_name != "VisionWorker":
            return

        params = event.payload.get("params", {})
        if not await self.validate(params):
            await self.bus.emit(
                self._create_event(
                    "STEP_RESULT",
                    payload={
                        "task_id": event.payload["task_id"],
                        "step_id": event.payload["step_id"],
                        "success": False,
                        "error": "Invalid vision parameters.",
                        "recoverable": False,
                    },
                    priority=100,
                    correlation_id=event.correlation_id,
                )
            )
            return

        result = await self.execute(params)
        await self.bus.emit(
            self._create_event(
                "STEP_RESULT",
                payload={
                    "task_id": event.payload["task_id"],
                    "step_id": event.payload["step_id"],
                    "success": result.success,
                    "data": result.data,
                    "error": result.error,
                    "recoverable": result.recoverable,
                },
                priority=80,
                correlation_id=event.correlation_id,
            )
        )

    def _create_event(self, event_type, payload=None, priority=80, correlation_id=""):
        from jarvis2.core.event_bus import Event
        return Event(
            type=event_type,
            source="vision_worker",
            payload=payload or {},
            priority=priority,
            correlation_id=correlation_id,
        )
