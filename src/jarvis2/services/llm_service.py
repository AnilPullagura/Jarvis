"""Local Ollama LLM service with profiles, separate deadlines (B1), typed outcomes (B2),
prefill-abortable httpx streaming (B4), heartbeats (B5), D5/D6 raw logging, and gated remote stub (Part C)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Dict, List, Literal, Optional, Tuple, Type

import httpx
from pydantic import BaseModel, ValidationError

from jarvis2.cognition.context import estimate_tokens
from jarvis2.cognition.tool_schemas import (
    ValidatedToolCall,
    build_ollama_tools,
    validate_tool_call,
)
from jarvis2.config import load_config, resolve_path
from jarvis2.core.diagnostics import is_memory_low, log_diagnostic, redact_sensitive

_THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_LLM_CALLS_LOCK = threading.Lock()
_DEFAULT_LLM_CALLS_PATH = resolve_path("logs/llm_calls.jsonl")
_DEFAULT_PROMPTS_DIR = resolve_path("logs/prompts")

LLMOutcome = Literal["ok", "LLM_SLOW", "LLM_UNAVAILABLE", "INVALID_OUTPUT", "error"]
TimeoutPhase = Optional[Literal["first_token", "idle", "total"]]


@dataclass
class SelectToolResult:
    validated: Optional[ValidatedToolCall]
    error: Optional[str]
    outcome: LLMOutcome
    timeout_phase: TimeoutPhase = None
    call_id: str = ""
    raw_reply: str = ""
    prompt_tokens: int = 0
    tools_sent: List[str] = None  # type: ignore[assignment]

    def __post_init__(self):
        if self.tools_sent is None:
            self.tools_sent = []


class LLMCallError(RuntimeError):
    """Typed LLM failure carrying outcome (B2) and timeout phase (B1)."""

    def __init__(
        self,
        message: str,
        *,
        outcome: LLMOutcome = "error",
        timeout_phase: TimeoutPhase = None,
        call_id: str = "",
    ):
        super().__init__(message)
        self.outcome = outcome
        self.timeout_phase = timeout_phase
        self.call_id = call_id


class OpenAICompatBackend:
    """
    Optional self-hosted OpenAI-compatible backend (Part C1/C2/C3).
    Strictly disabled unless config sets llm.remote.enabled=true AND trust='self_hosted'.
    Includes health probe and 3-failure circuit breaker with 30s half-open cooldown.
    """

    def __init__(self, remote_cfg: Dict[str, Any]):
        self.enabled = bool(remote_cfg.get("enabled", False))
        self.endpoint = str(remote_cfg.get("endpoint", "")).rstrip("/")
        self.trust = str(remote_cfg.get("trust", ""))
        self.api_key_env = str(remote_cfg.get("api_key_env", "JARVIS_REMOTE_KEY"))
        self.daily_cost_cap_usd = float(remote_cfg.get("daily_cost_cap_usd", 3.0))
        self.cost_per_1k_prompt = float(remote_cfg.get("cost_per_1k_prompt_usd", 0.0))
        self.cost_per_1k_completion = float(remote_cfg.get("cost_per_1k_completion_usd", 0.0))
        self._failures = 0
        self._circuit_open_until = 0.0
        self._daily_cost_usd = 0.0
        self._daily_date = time.strftime("%Y-%m-%d")

    def is_configured(self) -> bool:
        return self.enabled and self.trust == "self_hosted" and bool(self.endpoint)

    def can_route(self) -> bool:
        if not self.is_configured():
            return False
        today = time.strftime("%Y-%m-%d")
        if today != self._daily_date:
            self._daily_date = today
            self._daily_cost_usd = 0.0
        if self.daily_cost_cap_usd > 0 and self._daily_cost_usd >= self.daily_cost_cap_usd:
            return False
        if time.time() < self._circuit_open_until:
            return False
        return True

    def record_success(self, prompt_tokens: int = 0, completion_tokens: int = 0) -> None:
        self._failures = 0
        self._circuit_open_until = 0.0
        self._daily_cost_usd += (
            (prompt_tokens / 1000.0) * self.cost_per_1k_prompt
            + (completion_tokens / 1000.0) * self.cost_per_1k_completion
        )

    def record_failure(self) -> None:
        self._failures += 1
        if self._failures >= 3:
            self._circuit_open_until = time.time() + 30.0

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        key = os.environ.get(self.api_key_env, "")
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    async def health_check(self, timeout_s: float = 3.0) -> bool:
        if not self.is_configured():
            return False
        try:
            async with httpx.AsyncClient(timeout=timeout_s) as client:
                resp = await client.get(f"{self.endpoint}/models", headers=self._headers())
                return resp.status_code == 200
        except Exception:
            return False


def strip_thinking(text: str) -> str:
    """Remove <think>...</think> blocks so reasoning tokens never reach TTS or memory."""
    if not text:
        return ""
    cleaned = _THINK_TAG_RE.sub("", text)
    if "<think>" in cleaned.lower():
        cleaned = cleaned[: cleaned.lower().find("<think>")]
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


def _is_iterator(obj: Any) -> bool:
    return hasattr(obj, "__iter__") and not isinstance(obj, (dict, str, bytes))


def _section_token_breakdown(messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]]) -> Dict[str, int]:
    sys_chars = sum(len(str(m.get("content", ""))) for m in messages if m.get("role") == "system")
    user_chars = sum(len(str(m.get("content", ""))) for m in messages if m.get("role") != "system")
    tools_chars = len(json.dumps(tools, ensure_ascii=False, separators=(",", ":"))) if tools else 0
    return {
        "system_tokens": max(0, int((sys_chars + 2) / 3.5)) if sys_chars else 0,
        "tools_tokens": max(0, int((tools_chars + 2) / 3.5)) if tools_chars else 0,
        "user_tokens": max(0, int((user_chars + 2) / 3.5)) if user_chars else 0,
    }


def _append_jsonl(path: Path, record: Dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with _LLM_CALLS_LOCK:
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(redact_sensitive(record), ensure_ascii=False) + "\n")
    except Exception:
        pass


def _dump_prompt_artifact(
    prompts_dir: Path,
    *,
    call_id: str,
    profile: str,
    model_resolved: str,
    outcome: str,
    timeout_phase: TimeoutPhase,
    messages: List[Dict[str, Any]],
    tools: Optional[List[Dict[str, Any]]],
    raw_reply: str,
    error: Optional[str],
    prompt_tokens: int,
    completion_tokens: int,
) -> Optional[str]:
    try:
        prompts_dir.mkdir(parents=True, exist_ok=True)
        ts_slug = time.strftime("%Y%m%d_%H%M%S")
        safe_outcome = re.sub(r"[^a-zA-Z0-9_]+", "_", outcome).lower()
        fname = f"{ts_slug}_{profile}_{safe_outcome}_{call_id[:8]}.json"
        out_path = prompts_dir / fname
        payload = {
            "call_id": call_id,
            "ts": time.time(),
            "profile": profile,
            "model_resolved": model_resolved,
            "outcome": outcome,
            "timeout_phase": timeout_phase,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "section_tokens": _section_token_breakdown(messages, tools),
            "messages": redact_sensitive(messages, max_str_len=16000),
            "tools": redact_sensitive(tools, max_str_len=16000) if tools else [],
            "raw_reply": redact_sensitive(raw_reply, max_str_len=8000),
            "error": redact_sensitive(error, max_str_len=1000) if error else None,
        }
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        return str(out_path)
    except Exception:
        return None


class LLMService:
    """
    Asynchronous service for local Ollama chat, profiles, structured JSON-schema output,
    tool calling, prefill-abortable httpx streaming (B4), separate deadlines (B1),
    typed outcomes (B2), progress heartbeats (B5), D5/D6 raw logging, and embeddings.
    """

    def __init__(
        self,
        event_bus=None,
        model: Optional[str] = None,
        host: Optional[str] = None,
        config: Optional[Dict[str, Any]] = None,
        client: Any = None,
        diagnostics_path: Optional[str] = None,
        llm_calls_path: Optional[Path] = None,
        prompts_dir: Optional[Path] = None,
        dump_all_prompts: bool = False,
    ):
        cfg = config if config is not None else load_config()
        llm_cfg = cfg.get("llm", {})
        dl_cfg = llm_cfg.get("deadlines", {})
        self.bus = event_bus
        self.host = (host or llm_cfg.get("host", "http://127.0.0.1:11434")).rstrip("/")
        self.model = model or llm_cfg.get("model", "qwen3.5:4b")
        self.context_tokens = int(llm_cfg.get("context_tokens", 8192))
        self.keep_alive = llm_cfg.get("keep_alive", "10m")
        self.temperature = float(llm_cfg.get("temperature", 0.1))
        self.timeout = float(llm_cfg.get("timeout_seconds", 90.0))
        self.prompt_budget_ratio = float(llm_cfg.get("prompt_budget_ratio", 0.85))
        self.allow_hosted = bool(llm_cfg.get("allow_hosted", False))

        # B1 separate deadlines
        self.first_token_s = float(dl_cfg.get("first_token_s", 30.0))
        self.idle_token_s = float(dl_cfg.get("idle_token_s", 20.0))
        self.total_s = float(dl_cfg.get("total_s", max(self.timeout, 180.0)))
        self.min_prefill_tps = float(dl_cfg.get("min_prefill_tps", 25.0))
        self.heartbeat_s = float(dl_cfg.get("heartbeat_s", 10.0))

        self.profiles: Dict[str, Dict[str, Any]] = dict(llm_cfg.get("profiles", {}))
        self.fallback_profiles: Dict[str, Dict[str, Any]] = dict(llm_cfg.get("fallback_profiles", {}))
        self.min_available_memory_mb = float(cfg.get("agent", {}).get("min_available_memory_mb", 1536))
        self.embedding_model = cfg.get("memory", {}).get("embedding_model", "nomic-embed-text")
        self.diagnostics_path = diagnostics_path
        self.llm_calls_path = Path(llm_calls_path) if llm_calls_path else _DEFAULT_LLM_CALLS_PATH
        self.prompts_dir = Path(prompts_dir) if prompts_dir else _DEFAULT_PROMPTS_DIR
        self.dump_all_prompts = bool(dump_all_prompts)

        # Optional self-hosted remote backend (strictly off by default)
        self.remote_backend = OpenAICompatBackend(llm_cfg.get("remote", {}))

        self._client = client
        self._is_fake_client = client is not None
        self._installed_models_cache: Optional[set[str]] = None
        self._resolved_cache: Dict[str, str] = {}
        self._fallback_reasons: Dict[str, str] = {}
        self._warned_profiles: set[str] = set()
        self._prefill_tps: Dict[str, float] = {}
        self._last_prompt_eval_count: int = 0
        self._semaphore = asyncio.Semaphore(1)
        self.last_outcome: LLMOutcome = "ok"
        self.last_timeout_phase: TimeoutPhase = None
        self.last_call_id: str = ""

    @property
    def last_prompt_eval_count(self) -> int:
        return self._last_prompt_eval_count

    def _get_client(self):
        if self._client is None:
            import ollama
            self._client = ollama.Client(host=self.host, timeout=self.total_s)
        return self._client

    def refresh_models(self) -> set[str]:
        """Refresh installed-model cache and clear resolved fallback cache (B8)."""
        self._installed_models_cache = None
        self._resolved_cache.clear()
        self._fallback_reasons.clear()
        self._warned_profiles.clear()
        return self._list_installed_models()

    def get_active_model_status(self, profile: str = "executor") -> Dict[str, Any]:
        """Report configured vs active model and fallback reason (B8)."""
        prof = self.get_profile(profile)
        active = self._resolve_model_for_profile(profile)
        reason = self._fallback_reasons.get(profile)
        return {
            "profile": profile,
            "configured_model": prof.get("model", self.model),
            "active_model": active,
            "using_fallback": reason is not None,
            "fallback_reason": reason,
            "prefill_tps": self._prefill_tps.get(active),
            "remote_enabled": self.remote_backend.is_configured(),
        }

    def _list_installed_models(self) -> set[str]:
        if self._is_fake_client:
            return set()
        if self._installed_models_cache is not None:
            return self._installed_models_cache
        try:
            client = self._get_client()
            tags = client.list()
            data = tags.model_dump() if hasattr(tags, "model_dump") else dict(tags)
            names = {
                str(m.get("model") or m.get("name"))
                for m in data.get("models", [])
                if (m.get("model") or m.get("name"))
            }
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
        if name in ("planner", "chat_deep", "verifier") and is_memory_low(self.min_available_memory_mb):
            fb = self.fallback_profiles.get("executor") or self.profiles.get("executor")
            if fb:
                self._fallback_reasons[name] = "low available RAM"
                base = dict(fb)
        return base

    def _record_fallback(self, profile: str, wanted: str, chosen: str, reason: str) -> None:
        self._fallback_reasons[profile] = f"{wanted} -> {chosen} ({reason})"
        if profile not in self._warned_profiles:
            self._warned_profiles.add(profile)
            print(
                f"WARNING [LLMService]: Profile '{profile}' running on fallback '{chosen}' instead of '{wanted}' ({reason}).",
                flush=True,
            )

    def _resolve_model_for_profile(self, profile_name: Optional[str] = None) -> str:
        name = profile_name or "executor"
        if name in self._resolved_cache:
            return self._resolved_cache[name]

        prof = self.get_profile(name)
        wanted = str(prof.get("model", self.model))
        if self._is_fake_client:
            return wanted

        installed = self._list_installed_models()
        matched = self._match_installed(wanted, installed)
        if matched:
            self._resolved_cache[name] = matched
            return matched

        fb = self.fallback_profiles.get(name) or self.fallback_profiles.get("executor")
        if fb:
            fb_match = self._match_installed(str(fb.get("model", "")), installed)
            if fb_match:
                self._resolved_cache[name] = fb_match
                self._record_fallback(name, wanted, fb_match, "primary model not pulled")
                return fb_match

        if name != "vision" and installed:
            for candidate in ("qwen3:4b-instruct", "llama3.2:latest", "qwen3.5:4b", "qwen3:8b"):
                if candidate in installed:
                    self._resolved_cache[name] = candidate
                    self._record_fallback(name, wanted, candidate, "configured model missing")
                    return candidate
            for candidate in sorted(installed):
                if "embed" not in candidate and "moondream" not in candidate:
                    self._resolved_cache[name] = candidate
                    self._record_fallback(name, wanted, candidate, "configured model missing")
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
        think_budget = prof.get("think_budget_tokens")
        if prof.get("think") and think_budget:
            min_predict = int(think_budget) + 512
            np_val = max(int(np_val or 0), min_predict)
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
            raise ValueError(
                f"Prompt budget exceeded: ~{est} tokens > {limit} ({int(self.prompt_budget_ratio * 100)}% of num_ctx={num_ctx})."
            )
        return est

    def _effective_first_token_deadline(self, model_name: str, est_prompt_tokens: int, override_total: Optional[float]) -> float:
        if override_total is not None:
            return max(0.05, float(override_total))
        tps = self._prefill_tps.get(model_name, self.min_prefill_tps)
        scaled = self.first_token_s + (est_prompt_tokens / max(1.0, tps))
        return min(self.total_s, scaled)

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

    def _log_d5_record(
        self,
        *,
        call_id: str,
        profile: str,
        backend: str,
        model_resolved: str,
        prompt_tokens: int,
        completion_tokens: int,
        ttft_ms: Optional[float],
        prefill_ms: Optional[float],
        decode_ms: Optional[float],
        total_ms: float,
        load_duration_ns: Optional[int],
        outcome: str,
        timeout_phase: TimeoutPhase,
        retry_index: int,
        num_ctx: int,
        tools_sent_count: int,
        error: Optional[str] = None,
    ) -> None:
        record = {
            "call_id": call_id,
            "ts": time.time(),
            "profile": profile,
            "backend": backend,
            "model_resolved": model_resolved,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "ttft_ms": round(ttft_ms, 2) if ttft_ms is not None else None,
            "prefill_ms": round(prefill_ms, 2) if prefill_ms is not None else None,
            "decode_ms": round(decode_ms, 2) if decode_ms is not None else None,
            "total_ms": round(total_ms, 2),
            "load_duration_ns": load_duration_ns,
            "outcome": outcome,
            "timeout_phase": timeout_phase,
            "retry_index": retry_index,
            "num_ctx": num_ctx,
            "tools_sent_count": tools_sent_count,
            "error": error,
        }
        _append_jsonl(self.llm_calls_path, record)

    async def _emit_heartbeat(self, profile: str, model_name: str, elapsed_s: float) -> None:
        if self.bus is None:
            return
        from jarvis2.core.event_bus import Event
        await self.bus.emit(
            Event(
                type="PROGRESS",
                source="llm_service",
                priority=75,
                payload={
                    "kind": "llm_heartbeat",
                    "profile": profile,
                    "model": model_name,
                    "elapsed_s": round(elapsed_s, 1),
                    "message": f"Model is slow, still working ({int(elapsed_s)}s elapsed)...",
                },
            )
        )

    async def calibrate_prefill_tps(self, profile: str = "executor") -> Optional[float]:
        """Measure warm prefill tokens/sec once at startup (B1)."""
        if self._is_fake_client:
            return None
        model_name = self._resolve_model_for_profile(profile)
        try:
            prompt = "Warmup token calibration. " * 20
            data = await self.chat(
                [{"role": "system", "content": "Reply OK."}, {"role": "user", "content": prompt}],
                profile=profile,
                num_predict=4,
                retries=0,
            )
            pe_count = int(data.get("prompt_eval_count") or 0)
            pe_dur_ns = int(data.get("prompt_eval_duration") or 0)
            if pe_count > 0 and pe_dur_ns > 0:
                tps = pe_count / (pe_dur_ns / 1e9)
                self._prefill_tps[model_name] = max(1.0, round(tps, 2))
                return self._prefill_tps[model_name]
        except Exception:
            pass
        return None

    def _run_chat_abortable(
        self,
        client: Any,
        kwargs: Dict[str, Any],
        abort_event: threading.Event,
    ) -> Dict[str, Any]:
        """
        Execute sync Ollama chat using streaming when real client is present (kept for
        backwards compatibility and direct unit tests such as test_a5).
        """
        use_stream = not self._is_fake_client
        call_kwargs = dict(kwargs)
        call_kwargs["stream"] = use_stream
        resp = client.chat(**call_kwargs)

        if not _is_iterator(resp):
            return resp.model_dump() if hasattr(resp, "model_dump") else dict(resp)

        content_parts: List[str] = []
        tool_calls: List[Any] = []
        last_meta: Dict[str, Any] = {}
        try:
            for chunk in resp:
                if abort_event.is_set():
                    close_fn = getattr(resp, "close", None)
                    if callable(close_fn):
                        close_fn()
                    raise TimeoutError("Ollama stream aborted due to timeout/cancellation.")
                data = chunk.model_dump() if hasattr(chunk, "model_dump") else dict(chunk)
                msg = data.get("message") or {}
                if msg.get("content"):
                    content_parts.append(str(msg["content"]))
                if msg.get("tool_calls"):
                    tool_calls.extend(msg["tool_calls"])
                for key in (
                    "prompt_eval_count",
                    "eval_count",
                    "prompt_eval_duration",
                    "eval_duration",
                    "load_duration",
                    "done",
                ):
                    if key in data:
                        last_meta[key] = data[key]
        finally:
            close_fn = getattr(resp, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass

        merged_msg: Dict[str, Any] = {"role": "assistant", "content": "".join(content_parts)}
        if tool_calls:
            merged_msg["tool_calls"] = tool_calls
        last_meta["message"] = merged_msg
        return last_meta

    async def _stream_ollama_httpx(
        self,
        payload: Dict[str, Any],
        *,
        profile: str,
        model_name: str,
        first_token_deadline_s: float,
        idle_token_deadline_s: float,
        total_deadline_s: float,
    ) -> Tuple[Dict[str, Any], Optional[float]]:
        """
        True prefill-abortable async streaming via httpx (B4).
        Closing the async stream/client immediately aborts the socket even during CPU prefill.
        Returns (merged_response_dict, ttft_ms).
        """
        t0 = time.perf_counter()
        ttft_ms: Optional[float] = None
        content_parts: List[str] = []
        tool_calls: List[Any] = []
        last_meta: Dict[str, Any] = {}
        got_first = False
        heartbeat_task: Optional[asyncio.Task] = None

        async def _heartbeat_loop():
            while True:
                await asyncio.sleep(max(0.5, self.heartbeat_s))
                await self._emit_heartbeat(profile, model_name, time.perf_counter() - t0)

        stream_payload = dict(payload)
        stream_payload["stream"] = True

        httpx_timeout = httpx.Timeout(connect=10.0, read=None, write=15.0, pool=10.0)
        client = httpx.AsyncClient(timeout=httpx_timeout)
        resp = None
        try:
            if self.bus is not None and self.heartbeat_s > 0:
                heartbeat_task = asyncio.create_task(_heartbeat_loop())

            req = client.build_request("POST", f"{self.host}/api/chat", json=stream_payload)
            send_coro = client.send(req, stream=True)
            try:
                resp = await asyncio.wait_for(send_coro, timeout=first_token_deadline_s)
            except asyncio.TimeoutError as exc:
                raise LLMCallError(
                    f"Ollama timed out waiting for response headers after {first_token_deadline_s:.1f}s.",
                    outcome="LLM_SLOW",
                    timeout_phase="first_token",
                ) from exc

            if resp.status_code >= 400:
                body = (await resp.aread()).decode("utf-8", errors="replace")
                raise LLMCallError(f"Ollama HTTP {resp.status_code}: {body[:300]}", outcome="LLM_UNAVAILABLE")

            lines_iter = resp.aiter_lines()
            while True:
                elapsed = time.perf_counter() - t0
                remaining_total = total_deadline_s - elapsed
                if remaining_total <= 0:
                    raise LLMCallError(
                        f"Ollama total deadline exceeded ({total_deadline_s:.1f}s).",
                        outcome="LLM_SLOW",
                        timeout_phase="total",
                    )
                phase_name: Literal["first_token", "idle", "total"] = "idle" if got_first else "first_token"
                phase_limit = idle_token_deadline_s if got_first else max(0.05, first_token_deadline_s - elapsed)
                step_timeout = min(phase_limit, remaining_total)

                try:
                    line = await asyncio.wait_for(lines_iter.__anext__(), timeout=step_timeout)
                except StopAsyncIteration:
                    break
                except asyncio.TimeoutError as exc:
                    actual_phase: Literal["first_token", "idle", "total"] = (
                        "total" if remaining_total <= phase_limit else phase_name
                    )
                    raise LLMCallError(
                        f"Ollama timed out in {actual_phase} phase after {time.perf_counter() - t0:.1f}s.",
                        outcome="LLM_SLOW",
                        timeout_phase=actual_phase,
                    ) from exc

                if not line or not line.strip():
                    continue
                if not got_first:
                    got_first = True
                    ttft_ms = (time.perf_counter() - t0) * 1000.0
                data = json.loads(line)
                if data.get("error"):
                    raise LLMCallError(f"Ollama error: {data['error']}", outcome="LLM_UNAVAILABLE")
                msg = data.get("message") or {}
                if msg.get("content"):
                    content_parts.append(str(msg["content"]))
                if msg.get("tool_calls"):
                    tool_calls.extend(msg["tool_calls"])
                for key in (
                    "prompt_eval_count",
                    "eval_count",
                    "prompt_eval_duration",
                    "eval_duration",
                    "load_duration",
                    "done",
                ):
                    if key in data:
                        last_meta[key] = data[key]

            merged_msg: Dict[str, Any] = {"role": "assistant", "content": "".join(content_parts)}
            if tool_calls:
                merged_msg["tool_calls"] = tool_calls
            last_meta["message"] = merged_msg
            return last_meta, ttft_ms
        except httpx.ConnectError as exc:
            raise LLMCallError(f"Ollama unavailable at {self.host}: {exc}", outcome="LLM_UNAVAILABLE") from exc
        except httpx.HTTPError as exc:
            raise LLMCallError(f"Ollama HTTP transport error: {exc}", outcome="LLM_UNAVAILABLE") from exc
        finally:
            if heartbeat_task is not None:
                heartbeat_task.cancel()
                try:
                    await heartbeat_task
                except (asyncio.CancelledError, Exception):
                    pass
            if resp is not None:
                try:
                    await resp.aclose()
                except Exception:
                    pass
            try:
                await client.aclose()
            except Exception:
                pass

    async def chat(
        self,
        messages: List[Dict[str, Any]],
        *,
        profile: str = "executor",
        tools: Optional[List[Dict[str, Any]]] = None,
        response_format: Optional[Any] = None,
        temperature: Optional[float] = None,
        num_predict: Optional[int] = None,
        retries: int = 0,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Execute chat with separate deadlines (B1), true prefill abort (B4), typed failures (B2),
        and raw D5/D6 logs. Default retries=0 so slow prompts are NOT blindly re-sent!
        """
        prof = self.get_profile(profile)
        model_name = self._resolve_model_for_profile(profile)
        opts = self._build_options_for_profile(profile, temperature=temperature, num_predict=num_predict)
        est_tokens = self._check_prompt_budget(messages, tools, int(opts["num_ctx"]))
        first_token_dl = self._effective_first_token_deadline(model_name, est_tokens, timeout)
        idle_dl = float(min(self.idle_token_s, timeout)) if timeout is not None else self.idle_token_s
        total_dl = float(timeout) if timeout is not None else self.total_s

        kwargs: Dict[str, Any] = {
            "model": model_name,
            "messages": messages,
            "keep_alive": prof.get("keep_alive", self.keep_alive),
            "options": opts,
        }
        if tools:
            kwargs["tools"] = tools
        if response_format is not None:
            kwargs["format"] = response_format
        if "think" in prof and any(tag in model_name.lower() for tag in ("qwen3", "bonsai", "mimo", "ornith", "lfm3")):
            kwargs["think"] = bool(prof["think"])

        last_error: Optional[Exception] = None
        last_outcome: LLMOutcome = "error"
        last_phase: TimeoutPhase = None
        tools_count = len(tools) if tools else 0

        async with self._semaphore:
            for attempt in range(max(1, retries + 1)):
                call_id = uuid.uuid4().hex
                self.last_call_id = call_id
                t0 = time.perf_counter()
                ttft_ms: Optional[float] = None
                try:
                    if not self._is_fake_client:
                        data, ttft_ms = await self._stream_ollama_httpx(
                            kwargs,
                            profile=profile,
                            model_name=model_name,
                            first_token_deadline_s=first_token_dl,
                            idle_token_deadline_s=idle_dl,
                            total_deadline_s=total_dl,
                        )
                    else:
                        loop = asyncio.get_running_loop()
                        abort_event = threading.Event()
                        fut = loop.run_in_executor(None, self._run_chat_abortable, self._client, kwargs, abort_event)
                        try:
                            data = await asyncio.wait_for(asyncio.shield(fut), timeout=total_dl)
                        except asyncio.TimeoutError as exc:
                            abort_event.set()
                            try:
                                await asyncio.wait_for(fut, timeout=2.0)
                            except Exception:
                                pass
                            raise LLMCallError(
                                f"Ollama generation timed out after {total_dl:.1f}s.",
                                outcome="LLM_SLOW",
                                timeout_phase="total",
                                call_id=call_id,
                            ) from exc
                        ttft_ms = (time.perf_counter() - t0) * 1000.0

                    total_ms = (time.perf_counter() - t0) * 1000.0
                    tokens_in = int(data.get("prompt_eval_count") or est_tokens)
                    tokens_out = int(data.get("eval_count") or 0)
                    pe_dur_ns = data.get("prompt_eval_duration")
                    ev_dur_ns = data.get("eval_duration")
                    prefill_ms = (float(pe_dur_ns) / 1e6) if pe_dur_ns else None
                    decode_ms = (float(ev_dur_ns) / 1e6) if ev_dur_ns else None
                    if pe_dur_ns and tokens_in > 0:
                        self._prefill_tps[model_name] = max(1.0, round(tokens_in / (float(pe_dur_ns) / 1e9), 2))
                    self._last_prompt_eval_count = tokens_in
                    self.last_outcome = "ok"
                    self.last_timeout_phase = None

                    if tokens_in > 2500:
                        print(f"WARNING [LLMService]: prompt tokens_in={tokens_in} exceeds 2500 target (profile={profile}).", flush=True)

                    self._log_d5_record(
                        call_id=call_id,
                        profile=profile,
                        backend="ollama_local",
                        model_resolved=model_name,
                        prompt_tokens=tokens_in,
                        completion_tokens=tokens_out,
                        ttft_ms=ttft_ms,
                        prefill_ms=prefill_ms,
                        decode_ms=decode_ms,
                        total_ms=total_ms,
                        load_duration_ns=data.get("load_duration"),
                        outcome="ok",
                        timeout_phase=None,
                        retry_index=attempt,
                        num_ctx=int(opts["num_ctx"]),
                        tools_sent_count=tools_count,
                    )
                    self._log_latency(
                        "chat",
                        t0,
                        "ok",
                        extra={
                            "call_id": call_id,
                            "llm_profile": profile,
                            "model": model_name,
                            "tokens_in": tokens_in,
                            "tokens_out": tokens_out,
                            "ttft_ms": round(ttft_ms, 2) if ttft_ms is not None else None,
                            "load_duration_ns": data.get("load_duration"),
                            "using_fallback": profile in self._fallback_reasons,
                            "attempt": attempt + 1,
                        },
                    )
                    if self.dump_all_prompts:
                        msg = data.get("message") or {}
                        raw_rep = json.dumps(msg, ensure_ascii=False)
                        _dump_prompt_artifact(
                            self.prompts_dir,
                            call_id=call_id,
                            profile=profile,
                            model_resolved=model_name,
                            outcome="ok",
                            timeout_phase=None,
                            messages=messages,
                            tools=tools,
                            raw_reply=raw_rep,
                            error=None,
                            prompt_tokens=tokens_in,
                            completion_tokens=tokens_out,
                        )
                    return data
                except LLMCallError as e:
                    total_ms = (time.perf_counter() - t0) * 1000.0
                    last_error = e
                    last_outcome = e.outcome
                    last_phase = e.timeout_phase
                    self.last_outcome = e.outcome
                    self.last_timeout_phase = e.timeout_phase
                    self._log_d5_record(
                        call_id=call_id,
                        profile=profile,
                        backend="ollama_local",
                        model_resolved=model_name,
                        prompt_tokens=est_tokens,
                        completion_tokens=0,
                        ttft_ms=ttft_ms,
                        prefill_ms=None,
                        decode_ms=None,
                        total_ms=total_ms,
                        load_duration_ns=None,
                        outcome="timeout" if e.timeout_phase else e.outcome,
                        timeout_phase=e.timeout_phase,
                        retry_index=attempt,
                        num_ctx=int(opts["num_ctx"]),
                        tools_sent_count=tools_count,
                        error=str(e),
                    )
                    _dump_prompt_artifact(
                        self.prompts_dir,
                        call_id=call_id,
                        profile=profile,
                        model_resolved=model_name,
                        outcome="timeout" if e.timeout_phase else e.outcome,
                        timeout_phase=e.timeout_phase,
                        messages=messages,
                        tools=tools,
                        raw_reply="",
                        error=str(e),
                        prompt_tokens=est_tokens,
                        completion_tokens=0,
                    )
                    self._log_latency(
                        "chat",
                        t0,
                        "timeout" if e.timeout_phase else "error",
                        error=str(e),
                        extra={"call_id": call_id, "llm_profile": profile, "model": model_name, "timeout_phase": e.timeout_phase},
                    )
                    # B3: never retry slow timeouts with the exact same prompt!
                    if e.outcome == "LLM_SLOW":
                        break
                except Exception as e:
                    total_ms = (time.perf_counter() - t0) * 1000.0
                    last_error = e
                    last_outcome = "error"
                    last_phase = None
                    self.last_outcome = "error"
                    self.last_timeout_phase = None
                    self._log_d5_record(
                        call_id=call_id,
                        profile=profile,
                        backend="ollama_local",
                        model_resolved=model_name,
                        prompt_tokens=est_tokens,
                        completion_tokens=0,
                        ttft_ms=ttft_ms,
                        prefill_ms=None,
                        decode_ms=None,
                        total_ms=total_ms,
                        load_duration_ns=None,
                        outcome="error",
                        timeout_phase=None,
                        retry_index=attempt,
                        num_ctx=int(opts["num_ctx"]),
                        tools_sent_count=tools_count,
                        error=str(e),
                    )
                    _dump_prompt_artifact(
                        self.prompts_dir,
                        call_id=call_id,
                        profile=profile,
                        model_resolved=model_name,
                        outcome="error",
                        timeout_phase=None,
                        messages=messages,
                        tools=tools,
                        raw_reply="",
                        error=str(e),
                        prompt_tokens=est_tokens,
                        completion_tokens=0,
                    )
                    self._log_latency(
                        "chat",
                        t0,
                        "error",
                        error=str(e),
                        extra={"call_id": call_id, "llm_profile": profile, "model": model_name, "attempt": attempt + 1},
                    )
                    if attempt < retries:
                        await asyncio.sleep(min(0.5 * (attempt + 1), 1.5))

        if self.bus and last_outcome in ("LLM_SLOW", "LLM_UNAVAILABLE"):
            from jarvis2.core.event_bus import Event
            await self.bus.emit(
                Event(
                    type="LLM_TIMEOUT",
                    source="llm_service",
                    payload={"error": str(last_error), "profile": profile, "outcome": last_outcome, "timeout_phase": last_phase},
                    priority=100,
                )
            )
        raise LLMCallError(
            f"Ollama chat failed ({last_outcome}): {last_error}",
            outcome=last_outcome,
            timeout_phase=last_phase,
            call_id=self.last_call_id,
        )

    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        profile: str = "executor",
        retries: int = 0,
        num_predict: Optional[int] = None,
    ) -> str:
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        try:
            response = await self.chat(messages, profile=profile, retries=retries, num_predict=num_predict)
            return strip_thinking(str((response.get("message") or {}).get("content", "")))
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
        json_schema = schema.model_json_schema()
        messages = [
            {"role": "system", "content": system_prompt + "\nReturn ONLY valid JSON matching the schema."},
            {"role": "user", "content": user_prompt},
        ]
        last_err: Optional[str] = None
        for attempt in range(retries + 1):
            try:
                response = await self.chat(messages, profile=profile, response_format=json_schema, retries=0)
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
                response = await self.chat(messages, profile=profile, temperature=0.1, retries=0)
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

    async def select_tool_with_outcome(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        profile: str = "executor",
        allowed_tools: Optional[List[str]] = None,
        context_messages: Optional[List[Dict[str, Any]]] = None,
        hide_volatile_ids: bool = False,
        timeout: Optional[float] = None,
    ) -> SelectToolResult:
        """
        Select ONE validated tool call and return typed SelectToolResult (B2):
        - ok: valid tool call
        - LLM_SLOW: timeout in first_token/idle/total phase
        - LLM_UNAVAILABLE: connection/HTTP error
        - INVALID_OUTPUT: model responded but JSON/tool call failed validation
        """
        tools = build_ollama_tools(allowed_tools, compact=True, hide_volatile_ids=hide_volatile_ids)
        tool_names = [t.get("function", {}).get("name", "") for t in tools]
        tool_instruction = (
            f"{system_prompt}\n"
            "Call exactly ONE of the provided tools with its required arguments."
        )
        messages: List[Dict[str, Any]] = [{"role": "system", "content": tool_instruction}]
        if context_messages:
            messages.extend(context_messages[-8:])
        messages.append({"role": "user", "content": user_prompt})

        last_err: Optional[str] = None
        last_raw: str = ""
        model_resolved = self._resolve_model_for_profile(profile)
        for attempt in range(2):
            try:
                response = await self.chat(
                    messages,
                    profile=profile,
                    tools=tools,
                    temperature=0.1,
                    retries=0,
                    timeout=timeout,
                )
            except LLMCallError as e:
                return SelectToolResult(
                    validated=None,
                    error=str(e),
                    outcome=e.outcome,
                    timeout_phase=e.timeout_phase,
                    call_id=e.call_id,
                    tools_sent=tool_names,
                )
            except Exception as e:
                return SelectToolResult(
                    validated=None,
                    error=f"LLM call failed: {e}",
                    outcome="error",
                    call_id=self.last_call_id,
                    tools_sent=tool_names,
                )

            msg = response.get("message") or {}
            last_raw = json.dumps(msg, ensure_ascii=False)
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
                    return SelectToolResult(
                        validated=validated,
                        error=None,
                        outcome="ok",
                        call_id=self.last_call_id,
                        raw_reply=last_raw,
                        prompt_tokens=self._last_prompt_eval_count,
                        tools_sent=tool_names,
                    )
                last_err = err

            if attempt == 0:
                raw_reply = json.dumps(proposed) if proposed else strip_thinking(str(msg.get("content", "")))
                messages.append({"role": "assistant", "content": raw_reply})
                messages.append({"role": "user", "content": f"Validation error: {last_err}\nFix and call ONE valid tool."})

        # Dump invalid output for D6 inspection
        _dump_prompt_artifact(
            self.prompts_dir,
            call_id=self.last_call_id or uuid.uuid4().hex,
            profile=profile,
            model_resolved=model_resolved,
            outcome="invalid_output",
            timeout_phase=None,
            messages=messages,
            tools=tools,
            raw_reply=last_raw,
            error=last_err,
            prompt_tokens=self._last_prompt_eval_count,
            completion_tokens=0,
        )
        return SelectToolResult(
            validated=None,
            error=last_err or "Invalid tool call.",
            outcome="INVALID_OUTPUT",
            call_id=self.last_call_id,
            raw_reply=last_raw,
            prompt_tokens=self._last_prompt_eval_count,
            tools_sent=tool_names,
        )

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
        res = await self.select_tool_with_outcome(
            system_prompt,
            user_prompt,
            profile=profile,
            allowed_tools=allowed_tools,
            context_messages=context_messages,
            hide_volatile_ids=hide_volatile_ids,
        )
        self.last_outcome = res.outcome
        self.last_timeout_phase = res.timeout_phase
        return res.validated, res.error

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
