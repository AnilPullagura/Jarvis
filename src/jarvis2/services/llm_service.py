"""Local Ollama LLM service with tool calling, streaming, and latency diagnostics."""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Tuple

from jarvis2.cognition.tool_schemas import (
    ValidatedToolCall,
    build_ollama_tools,
    validate_tool_call,
)
from jarvis2.config import load_config
from jarvis2.core.diagnostics import is_memory_low, log_diagnostic


def _extract_json_object(raw: str) -> Optional[Any]:
    if not raw:
        return None
    clean = re.sub(r"```(?:json)?\s*|\s*```", "", raw, flags=re.IGNORECASE).strip()
    match = re.search(r"(\{.*\}|\[.*\])", clean, re.DOTALL)
    candidate = match.group(0) if match else clean
    candidate = re.sub(r",\s*([\}\]])", r"\1", candidate)
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        return None


class LLMService:
    """
    Asynchronous service for local Ollama chat, tool calling, streaming, and embeddings.
    Enforces single concurrent local generation without any artificial 20-second delay.
    """

    def __init__(
        self,
        event_bus=None,
        model: Optional[str] = None,
        host: Optional[str] = None,
        config: Optional[Dict[str, Any]] = None,
        client: Any = None,
        diagnostics_path: Optional[str] = None,
    ):
        cfg = config if config is not None else load_config()
        llm_cfg = cfg.get("llm", {})
        self.bus = event_bus
        self.host = (host or llm_cfg.get("host", "http://127.0.0.1:11434")).rstrip("/")
        self.model = model or llm_cfg.get("model", "llama3.2:3b")
        self.context_tokens = int(llm_cfg.get("context_tokens", 4096))
        self.keep_alive = llm_cfg.get("keep_alive", "10m")
        self.temperature = float(llm_cfg.get("temperature", 0.1))
        self.timeout = float(llm_cfg.get("timeout_seconds", 60.0))
        self.min_available_memory_mb = float(
            cfg.get("agent", {}).get("min_available_memory_mb", 1536)
        )
        self.embedding_model = cfg.get("memory", {}).get("embedding_model", "nomic-embed-text")
        self.diagnostics_path = diagnostics_path
        self._client = client
        self._resolved_model: Optional[str] = None
        self._semaphore = asyncio.Semaphore(1)

    def _get_client(self):
        if self._client is None:
            import ollama
            self._client = ollama.Client(host=self.host, timeout=self.timeout)
        return self._client

    def _build_options(self, temperature: Optional[float] = None, num_predict: Optional[int] = None) -> Dict[str, Any]:
        ctx = self.context_tokens
        if is_memory_low(self.min_available_memory_mb):
            ctx = min(ctx, 2048)
        opts: Dict[str, Any] = {
            "temperature": self.temperature if temperature is None else temperature,
            "num_ctx": ctx,
        }
        if num_predict is not None:
            opts["num_predict"] = num_predict
        return opts

    def _resolve_model_name(self) -> str:
        """Resolve configured model tag (e.g. llama3.2:3b -> llama3.2:latest if only latest exists)."""
        if self._resolved_model:
            return self._resolved_model
        if self._client is None and self.model.endswith(":3b"):
            try:
                client = self._get_client()
                tags = client.list()
                data = tags.model_dump() if hasattr(tags, "model_dump") else dict(tags)
                names = {m.get("model") or m.get("name") for m in data.get("models", [])}
                if self.model not in names:
                    base = self.model.split(":", 1)[0]
                    if f"{base}:latest" in names:
                        self._resolved_model = f"{base}:latest"
                        return self._resolved_model
            except Exception:
                pass
        self._resolved_model = self.model
        return self._resolved_model

    def _log_latency(
        self,
        action: str,
        start_time: float,
        outcome: str,
        error: Optional[str] = None,
        extra: Optional[Dict[str, Any]] = None,
    ) -> None:
        duration_ms = (time.perf_counter() - start_time) * 1000.0
        payload = {"model": self.model}
        if extra:
            payload.update(extra)
        log_diagnostic(
            "llm_call",
            action=action,
            duration_ms=duration_ms,
            outcome=outcome,
            error=error,
            payload=payload,
            log_path=self.diagnostics_path,
        )

    async def chat(
        self,
        messages: List[Dict[str, Any]],
        *,
        tools: Optional[List[Dict[str, Any]]] = None,
        temperature: Optional[float] = None,
        num_predict: Optional[int] = None,
        retries: int = 2,
    ) -> Dict[str, Any]:
        """Call Ollama chat API with semaphore serialization and bounded transient retries."""
        loop = asyncio.get_running_loop()
        client = self._get_client()
        kwargs: Dict[str, Any] = {
            "model": self._resolve_model_name(),
            "messages": messages,
            "stream": False,
            "keep_alive": self.keep_alive,
            "options": self._build_options(temperature=temperature, num_predict=num_predict),
        }
        if tools:
            kwargs["tools"] = tools

        last_error: Optional[Exception] = None
        async with self._semaphore:
            for attempt in range(max(1, retries + 1)):
                t0 = time.perf_counter()
                try:
                    response = await asyncio.wait_for(
                        loop.run_in_executor(None, lambda: client.chat(**kwargs)),
                        timeout=self.timeout,
                    )
                    self._log_latency("chat", t0, "ok", extra={"attempt": attempt + 1})
                    if hasattr(response, "model_dump"):
                        return response.model_dump()
                    return dict(response)
                except Exception as e:
                    last_error = e
                    self._log_latency("chat", t0, "error", error=str(e), extra={"attempt": attempt + 1})
                    if attempt < retries:
                        await asyncio.sleep(min(1.0 * (attempt + 1), 2.0))

        if self.bus:
            from jarvis2.core.event_bus import Event
            await self.bus.emit(
                Event(
                    type="LLM_TIMEOUT",
                    source="llm_service",
                    payload={"error": str(last_error)},
                    priority=100,
                )
            )
        raise RuntimeError(f"Ollama chat failed after retries: {last_error}")

    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        retries: int = 2,
        num_predict: Optional[int] = None,
    ) -> str:
        """Generate a text response using local Ollama chat API (no 20s rate limit)."""
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        try:
            response = await self.chat(messages, retries=retries, num_predict=num_predict)
            msg = response.get("message") or {}
            return str(msg.get("content", "")).strip()
        except Exception as e:
            print(f"ERROR [LLMService]: {e}")
            return f"Error: {e}"

    async def stream_chat(
        self,
        system_prompt: str,
        user_prompt: str,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> AsyncIterator[str]:
        """Stream conversational text chunks from local Ollama for low-latency TTS."""
        messages: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        if history:
            messages.extend(history[-6:])
        messages.append({"role": "user", "content": user_prompt})

        client = self._get_client()
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Optional[str]] = asyncio.Queue()

        def _producer():
            t0 = time.perf_counter()
            try:
                stream = client.chat(
                    model=self._resolve_model_name(),
                    messages=messages,
                    stream=True,
                    keep_alive=self.keep_alive,
                    options=self._build_options(temperature=0.3, num_predict=256),
                )
                for chunk in stream:
                    data = chunk.model_dump() if hasattr(chunk, "model_dump") else dict(chunk)
                    text = (data.get("message") or {}).get("content", "")
                    if text:
                        loop.call_soon_threadsafe(queue.put_nowait, text)
                self._log_latency("stream_chat", t0, "ok")
            except Exception as e:
                self._log_latency("stream_chat", t0, "error", error=str(e))
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, None)

        async with self._semaphore:
            producer_task = loop.run_in_executor(None, _producer)
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield item
            await producer_task

    async def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        validator: Optional[Callable[[Any], bool]] = None,
    ) -> Any:
        """Request raw JSON, extract it cleanly, and retry once on invalid JSON/schema."""
        prompt = system_prompt + "\nOutput ONLY raw JSON. No conversational text. No markdown fences."
        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": user_prompt},
        ]
        for attempt in range(2):
            try:
                response = await self.chat(messages, temperature=0.1, retries=1)
                raw = str((response.get("message") or {}).get("content", "")).strip()
            except Exception as e:
                print(f"ERROR [LLMService]: JSON generation failed: {e}")
                return {}

            data = _extract_json_object(raw)
            if data is not None and (validator is None or validator(data)):
                return data

            if attempt == 0:
                messages.append({"role": "assistant", "content": raw})
                messages.append(
                    {
                        "role": "user",
                        "content": "That response was not valid JSON matching the required format. Reply with ONLY valid JSON.",
                    }
                )
        return {}

    async def select_tool(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        allowed_tools: Optional[List[str]] = None,
        context_messages: Optional[List[Dict[str, Any]]] = None,
    ) -> Tuple[Optional[ValidatedToolCall], Optional[str]]:
        """
        Ask the local model for exactly one validated tool call.
        Supports both native Ollama `tool_calls` and JSON `{"tool": ..., "arguments": {...}}`.
        Retries once with the validation error if invalid. Never executes a guessed action.
        """
        tools = build_ollama_tools(allowed_tools)
        tool_instruction = (
            f"{system_prompt}\n"
            "Call exactly ONE of the provided tools with its required arguments."
        )
        messages: List[Dict[str, Any]] = [{"role": "system", "content": tool_instruction}]
        if context_messages:
            messages.extend(context_messages[-8:])
        messages.append({"role": "user", "content": user_prompt})

        last_err: Optional[str] = None
        for attempt in range(2):
            try:
                response = await self.chat(messages, tools=tools, temperature=0.1, retries=1)
            except Exception as e:
                return None, f"LLM call failed: {e}"

            msg = response.get("message") or {}
            proposed: Optional[Dict[str, Any]] = None

            # 1. Native Ollama tool_calls
            tool_calls = msg.get("tool_calls") or []
            if tool_calls:
                fn = (tool_calls[0] or {}).get("function") or {}
                name = fn.get("name")
                args = fn.get("arguments", {})
                if isinstance(args, str):
                    args = _extract_json_object(args) or {}
                proposed = {"tool": name, "arguments": args}
            else:
                # 2. JSON fallback in message content
                content = str(msg.get("content", "")).strip()
                parsed = _extract_json_object(content)
                if isinstance(parsed, dict):
                    if "tool" in parsed:
                        proposed = parsed
                    elif "name" in parsed and "arguments" in parsed:
                        proposed = {"tool": parsed["name"], "arguments": parsed["arguments"]}

            if proposed is None:
                last_err = "Model did not return a valid tool call object."
            elif allowed_tools is not None and proposed.get("tool") not in allowed_tools:
                last_err = f"Tool '{proposed.get('tool')}' is not allowed for this request. Allowed: {allowed_tools}."
            else:
                validated, err = validate_tool_call(proposed)
                if validated is not None:
                    return validated, None
                last_err = err

            if attempt == 0:
                raw_reply = json.dumps(proposed) if proposed else str(msg.get("content", ""))
                messages.append({"role": "assistant", "content": raw_reply})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"Validation error: {last_err}\n"
                            "Fix the tool name and arguments and reply with ONE valid tool call."
                        ),
                    }
                )

        return None, last_err or "Invalid tool call."

    async def embed(self, text: str, model: Optional[str] = None) -> List[float]:
        """Generate a local embedding vector using Ollama (default: nomic-embed-text)."""
        embed_model = model or self.embedding_model
        client = self._get_client()
        loop = asyncio.get_running_loop()
        t0 = time.perf_counter()
        try:
            if hasattr(client, "embed"):
                res = await loop.run_in_executor(
                    None, lambda: client.embed(model=embed_model, input=text)
                )
                data = res.model_dump() if hasattr(res, "model_dump") else dict(res)
                embeddings = data.get("embeddings") or []
                vec = embeddings[0] if embeddings else []
            else:
                res = await loop.run_in_executor(
                    None, lambda: client.embeddings(model=embed_model, prompt=text)
                )
                data = res.model_dump() if hasattr(res, "model_dump") else dict(res)
                vec = data.get("embedding") or []
            self._log_latency("embed", t0, "ok", extra={"embed_model": embed_model})
            return [float(x) for x in vec]
        except Exception as e:
            self._log_latency("embed", t0, "error", error=str(e), extra={"embed_model": embed_model})
            raise
