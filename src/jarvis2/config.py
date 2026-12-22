"""Central configuration loader for Jarvis 2.0."""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "jarvis.yaml"

DEFAULT_CONFIG: Dict[str, Any] = {
    "llm": {
        "host": "http://127.0.0.1:11434",
        "model": "llama3.2:3b",
        "context_tokens": 4096,
        "keep_alive": "10m",
        "temperature": 0.1,
        "timeout_seconds": 60,
    },
    "speech": {
        "stt_model": "base",
        "stt_model_dir": "models/whisper",
        "tts_engine": "piper",
        "piper_voice_path": "models/piper/en_US-lessac-medium.onnx",
        "listen_during_tasks": True,
        "listen_during_tts": True,
        "max_command_seconds": 60,
    },
    "wake_word": {
        "models_dir": "models/openwakeword",
        "model_file": "hey_jarvis_v0.1.onnx",
        "melspectrogram_file": "melspectrogram.onnx",
        "embedding_file": "embedding_model.onnx",
        "threshold": 0.4,
    },
    "browser": {
        "engine": "chromium",
        "profile_dir": "data/browser-profile",
        "headless": False,
        "action_timeout_ms": 15000,
        "max_agent_steps": 25,
        "max_snapshot_elements": 120,
    },
    "files": {
        "allowed_roots": [
            "~/Downloads/Jarvis 2.0",
            "~/Documents",
            "~/Desktop",
        ],
        "default_output": "~/Downloads/Jarvis 2.0",
        "max_read_bytes": 512000,
    },
    "research": {
        "searxng_url": "http://127.0.0.1:8080",
        "max_sources": 4,
        "fetch_timeout_seconds": 15,
    },
    "memory": {
        "database": "logs/jarvis_memory.db",
        "vector_search": True,
        "embedding_model": "nomic-embed-text",
    },
    "vision": {
        "model": "moondream",
        "min_available_memory_mb": 1536,
    },
    "agent": {
        "max_steps_per_task": 25,
        "max_transient_retries": 2,
        "max_repeat_failures": 3,
        "min_available_memory_mb": 1536,
        "confirm_actions": [
            "file_overwrite",
            "file_delete",
            "file_move_overwrite",
            "git_push",
            "pull_request_create",
            "form_submission_with_external_effect",
        ],
    },
}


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


def load_config(config_path: Optional[str | os.PathLike] = None) -> Dict[str, Any]:
    """Load config/jarvis.yaml merged over safe defaults."""
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    data: Dict[str, Any] = {}
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            loaded = yaml.safe_load(f)
            if isinstance(loaded, dict):
                data = loaded
    return _deep_merge(DEFAULT_CONFIG, data)


def get_allowed_roots(config: Optional[Dict[str, Any]] = None) -> List[Path]:
    """Return resolved allowed file roots from configuration."""
    cfg = config if config is not None else load_config()
    raw_roots = cfg.get("files", {}).get("allowed_roots", DEFAULT_CONFIG["files"]["allowed_roots"])
    return [resolve_path(p) for p in raw_roots]


def get_default_output_dir(config: Optional[Dict[str, Any]] = None) -> Path:
    """Return resolved default output directory from configuration."""
    cfg = config if config is not None else load_config()
    raw = cfg.get("files", {}).get("default_output", DEFAULT_CONFIG["files"]["default_output"])
    return resolve_path(raw)


def get_confirm_actions(config: Optional[Dict[str, Any]] = None) -> set[str]:
    cfg = config if config is not None else load_config()
    return set(cfg.get("agent", {}).get("confirm_actions", DEFAULT_CONFIG["agent"]["confirm_actions"]))
