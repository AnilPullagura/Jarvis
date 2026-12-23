"""Local Ollama LLM service with profiles, structured output, thinking-strip, and token guards."""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Tuple, Type

from pydantic import BaseModel, ValidationError

from jarvis2.cognition.context import estimate_tokens
from jarvis2.cognition.tool_schemas import (
    ValidatedToolCall,
    build_ollama_tools,
    validate_tool_call,
)
from jarvis2.config import load_config
from jarvis2.core.diagnostics import is_memory_low, log_diagnostic

_THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def strip_thinking(text: str) -> str:
    """Remove <think>...</think> blocks so reasoning tokens never reach TTS or memory."""
    if not text:
        return ""
    cleaned = _THINK_TAG_RE.sub("", text)
    # Handle unclosed trailing <think> tag if truncated
    if "<think>" in cleaned.lower():
        idx = cleaned.lower().find("<think>")
        cleaned = cleaned[:idx]
    return cleaned.strip()


def _extract_json_object(raw: str) -> Optional[Any]:
    if not raw:
        return None
    stripped = strip_thinking(raw)
    clean = re.sub(r"```(?:json)?\s*|\s*```", "", stripped, flags=re.IGNORECASE).strip()
    match = re.search(r"(\{.*\}|\[.*\])", clean, re.DOTALL)
    candidate = match.group(0) if match else clean
    candidate = re.sub(r",\s*([\}\]])", r"\1", candidate)
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        return None


class LLMService:
    """
    Asynchronous service for local Ollama chat, profiles, structured JSON-schema output,
    tool calling, streaming, and embeddings.
    Enforces single concurrent local generation and constant per-profile options (G17).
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
        self.model = model or llm_cfg.get("model", "qwen3.5:4b")
        self.context_tokens = int(llm_cfg.get("context_tokens", 8192))
        self.keep_alive = llm_cfg.get("keep_alive", "10m")
        self.temperature = float(llm_cfg.get("temperature", 0.1))
        self.timeout = float(llm_cfg.get("timeout_seconds", 90.0))
        self.prompt_budget_ratio = float(llm_cfg.get("prompt_budget_ratio", 0.85))
        self.allow_hosted = bool(llm_cfg.get("allow_hosted", False))
        self.profiles: Dict[str, Dict[str, Any]] = dict(llm_cfg.get("profiles", {}))
        self.fallback_profiles: Dict[str, Dict[str, Any]] = dict(llm_cfg.get("fallback_profiles", {}))
        self.min_available_memory_mb = float(
            cfg.get("agent", {}).get("min_available_memory_mb", 1536)
        )
        self.embedding_model = cfg.get("memory", {}).get("embedding_model", "nomic-embed-text")
        self.diagnostics_path = diagnostics_path
        self._client = client
        self._installed_models_cache: Optional[set[str]] = None
        self._resolved_cache: Dict[str, str] = {}
        self._last_prompt_eval_count: int = 0
        self._semaphore = asyncio.Semaphore(1)

    @property
    def last_prompt_eval_count(self) -> int:
        return self._last_prompt_eval_count

    def _get_client(self):
        if self._client is None:
            import ollama
            self._client = ollama.Client(host=self.host, timeout=self.timeout)
        return self._client

    def _list_installed_models(self) -> set[str]:
        if self._client is not None:
            return set()
        if self._installed_models_cache is not None:
            return self._installed_models_cache
        try:
            client = self._get_client()
            tags = client.list()
            data = tags.model_dump() if hasattr(tags, "model_dump") else dict(tags)
            names = {str(m.get("model") or m.get("name")) for m in data.get("models", []) if (m.get("model") or m.get("name"))}
            self._installed_models_cache = names
            return names
        except Exception:
            return set()

    def _match_installed(self, wanted: str, installed: set[str]) -> Optional[str]:
        if not installed:
            return None
        if wanted in installed:
            return wanted
        if ":" not in wanted and f"{wanted}:latest" in installed:
            return f"{wanted}:latest"
        base = wanted.split(":", 1)[0]
        if wanted.endswith(":3b") and f"{base}:latest" in installed:
            return f"{base}:latest"
        return None

    def get_profile(self, profile_name: Optional[str] = None) -> Dict[str, Any]:
        """Return effective constant options for a named profile with safe local fallback."""
        name = profile_name or "executor"
        base = dict(
            self.profiles.get(
                name,
                {
                    "model": self.model,
                    "num_ctx": self.context_tokens,
                    "num_predict": 512,
                    "temperature": self.temperature,
                    "keep_alive": self.keep_alive,
                    "think": False,
                },
            )
        )
        # RAM guard: degrade heavy planner/chat_deep profiles to executor/fallback when low RAM
        if name in ("planner", "chat_deep", "verifier") and is_memory_low(self.min_available_memory_mb):
            fb = self.fallback_profiles.get("executor") or self.profiles.get("executor")
            if fb:
                base = dict(fb)
        return base

    def _resolve_model_for_profile(self, profile_name: Optional[str] = None) -> str:
        name = profile_name or "executor"
        if name in self._resolved_cache:
            return self._resolved_cache[name]

        prof = self.get_profile(name)
        wanted = str(prof.get("model", self.model))
        if self._client is not None:
            return wanted

        installed = self._list_installed_models()
        matched = self._match_installed(wanted, installed)
        if matched:
            self._resolved_cache[name] = matched
            return matched

        # Try configured fallback profile
        fb = self.fallback_profiles.get(name) or self.fallback_profiles.get("executor")
        if fb:
            fb_match = self._match_installed(str(fb.get("model", "")), installed)
            if fb_match:
                self._resolved_cache[name] = fb_match
                return fb_match

        # Fall back to any installed local chat model (never embed/vision unless vision profile)
        if name != "vision" and installed:
            for candidate in ("llama3.2:latest", "qwen3.5:4b", "qwen3:4b-instruct", "qwen3:8b"):
                if candidate in installed:
                    self._resolved_cache[name] = candidate
                    return candidate
            for candidate in sorted(installed):
                if "embed" not in candidate and "moondream" not in candidate:
                    self._resolved_cache[name] = candidate
                    return candidate

        return wanted

    def _build_options_for_profile(
        self,
        profile_name: Optional[str] = None,
        *,
        temperature: Optional[float] = None,
        num_predict: Optional[int] = None,
    ) -> Dict[str, Any]:
        prof = self.get_profile(profile_name)
        opts: Dict[str, Any] = {
            "temperature": float(prof.get("temperature", self.temperature)) if temperature is None else float(temperature),
            "num_ctx": int(prof.get("num_ctx", self.context_tokens)),
        }
        np_val = num_predict if num_predict is not None else prof.get("num_predict")
        if np_val is not None and int(np_val) > 0:
            opts["num_predict"] = int(np_val)
        return opts

    def _check_prompt_budget(self, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]], num_ctx: int) -> int:
        total_chars = sum(len(str(m.get("content", ""))) for m in messages)
        if tools:
            total_chars += len(json.dumps(tools, ensure_ascii=False, separators=(",", ":")))
        est = max(1, int((total_chars + 2) / 3.5))
        limit = int(num_ctx * self.prompt_budget_ratio)
        if est > limit:
            raise ValueError(f"Prompt budget exceeded: ~{est} tokens > {limit} ({int(self.prompt_budget_ratio*100)}% of num_ctx={num_ctx}).")
        return est

    def _log_latency(
        self,
        action: str,
        start_time: float,
        outcome: str,
        error: Optional[str] = None,
        extra: Optional[Dict[str, Any]] = None,
    ) -> None:
        duration_ms = (time.perf_counter() - start_time) * 1000.0
        payload: Dict[str, Any] = {"model": self.model}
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
        profile: str = "executor",
        tools: Optional[List[Dict[str, Any]]] = None,
        response_format: Optional[Any] = None,
        temperature: Optional[float] = None,
        num_predict: Optional[int] = None,
        retries: int = 2,
    ) -> Dict[str, Any]:
        """Call Ollama chat API with profile options, budget guard, semaphore, and retries."""
        prof = self.get_profile(profile)
        model_name = self._resolve_model_for_profile(profile)
        opts = self._build_options_for_profile(profile, temperature=temperature, num_predict=num_predict)
        est_tokens = self._check_prompt_budget(messages, tools, int(opts["num_ctx"]))

        loop = asyncio.get_running_loop()
        client = self._get_client()
        kwargs: Dict[str, Any] = {
            "model": model_name,
            "messages": messages,
            "stream": False,
            "keep_alive": prof.get("keep_alive", self.keep_alive),
            "options": opts,
        }
        if tools:
            kwargs["tools"] = tools
        if response_format is not None:
            kwargs["format"] = response_format
        # Pass think flag only when explicitly configured on Qwen3/3.5-style models
        if "think" in prof and any(tag in model_name.lower() for tag in ("qwen3", "bonsai", "mimo", "ornith", "lfm3")):
            kwargs["think"] = bool(prof["think"])

        last_error: Optional[Exception] = None
        async with self._semaphore:
            for attempt in range(max(1, retries + 1)):
                t0 = time.perf_counter()
                try:
                    response = await asyncio.wait_for(
                        loop.run_in_executor(None, lambda: client.chat(**kwargs)),
                        timeout=self.timeout,
                    )
                    data = response.model_dump() if hasattr(response, "model_dump") else dict(response)
                    tokens_in = int(data.get("prompt_eval_count") or est_tokens)
                    tokens_out = int(data.get("eval_count") or 0)
                    self._last_prompt_eval_count = tokens_in
                    self._log_latency(
                        "chat",
                        t0,
                        "ok",
                        extra={
                            "llm_profile": profile,
                            "model": model_name,
                            "tokens_in": tokens_in,
                            "tokens_out": tokens_out,
                            "load_duration_ns": data.get("load_duration"),
                            "attempt": attempt + 1,
                        },
                    )
                    return data
                except Exception as e:
                    last_error = e
                    self._log_latency(
                        "chat",
                        t0,
                        "error",
                        error=str(e),
                        extra={"llm_profile": profile, "model": model_name, "attempt": attempt + 1},
                    )
                    if attempt < retries:
                        await asyncio.sleep(min(1.0 * (attempt + 1), 2.0))

        if self.bus:
            from jarvis2.core.event_bus import Event
            await self.bus.emit(
                Event(
                    type="LLM_TIMEOUT",
                    source="llm_service",
                    payload={"error": str(last_error), "profile": profile},
                    priority=100,
                )
            )
        raise RuntimeError(f"Ollama chat failed after retries: {last_error}")

    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        profile: str = "executor",
        retries: int = 2,
        num_predict: Optional[int] = None,
    ) -> str:
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        try:
            response = await self.chat(messages, profile=profile, retries=retries, num_predict=num_predict)
            msg = response.get("message") or {}
            return strip_thinking(str(msg.get("content", "")))
        except Exception as e:
            print(f"ERROR [LLMService]: {e}")
            return f"Error: {e}"

    async def generate_structured(
        self,
        schema: Type[BaseModel],
        system_prompt: str,
        user_prompt: str,
        *,
        profile: str = "planner",
        retries: int = 1,
    ) -> Tuple[Optional[BaseModel], Optional[str]]:
        """Request JSON conforming to a Pydantic schema via Ollama `format`."""
        json_schema = schema.model_json_schema()
        messages = [
            {"role": "system", "content": system_prompt + "\nReturn ONLY valid JSON matching the schema."},
            {"role": "user", "content": user_prompt},
        ]
        last_err: Optional[str] = None
        for attempt in range(retries + 1):
            try:
                response = await self.chat(messages, profile=profile, response_format=json_schema, retries=1)
                raw = strip_thinking(str((response.get("message") or {}).get("content", "")))
            except Exception as e:
                return None, f"Structured LLM call failed: {e}"

            parsed = _extract_json_object(raw)
            if parsed is None:
                last_err = "Response was not valid JSON."
            else:
                try:
                    return schema.model_validate(parsed), None
                except ValidationError as exc:
                    last_err = str(exc.errors())

            if attempt < retries:
                messages.append({"role": "assistant", "content": raw})
                messages.append({"role": "user", "content": f"Validation error: {last_err}\nFix and output ONLY valid JSON."})

        return None, last_err or "Structured validation failed."

    async def stream_chat(
        self,
        system_prompt: str,
        user_prompt: str,
        history: Optional[List[Dict[str, str]]] = None,
        *,
        profile: str = "chat",
    ) -> AsyncIterator[str]:
        """Stream conversational text chunks, stripping <think> blocks in real time."""
        prof = self.get_profile(profile)
        model_name = self._resolve_model_for_profile(profile)
        opts = self._build_options_for_profile(profile)

        messages: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        if history:
            messages.extend(history[-6:])
        messages.append({"role": "user", "content": user_prompt})

        client = self._get_client()
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Optional[str]] = asyncio.Queue()

        def _producer():
            t0 = time.perf_counter()
            in_think = False
            try:
                stream = client.chat(
                    model=model_name,
                    messages=messages,
                    stream=True,
                    keep_alive=prof.get("keep_alive", self.keep_alive),
                    options=opts,
                )
                for chunk in stream:
                    data = chunk.model_dump() if hasattr(chunk, "model_dump") else dict(chunk)
                    text = (data.get("message") or {}).get("content", "")
                    if not text:
                        continue
                    # Strip <think>...</think> across streaming chunk boundaries
                    out = ""
                    buf = text
                    while buf:
                        if in_think:
                            end = buf.lower().find("</think>")
                            if end == -1:
                                buf = ""
                            else:
                                buf = buf[end + 8 :]
                                in_think = False
                        else:
                            start = buf.lower().find("<think>")
                            if start == -1:
                                out += buf
                                buf = ""
                            else:
                                out += buf[:start]
                                buf = buf[start + 7 :]
                                in_think = True
                    if out:
                        loop.call_soon_threadsafe(queue.put_nowait, out)
                self._log_latency("stream_chat", t0, "ok", extra={"llm_profile": profile, "model": model_name})
            except Exception as e:
                self._log_latency("stream_chat", t0, "error", error=str(e), extra={"llm_profile": profile, "model": model_name})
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
        *,
        profile: str = "executor",
    ) -> Any:
        prompt = system_prompt + "\nOutput ONLY raw JSON. No conversational text. No markdown fences."
        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": user_prompt},
        ]
        for attempt in range(2):
            try:
                response = await self.chat(messages, profile=profile, temperature=0.1, retries=1)
                raw = strip_thinking(str((response.get("message") or {}).get("content", "")))
            except Exception as e:
                print(f"ERROR [LLMService]: JSON generation failed: {e}")
                return {}

            data = _extract_json_object(raw)
            if data is not None and (validator is None or validator(data)):
                return data

            if attempt == 0:
                messages.append({"role": "assistant", "content": raw})
                messages.append({"role": "user", "content": "Not valid JSON matching format. Reply with ONLY valid JSON."})
        return {}

    async def select_tool(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        profile: str = "executor",
        allowed_tools: Optional[List[str]] = None,
        context_messages: Optional[List[Dict[str, Any]]] = None,
        hide_volatile_ids: bool = False,
    ) -> Tuple[Optional[ValidatedToolCall], Optional[str]]:
        """
        Ask local model for ONE validated tool call.
        Uses compact schemas, optional volatile-id hiding (G14), coercion, and 1 repair retry.
        """
        tools = build_ollama_tools(allowed_tools, compact=True, hide_volatile_ids=hide_volatile_ids)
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
                response = await self.chat(messages, profile=profile, tools=tools, temperature=0.1, retries=1)
            except Exception as e:
                return None, f"LLM call failed: {e}"

            msg = response.get("message") or {}
            proposed: Optional[Dict[str, Any]] = None

            tool_calls = msg.get("tool_calls") or []
            if tool_calls:
                fn = (tool_calls[0] or {}).get("function") or {}
                name = fn.get("name")
                args = fn.get("arguments", {})
                if isinstance(args, str):
                    args = _extract_json_object(args) or {}
                proposed = {"tool": name, "arguments": args}
            else:
                content = strip_thinking(str(msg.get("content", "")))
                parsed = _extract_json_object(content)
                if isinstance(parsed, dict):
                    if "tool" in parsed:
                        proposed = parsed
                    elif "name" in parsed and "arguments" in parsed:
                        proposed = {"tool": parsed["name"], "arguments": parsed["arguments"]}

            if proposed is None:
                last_err = "Model did not return a valid tool call object."
            elif allowed_tools is not None and proposed.get("tool") not in allowed_tools:
                last_err = f"Tool '{proposed.get('tool')}' is not allowed. Allowed: {allowed_tools}."
            else:
                validated, err = validate_tool_call(proposed, allow_coercion=True)
                if validated is not None:
                    return validated, None
                last_err = err

            if attempt == 0:
                raw_reply = json.dumps(proposed) if proposed else strip_thinking(str(msg.get("content", "")))
                messages.append({"role": "assistant", "content": raw_reply})
                messages.append(
                    {
                        "role": "user",
                        "content": f"Validation error: {last_err}\nFix and call ONE valid tool.",
                    }
                )

        return None, last_err or "Invalid tool call."

    async def embed(self, text: str, model: Optional[str] = None) -> List[float]:
        embed_model = model or self.embedding_model
        client = self._get_client()
        loop = asyncio.get_running_loop()
        t0 = time.perf_counter()
        try:
            if hasattr(client, "embed"):
                res = await loop.run_in_executor(None, lambda: client.embed(model=embed_model, input=text))
                data = res.model_dump() if hasattr(res, "model_dump") else dict(res)
                embeddings = data.get("embeddings") or []
                vec = embeddings[0] if embeddings else []
            else:
                res = await loop.run_in_executor(None, lambda: client.embeddings(model=embed_model, prompt=text))
                data = res.model_dump() if hasattr(res, "model_dump") else dict(res)
                vec = data.get("embedding") or []
            self._log_latency("embed", t0, "ok", extra={"embed_model": embed_model})
            return [float(x) for x in vec]
        except Exception as e:
            self._log_latency("embed", t0, "error", error=str(e), extra={"embed_model": embed_model})
            raise
