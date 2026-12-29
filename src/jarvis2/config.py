"""Typed, validated configuration loader for Jarvis 2.0 (G23)."""

from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Set

import yaml
from pydantic import BaseModel, ConfigDict, Field

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "jarvis.yaml"


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LLMProfileConfig(_StrictModel):
    model: str
    num_ctx: int = Field(default=8192, ge=512, le=262144)
    num_predict: int = Field(default=512, ge=0, le=32768)
    temperature: float = Field(default=0.1, ge=0.0, le=2.0)
    keep_alive: str | int = "10m"
    think: bool = False
    think_budget_tokens: Optional[int] = Field(default=None, ge=0, le=16384)


class ChatRoutingConfig(_StrictModel):
    deep_if_words_over: int = Field(default=40, ge=5, le=500)
    deep_keywords: List[str] = Field(
        default_factory=lambda: [
            "explain",
            "compare",
            "why",
            "plan",
            "design",
            "debug",
            "analyse",
            "analyze",
            "step by step",
        ]
    )


class LLMDeadlinesConfig(_StrictModel):
    first_token_s: float = Field(default=30.0, gt=0)
    idle_token_s: float = Field(default=20.0, gt=0)
    total_s: float = Field(default=180.0, gt=0)
    min_prefill_tps: float = Field(default=25.0, gt=0)
    heartbeat_s: float = Field(default=10.0, gt=0)


class LLMRemoteConfig(_StrictModel):
    enabled: bool = False
    endpoint: str = ""
    api_key_env: str = "JARVIS_REMOTE_KEY"
    trust: Literal["self_hosted"] = "self_hosted"
    send_screenshots: bool = False
    redact: List[str] = Field(
        default_factory=lambda: ["passwords", "tokens", "emails", "card_numbers"]
    )
    daily_cost_cap_usd: float = Field(default=3.0, ge=0.0)
    cost_per_1k_prompt_usd: float = Field(default=0.0, ge=0.0)
    cost_per_1k_completion_usd: float = Field(default=0.0, ge=0.0)


class LLMConfig(_StrictModel):
    host: str = "http://127.0.0.1:11434"
    model: str = "qwen3.5:4b"
    context_tokens: int = Field(default=8192, ge=512, le=262144)
    keep_alive: str | int = "10m"
    temperature: float = Field(default=0.1, ge=0.0, le=2.0)
    timeout_seconds: float = Field(default=90.0, gt=0)
    prompt_budget_ratio: float = Field(default=0.85, gt=0.1, le=1.0)
    allow_hosted: bool = False
    deadlines: LLMDeadlinesConfig = Field(default_factory=LLMDeadlinesConfig)
    remote: LLMRemoteConfig = Field(default_factory=LLMRemoteConfig)
    profiles: Dict[str, LLMProfileConfig] = Field(
        default_factory=lambda: {
            "executor": LLMProfileConfig(model="qwen3.5:4b", num_ctx=8192, num_predict=512, temperature=0.1, keep_alive=-1, think=False),
            "chat": LLMProfileConfig(model="qwen3.5:4b", num_ctx=8192, num_predict=512, temperature=0.6, keep_alive="10m", think=False),
            "chat_deep": LLMProfileConfig(model="qwen3.5:9b", num_ctx=12288, num_predict=1536, temperature=0.6, keep_alive="2m", think=True, think_budget_tokens=1024),
            "planner": LLMProfileConfig(model="qwen3.5:9b", num_ctx=12288, num_predict=1024, temperature=0.1, keep_alive="2m", think=True, think_budget_tokens=1024),
            "verifier": LLMProfileConfig(model="qwen3.5:9b", num_ctx=12288, num_predict=256, temperature=0.0, keep_alive="2m", think=False),
            "vision": LLMProfileConfig(model="qwen3.5:4b", num_ctx=4096, num_predict=512, temperature=0.1, keep_alive="2m", think=False),
            "embed": LLMProfileConfig(model="nomic-embed-text", num_ctx=2048, num_predict=0, temperature=0.0, keep_alive="5m", think=False),
        }
    )
    fallback_profiles: Dict[str, LLMProfileConfig] = Field(
        default_factory=lambda: {
            "executor": LLMProfileConfig(model="qwen3:4b-instruct", num_ctx=8192, num_predict=512, temperature=0.1, keep_alive=-1, think=False),
            "planner": LLMProfileConfig(model="qwen3:8b", num_ctx=12288, num_predict=1024, temperature=0.1, keep_alive="2m", think=True, think_budget_tokens=1024),
            "vision": LLMProfileConfig(model="moondream", num_ctx=4096, num_predict=512, temperature=0.1, keep_alive=0, think=False),
        }
    )
    chat_routing: ChatRoutingConfig = Field(default_factory=ChatRoutingConfig)


class SpeechConfig(_StrictModel):
    stt_model: str = "base"
    stt_model_dir: str = "models/whisper"
    tts_engine: str = "piper"
    piper_voice_path: str = "models/piper/en_US-lessac-medium.onnx"
    listen_during_tasks: bool = True
    listen_during_tts: bool = True
    max_command_seconds: float = Field(default=60.0, gt=0)
    narration_level: Literal["silent", "milestones", "verbose"] = "milestones"


class WakeWordConfig(_StrictModel):
    models_dir: str = "models/openwakeword"
    model_file: str = "hey_jarvis_v0.1.onnx"
    melspectrogram_file: str = "melspectrogram.onnx"
    embedding_file: str = "embedding_model.onnx"
    threshold: float = Field(default=0.4, ge=0.0, le=1.0)


class BrowserConfig(_StrictModel):
    engine: Literal["chromium"] = "chromium"
    mode: Literal["launch", "cdp"] = "launch"
    cdp_url: str = "http://127.0.0.1:9222"
    profile_dir: str = "data/browser-profile"
    headless: bool = False
    action_timeout_ms: int = Field(default=15000, ge=500, le=120000)
    max_snapshot_elements: int = Field(default=120, ge=10, le=1000)
    allow_eval: bool = False
    popup_rules: str = "config/popup_rules.yaml"


class FilesConfig(_StrictModel):
    allowed_roots: List[str] = Field(
        default_factory=lambda: ["~/Downloads/Jarvis 2.0", "~/Documents", "~/Desktop"]
    )
    default_output: str = "~/Downloads/Jarvis 2.0"
    max_read_bytes: int = Field(default=512000, ge=1024)


class ResearchConfig(_StrictModel):
    searxng_url: str = "http://127.0.0.1:8080"
    max_sources: int = Field(default=4, ge=1, le=20)
    fetch_timeout_seconds: float = Field(default=15.0, gt=0)


class MemoryConfig(_StrictModel):
    database: str = "logs/jarvis_memory.db"
    vector_search: bool = True
    hybrid: bool = True
    embedding_model: str = "nomic-embed-text"
    retrieve_on: List[str] = Field(default_factory=lambda: ["plan", "blocker"])


class VisionConfig(_StrictModel):
    model: str = "moondream"
    min_available_memory_mb: float = Field(default=1536.0, ge=256.0)


class RecoveryConfig(_StrictModel):
    max_attempts_per_node: int = Field(default=3, ge=1, le=20)
    max_recoveries_per_node: int = Field(default=5, ge=1, le=20)
    network_wait_minutes: float = Field(default=10.0, gt=0)


class EscalationConfig(_StrictModel):
    max_wait_minutes: float = Field(default=10.0, gt=0)


class SessionConfig(_StrictModel):
    ttl_minutes: float = Field(default=30.0, gt=0)


class AgentConfig(_StrictModel):
    max_steps_per_task: int = Field(default=20, ge=1, le=500)
    max_task_hours: float = Field(default=12.0, gt=0)
    stagnation_window: int = Field(default=5, ge=2, le=50)
    max_transient_retries: int = Field(default=2, ge=0, le=10)
    max_repeat_failures: int = Field(default=3, ge=1, le=20)
    min_available_memory_mb: float = Field(default=1536.0, ge=256.0)
    recovery: RecoveryConfig = Field(default_factory=RecoveryConfig)
    escalation: EscalationConfig = Field(default_factory=EscalationConfig)
    confirm_actions: List[str] = Field(
        default_factory=lambda: [
            "file_overwrite",
            "file_delete",
            "file_move_overwrite",
            "git_push",
            "pull_request_create",
            "form_submission_with_external_effect",
        ]
    )


class SchedulerConfig(_StrictModel):
    max_background: int = Field(default=1, ge=1, le=5)
    max_foreground: int = Field(default=1, ge=1, le=5)


class RetentionConfig(_StrictModel):
    diagnostics_mb: int = Field(default=50, ge=1)
    diagnostics_files: int = Field(default=5, ge=1)
    failure_bundles: int = Field(default=20, ge=1)
    keep_days: int = Field(default=0, ge=0)


class RecordingConfig(_StrictModel):
    backend: Literal["auto", "media_element", "ffmpeg_screen", "cdp_screencast"] = "auto"
    root: str = "~/Downloads/Jarvis 2.0/Courses"
    min_free_gb: float = Field(default=10.0, ge=0.1)
    duration_tolerance: float = Field(default=0.05, gt=0.0, le=1.0)
    audio_device: str = ""
    segment_seconds: int = Field(default=300, ge=10, le=3600)
    detect_tts_leak: bool = False


class CourseConfig(_StrictModel):
    default_confirm: Literal["each_lesson", "every_n", "until_end"] = "every_n"
    every_n: int = Field(default=3, ge=1, le=100)
    stall_seconds: float = Field(default=20.0, gt=0)
    monitor_interval_s: float = Field(default=2.0, gt=0.1)


class NotifyConfig(_StrictModel):
    toast: bool = True
    tts: bool = True


class DesktopTakeoverConfig(_StrictModel):
    pause_on_user_input: bool = True
    kill_hotkey: str = "esc esc"
    push_to_talk: str = "ctrl+alt+space"


class DesktopScreenStreamConfig(_StrictModel):
    fps: float = Field(default=3.0, gt=0.1, le=30.0)
    settle_ms: int = Field(default=300, ge=50, le=10000)
    stuck_seconds: float = Field(default=8.0, gt=0.5)


class DesktopConfig(_StrictModel):
    enabled: bool = False
    allowed_apps: List[str] = Field(
        default_factory=lambda: ["chrome", "chromium", "explorer", "notepad"]
    )
    action_speed: Literal["deliberate", "balanced", "fast"] = "balanced"
    model_speed: Literal["fast", "deep"] = "fast"
    max_actions_per_call: int = Field(default=4, ge=1, le=12)
    overlay: bool = True
    takeover: DesktopTakeoverConfig = Field(default_factory=DesktopTakeoverConfig)
    screen_stream: DesktopScreenStreamConfig = Field(default_factory=DesktopScreenStreamConfig)
    always_confirm: List[str] = Field(
        default_factory=lambda: [
            "send_message",
            "delete_permanent",
            "purchase",
            "form_submit_external",
            "system_settings",
            "install_software",
        ]
    )


class JarvisSettings(_StrictModel):
    llm: LLMConfig = Field(default_factory=LLMConfig)
    speech: SpeechConfig = Field(default_factory=SpeechConfig)
    wake_word: WakeWordConfig = Field(default_factory=WakeWordConfig)
    browser: BrowserConfig = Field(default_factory=BrowserConfig)
    files: FilesConfig = Field(default_factory=FilesConfig)
    research: ResearchConfig = Field(default_factory=ResearchConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    vision: VisionConfig = Field(default_factory=VisionConfig)
    agent: AgentConfig = Field(default_factory=AgentConfig)
    scheduler: SchedulerConfig = Field(default_factory=SchedulerConfig)
    retention: RetentionConfig = Field(default_factory=RetentionConfig)
    recording: RecordingConfig = Field(default_factory=RecordingConfig)
    course: CourseConfig = Field(default_factory=CourseConfig)
    notify: NotifyConfig = Field(default_factory=NotifyConfig)
    session: SessionConfig = Field(default_factory=SessionConfig)
    desktop: DesktopConfig = Field(default_factory=DesktopConfig)


DEFAULT_CONFIG: Dict[str, Any] = JarvisSettings().model_dump()


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def resolve_path(raw_path: str | os.PathLike, base_dir: Optional[Path] = None) -> Path:
    """Expand ~ and environment variables, then resolve relative paths against base_dir."""
    expanded = os.path.expandvars(os.path.expanduser(str(raw_path)))
    path = Path(expanded)
    if not path.is_absolute():
        root = base_dir if base_dir is not None else PROJECT_ROOT
        path = root / path
    return path.resolve()


def load_settings(config_path: Optional[str | os.PathLike] = None) -> JarvisSettings:
    """Load and strictly validate config/jarvis.yaml into JarvisSettings."""
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    data: Dict[str, Any] = {}
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            loaded = yaml.safe_load(f)
            if loaded is not None:
                if not isinstance(loaded, dict):
                    raise ValueError(f"Config file {path} must contain a YAML mapping.")
                data = loaded
    merged = _deep_merge(DEFAULT_CONFIG, data)
    # Validate strictly (unknown/mistyped keys raise ValidationError)
    return JarvisSettings.model_validate(merged)


def load_config(config_path: Optional[str | os.PathLike] = None) -> Dict[str, Any]:
    """Load config/jarvis.yaml, validate via Pydantic, and return dict."""
    return load_settings(config_path).model_dump()


def get_allowed_roots(config: Optional[Dict[str, Any]] = None) -> List[Path]:
    cfg = config if config is not None else load_config()
    raw_roots = cfg.get("files", {}).get("allowed_roots", DEFAULT_CONFIG["files"]["allowed_roots"])
    return [resolve_path(p) for p in raw_roots]


def get_default_output_dir(config: Optional[Dict[str, Any]] = None) -> Path:
    cfg = config if config is not None else load_config()
    raw = cfg.get("files", {}).get("default_output", DEFAULT_CONFIG["files"]["default_output"])
    return resolve_path(raw)


def get_recording_root(config: Optional[Dict[str, Any]] = None) -> Path:
    cfg = config if config is not None else load_config()
    raw = cfg.get("recording", {}).get("root", DEFAULT_CONFIG["recording"]["root"])
    return resolve_path(raw)


def get_confirm_actions(config: Optional[Dict[str, Any]] = None) -> Set[str]:
    cfg = config if config is not None else load_config()
    return set(cfg.get("agent", {}).get("confirm_actions", DEFAULT_CONFIG["agent"]["confirm_actions"]))


def main() -> None:
    parser = argparse.ArgumentParser(description="Jarvis 2.0 Configuration Inspector")
    parser.add_argument("--config", type=str, default=None, help="Path to jarvis.yaml")
    parser.add_argument("--print-effective", action="store_true", help="Print validated effective config JSON")
    args = parser.parse_args()
    settings = load_settings(args.config)
    if args.print_effective:
        print(json.dumps(settings.model_dump(), indent=2))
    else:
        print(f"Config OK ({settings.llm.model}, browser.mode={settings.browser.mode}, desktop.enabled={settings.desktop.enabled})")


if __name__ == "__main__":
    main()
