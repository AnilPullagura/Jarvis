"""Local startup dependency checker (Phase 0.5, no hosted AI calls)."""

from __future__ import annotations

import http.client
import importlib.util
import json
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from jarvis2.config import load_config, resolve_path


@dataclass
class CheckRow:
    name: str
    passed: bool
    detail: str
    required: bool = True


@dataclass
class DependencyReport:
    ok: bool = True
    missing_packages: List[str] = field(default_factory=list)
    missing_models: List[str] = field(default_factory=list)
    missing_ollama_models: List[str] = field(default_factory=list)
    missing_binaries: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    rows: List[CheckRow] = field(default_factory=list)
    ollama_reachable: bool = False
    installed_ollama_models: List[str] = field(default_factory=list)
    free_disk_gb: float = 0.0

    def format_summary(self) -> str:
        lines: List[str] = []
        if self.rows:
            width = max(len(r.name) for r in self.rows)
            for r in self.rows:
                status = "PASS" if r.passed else ("FAIL" if r.required else "WARN")
                lines.append(f"[{status}] {r.name.ljust(width)}  {r.detail}")
        else:
            if not self.ollama_reachable:
                lines.append("MISSING SERVICE: Ollama")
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
        return "\n".join(lines) if lines else "All local dependencies and models are ready."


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
    if want == "llama3.2:3b" and inst == "llama3.2:latest":
        return True
    return False


def _http_get_json(url: str, timeout: float = 3.0) -> tuple[bool, Any]:
    parsed = urlparse(url)
    hostname = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or "/"
    conn_cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(hostname, port, timeout=timeout)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        if resp.status != 200:
            return False, None
        return True, json.loads(resp.read().decode("utf-8"))
    except Exception:
        return False, None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _query_ollama_models(host: str, timeout: float = 3.0) -> tuple[bool, List[str]]:
    ok, data = _http_get_json(f"{host.rstrip('/')}/api/tags", timeout=timeout)
    if not ok or not isinstance(data, dict):
        return False, []
    return True, [m.get("name", "") for m in data.get("models", []) if m.get("name")]


def _find_playwright_chromium() -> Optional[Path]:
    local_app_data = Path.home() / "AppData" / "Local" / "ms-playwright"
    if local_app_data.exists():
        for exe in local_app_data.rglob("chrome.exe"):
            return exe
    linux_cache = Path.home() / ".cache" / "ms-playwright"
    if linux_cache.exists():
        for exe in linux_cache.rglob("chrome"):
            if exe.is_file():
                return exe
    return None


def find_ffmpeg_binary() -> Optional[str]:
    on_path = shutil.which("ffmpeg")
    if on_path:
        return on_path
    local_pw = Path.home() / "AppData" / "Local" / "ms-playwright"
    if local_pw.exists():
        for exe in local_pw.rglob("ffmpeg*.exe"):
            return str(exe)
    return None


def check_local_dependencies(
    config: Optional[Dict[str, Any]] = None,
    check_ollama: bool = True,
) -> DependencyReport:
    cfg = config if config is not None else load_config()
    report = DependencyReport()

    # 1. Python packages
    for mod_name, pkg_name in REQUIRED_IMPORTS.items():
        present = importlib.util.find_spec(mod_name) is not None
        if not present:
            report.missing_packages.append(pkg_name)
            report.rows.append(CheckRow(f"pkg:{pkg_name}", False, "not installed", required=True))
    if not report.missing_packages:
        report.rows.append(CheckRow("python_packages", True, f"all {len(REQUIRED_IMPORTS)} installed"))

    # 2. Wake-word local ONNX files
    ww_cfg = cfg.get("wake_word", {})
    ww_dir = resolve_path(ww_cfg.get("models_dir", "models/openwakeword"))
    ww_missing = []
    for key in ("model_file", "melspectrogram_file", "embedding_file"):
        fname = ww_cfg.get(key)
        if fname and not (ww_dir / fname).exists():
            ww_missing.append(str(ww_dir / fname))
            report.missing_models.append(f"openWakeWord model ({ww_dir / fname})")
    report.rows.append(
        CheckRow("wake_word_models", not ww_missing, "ready" if not ww_missing else f"missing: {', '.join(ww_missing)}")
    )

    # 3. Whisper local model directory
    stt_cfg = cfg.get("speech", {})
    stt_model = stt_cfg.get("stt_model", "base")
    stt_dir = resolve_path(stt_cfg.get("stt_model_dir", "models/whisper"))
    has_local_whisper = stt_dir.exists() and any(stt_dir.iterdir())
    hf_cache = Path.home() / ".cache" / "huggingface" / "hub"
    has_hf_whisper = hf_cache.exists() and any(stt_model in p.name for p in hf_cache.glob("*whisper*"))
    if not (has_local_whisper or has_hf_whisper):
        report.missing_models.append(f"faster-whisper '{stt_model}' model ({stt_dir})")
        report.rows.append(CheckRow("whisper_model", False, f"missing ({stt_dir})", required=False))
    else:
        report.rows.append(CheckRow("whisper_model", True, f"'{stt_model}' available"))

    # 4. Piper voice model
    piper_voice = resolve_path(stt_cfg.get("piper_voice_path", "models/piper/en_US-lessac-medium.onnx"))
    if not piper_voice.exists():
        report.missing_models.append(f"Piper voice model ({piper_voice})")
        report.rows.append(CheckRow("piper_voice", False, f"missing ({piper_voice}); Windows Speech fallback active", required=False))
    else:
        report.rows.append(CheckRow("piper_voice", True, str(piper_voice)))

    # 5. Playwright Chromium
    chromium = _find_playwright_chromium()
    if chromium is None:
        report.missing_binaries.append("Playwright Chromium (run: python -m playwright install chromium)")
        report.rows.append(CheckRow("playwright_chromium", False, "run: python -m playwright install chromium"))
    else:
        report.rows.append(CheckRow("playwright_chromium", True, str(chromium)))

    # 6. ffmpeg / ffprobe
    ffmpeg_bin = find_ffmpeg_binary()
    ffprobe_bin = shutil.which("ffprobe")
    if ffmpeg_bin:
        report.rows.append(CheckRow("ffmpeg", True, ffmpeg_bin))
    else:
        report.warnings.append("ffmpeg not found on PATH (needed for screen recording/remux)")
        report.rows.append(CheckRow("ffmpeg", False, "not found on PATH", required=False))
    if ffprobe_bin:
        report.rows.append(CheckRow("ffprobe", True, ffprobe_bin))
    else:
        report.warnings.append("ffprobe not found on PATH (needed for recording QA)")
        report.rows.append(CheckRow("ffprobe", False, "not found on PATH", required=False))

    # 7. Free disk space check
    rec_cfg = cfg.get("recording", {})
    min_free_gb = float(rec_cfg.get("min_free_gb", 10.0))
    disk_target = resolve_path(rec_cfg.get("root", "~/Downloads/Jarvis 2.0/Courses"))
    while not disk_target.exists() and disk_target != disk_target.parent:
        disk_target = disk_target.parent
    usage = shutil.disk_usage(disk_target)
    free_gb = usage.free / (1024 ** 3)
    report.free_disk_gb = round(free_gb, 2)
    disk_ok = free_gb >= min_free_gb
    report.rows.append(CheckRow("disk_space", disk_ok, f"{free_gb:.1f} GB free (min {min_free_gb:.1f} GB)"))
    if not disk_ok:
        report.warnings.append(f"Low disk space: {free_gb:.1f} GB free < {min_free_gb:.1f} GB")

    # 8. CDP port check if browser.mode == cdp
    b_cfg = cfg.get("browser", {})
    if b_cfg.get("mode") == "cdp":
        cdp_url = str(b_cfg.get("cdp_url", "http://127.0.0.1:9222")).rstrip("/")
        cdp_ok, _ = _http_get_json(f"{cdp_url}/json/version", timeout=2.0)
        report.rows.append(
            CheckRow("browser_cdp", cdp_ok, cdp_url if cdp_ok else f"unreachable ({cdp_url})")
        )
        if not cdp_ok:
            report.warnings.append(f"CDP browser not reachable at {cdp_url}")

    # 9. Ollama service & models
    if check_ollama:
        llm_cfg = cfg.get("llm", {})
        host = llm_cfg.get("host", "http://127.0.0.1:11434")
        reachable, installed = _query_ollama_models(host)
        report.ollama_reachable = reachable
        report.installed_ollama_models = installed
        report.rows.append(
            CheckRow("ollama_service", reachable, f"{host} ({len(installed)} models)" if reachable else f"unreachable ({host})")
        )
        if reachable:
            embed_model = cfg.get("memory", {}).get("embedding_model", "nomic-embed-text")
            has_embed = any(_model_name_matches(i, embed_model) for i in installed)
            report.rows.append(CheckRow("ollama_embed_model", has_embed, embed_model))
            if not has_embed:
                report.missing_ollama_models.append(embed_model)

            primary_model = llm_cfg.get("profiles", {}).get("executor", {}).get("model", llm_cfg.get("model", "qwen3.5:4b"))
            has_primary = any(_model_name_matches(i, primary_model) for i in installed)
            if not has_primary:
                fb_model = llm_cfg.get("fallback_profiles", {}).get("executor", {}).get("model", "qwen3:4b-instruct")
                has_fb = any(_model_name_matches(i, fb_model) for i in installed)
                if has_fb:
                    report.warnings.append(f"Primary model '{primary_model}' missing; fallback '{fb_model}' present")
                    report.rows.append(CheckRow("ollama_executor_model", True, f"fallback '{fb_model}' active", required=False))
                else:
                    report.warnings.append(f"Configured model '{primary_model}' not pulled (installed: {', '.join(installed)})")
                    report.rows.append(CheckRow("ollama_executor_model", False, f"'{primary_model}' not pulled (installed: {', '.join(installed)})", required=False))
            else:
                report.rows.append(CheckRow("ollama_executor_model", True, primary_model))
        else:
            report.ok = False

    if (
        report.missing_packages
        or report.missing_ollama_models
        or report.missing_binaries
        or not disk_ok
    ):
        report.ok = False

    return report


def main() -> None:
    report = check_local_dependencies(check_ollama=True)
    print(report.format_summary())
    sys.exit(0 if report.ok else 1)


if __name__ == "__main__":
    main()
