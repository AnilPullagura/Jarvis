"""Local startup dependency checker (no hosted AI calls)."""

from __future__ import annotations

import http.client
import importlib.util
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from jarvis2.config import load_config, resolve_path


@dataclass
class DependencyReport:
    ok: bool = True
    missing_packages: List[str] = field(default_factory=list)
    missing_models: List[str] = field(default_factory=list)
    missing_ollama_models: List[str] = field(default_factory=list)
    missing_binaries: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    ollama_reachable: bool = False
    installed_ollama_models: List[str] = field(default_factory=list)

    def format_summary(self) -> str:
        lines: List[str] = []
        if not self.ollama_reachable:
            lines.append("MISSING SERVICE: Ollama (expected at configured local host)")
        for item in self.missing_packages:
            lines.append(f"MISSING PACKAGE: {item}")
        for item in self.missing_models:
            lines.append(f"MISSING LOCAL MODEL: {item}")
        for item in self.missing_ollama_models:
            lines.append(f"MISSING OLLAMA MODEL: {item}")
        for item in self.missing_binaries:
            lines.append(f"MISSING BINARY: {item}")
        for item in self.warnings:
            lines.append(f"WARNING: {item}")
        if not lines:
            lines.append("All local dependencies and models are ready.")
        return "\n".join(lines)


REQUIRED_IMPORTS = {
    "playwright": "playwright",
    "pydantic": "pydantic",
    "yaml": "pyyaml",
    "sqlite_vec": "sqlite-vec",
    "faster_whisper": "faster-whisper",
    "piper": "piper-tts",
    "ollama": "ollama",
    "openwakeword": "openwakeword",
    "onnxruntime": "onnxruntime",
    "bs4": "beautifulsoup4",
    "readability": "readability-lxml",
    "lxml": "lxml",
    "mss": "mss",
    "psutil": "psutil",
    "websockets": "websockets",
    "requests": "requests",
}


def _model_name_matches(installed: str, wanted: str) -> bool:
    inst = installed.lower()
    want = wanted.lower()
    if inst == want:
        return True
    if ":" not in want and inst == f"{want}:latest":
        return True
    # Treat llama3.2:latest as matching llama3.2:3b only when checking fallback warning;
    # keep strict match for exact reporting.
    if want == "llama3.2:3b" and inst == "llama3.2:latest":
        return True
    return False


def _query_ollama_models(host: str, timeout: float = 3.0) -> tuple[bool, List[str]]:
    parsed = urlparse(host)
    hostname = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    conn_cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(hostname, port, timeout=timeout)
    try:
        conn.request("GET", "/api/tags")
        resp = conn.getresponse()
        if resp.status != 200:
            return False, []
        data = json.loads(resp.read().decode("utf-8"))
        models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
        return True, models
    except Exception:
        return False, []
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _find_playwright_chromium() -> Optional[Path]:
    """Check whether Playwright Chromium executable exists locally."""
    candidates: List[Path] = []
    local_app_data = Path.home() / "AppData" / "Local" / "ms-playwright"
    if local_app_data.exists():
        for exe in local_app_data.rglob("chrome.exe"):
            candidates.append(exe)
    linux_cache = Path.home() / ".cache" / "ms-playwright"
    if linux_cache.exists():
        for exe in linux_cache.rglob("chrome"):
            if exe.is_file():
                candidates.append(exe)
    return candidates[0] if candidates else None


def check_local_dependencies(
    config: Optional[Dict[str, Any]] = None,
    check_ollama: bool = True,
) -> DependencyReport:
    """Inspect local packages, models, and browser binaries without contacting hosted AI services."""
    cfg = config if config is not None else load_config()
    report = DependencyReport()

    # 1. Required Python packages (spec lookup only; no heavy imports)
    for mod_name, pkg_name in REQUIRED_IMPORTS.items():
        if importlib.util.find_spec(mod_name) is None:
            report.missing_packages.append(pkg_name)

    # 2. Wake-word local ONNX files
    ww_cfg = cfg.get("wake_word", {})
    ww_dir = resolve_path(ww_cfg.get("models_dir", "models/openwakeword"))
    for key in ("model_file", "melspectrogram_file", "embedding_file"):
        fname = ww_cfg.get(key)
        if fname:
            expected = ww_dir / fname
            if not expected.exists():
                report.missing_models.append(f"openWakeWord model ({expected})")

    # 3. Whisper local model directory (soft check if HuggingFace cache exists)
    stt_cfg = cfg.get("speech", {})
    stt_model = stt_cfg.get("stt_model", "base")
    stt_dir = resolve_path(stt_cfg.get("stt_model_dir", "models/whisper"))
    has_local_whisper = stt_dir.exists() and any(stt_dir.iterdir())
    if not has_local_whisper:
        hf_cache = Path.home() / ".cache" / "huggingface" / "hub"
        has_hf_whisper = hf_cache.exists() and any(
            stt_model in p.name for p in hf_cache.glob("*whisper*")
        )
        if not has_hf_whisper:
            report.missing_models.append(f"faster-whisper '{stt_model}' model ({stt_dir})")

    # 4. Piper voice model
    piper_voice = resolve_path(stt_cfg.get("piper_voice_path", "models/piper/en_US-lessac-medium.onnx"))
    if not piper_voice.exists():
        report.missing_models.append(f"Piper voice model ({piper_voice})")

    # 5. Playwright Chromium binary
    if _find_playwright_chromium() is None:
        report.missing_binaries.append("Playwright Chromium (run: python -m playwright install chromium)")

    # 6. Local Ollama service and models
    if check_ollama:
        llm_cfg = cfg.get("llm", {})
        host = llm_cfg.get("host", "http://127.0.0.1:11434")
        reachable, installed = _query_ollama_models(host)
        report.ollama_reachable = reachable
        report.installed_ollama_models = installed
        if reachable:
            required_ollama = [
                llm_cfg.get("model", "llama3.2:3b"),
                cfg.get("memory", {}).get("embedding_model", "nomic-embed-text"),
            ]
            for wanted in required_ollama:
                if not any(_model_name_matches(inst, wanted) for inst in installed):
                    report.missing_ollama_models.append(wanted)
            vision_model = cfg.get("vision", {}).get("model", "moondream")
            if not any(_model_name_matches(inst, vision_model) for inst in installed):
                report.warnings.append(
                    f"Optional vision model '{vision_model}' not pulled (run: ollama pull {vision_model})"
                )
        else:
            report.ok = False

    if (
        report.missing_packages
        or report.missing_models
        or report.missing_ollama_models
        or report.missing_binaries
    ):
        report.ok = False

    return report
