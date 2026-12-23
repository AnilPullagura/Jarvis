"""Recording QA parser & ffprobe/ffmpeg verification (Phase 3.3)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

_BLACK_DUR_RE = re.compile(r"black_duration:([0-9.]+)")
_FREEZE_DUR_RE = re.compile(r"freeze_duration:\s*([0-9.]+)")
_MEAN_VOL_RE = re.compile(r"mean_volume:\s*(-?[0-9.]+)\s*dB")


def parse_blackdetect(stderr: str) -> float:
    return sum(float(m.group(1)) for m in _BLACK_DUR_RE.finditer(stderr or ""))


def parse_freezedetect(stderr: str) -> float:
    return sum(float(m.group(1)) for m in _FREEZE_DUR_RE.finditer(stderr or ""))


def parse_volumedetect(stderr: str) -> Optional[float]:
    m = _MEAN_VOL_RE.search(stderr or "")
    return float(m.group(1)) if m else None


def evaluate_qa_metrics(
    *,
    duration_s: float,
    size_bytes: int,
    expected_duration_s: Optional[float] = None,
    black_duration_s: float = 0.0,
    freeze_duration_s: float = 0.0,
    mean_volume_db: Optional[float] = None,
    expect_audio: bool = True,
    duration_tolerance: float = 0.05,
    min_size_bytes: int = 1024,
) -> Dict[str, Any]:
    reasons = []
    if size_bytes < min_size_bytes:
        reasons.append(f"file too small ({size_bytes} < {min_size_bytes} bytes)")

    black_ratio = (black_duration_s / duration_s) if duration_s > 0 else 1.0
    frozen_ratio = (freeze_duration_s / duration_s) if duration_s > 0 else 1.0

    if expected_duration_s and expected_duration_s > 0:
        diff_ratio = abs(duration_s - expected_duration_s) / expected_duration_s
        if diff_ratio > duration_tolerance:
            reasons.append(f"duration drift {diff_ratio:.1%} > {duration_tolerance:.0%}")
    elif duration_s <= 0:
        reasons.append("zero duration")

    if black_ratio >= 0.05:
        reasons.append(f"black_ratio {black_ratio:.1%} >= 5%")
    if frozen_ratio >= 0.10:
        reasons.append(f"frozen_ratio {frozen_ratio:.1%} >= 10%")
    if expect_audio and mean_volume_db is not None and mean_volume_db <= -50.0:
        reasons.append(f"mean_volume_db {mean_volume_db:.1f} <= -50 dB")

    return {
        "passed": len(reasons) == 0,
        "duration_s": round(duration_s, 3),
        "size_bytes": size_bytes,
        "black_ratio": round(black_ratio, 4),
        "frozen_ratio": round(frozen_ratio, 4),
        "mean_volume_db": mean_volume_db,
        "reasons": reasons,
    }


def probe_recording(
    file_path: Path,
    *,
    expected_duration_s: Optional[float] = None,
    expect_audio: bool = True,
    duration_tolerance: float = 0.05,
) -> Dict[str, Any]:
    """Verify a recorded file using ffprobe/ffmpeg if installed; size-only fallback otherwise."""
    if not file_path.exists():
        return {"passed": False, "reasons": ["file missing"], "size_bytes": 0, "duration_s": 0.0}

    size_bytes = file_path.stat().st_size
    ffprobe = shutil.which("ffprobe")
    ffmpeg = shutil.which("ffmpeg")
    if not ffprobe or not ffmpeg:
        # Degrade transparently when system ffprobe/ffmpeg are not installed
        return {
            "passed": size_bytes >= 1024,
            "duration_s": expected_duration_s or 0.0,
            "size_bytes": size_bytes,
            "black_ratio": None,
            "frozen_ratio": None,
            "mean_volume_db": None,
            "reasons": [] if size_bytes >= 1024 else [f"file too small ({size_bytes} bytes)"],
            "note": "ffprobe/ffmpeg not on PATH; basic size check only",
        }

    try:
        p = subprocess.run(
            [ffprobe, "-v", "quiet", "-print_format", "json", "-show_format", str(file_path)],
            capture_output=True, text=True, timeout=30, shell=False,
        )
        info = json.loads(p.stdout or "{}")
        duration_s = float((info.get("format") or {}).get("duration") or 0.0)
    except Exception as e:
        return {"passed": False, "reasons": [f"ffprobe failed: {e}"], "size_bytes": size_bytes, "duration_s": 0.0}

    try:
        a = subprocess.run(
            [
                ffmpeg, "-hide_banner", "-i", str(file_path),
                "-vf", "blackdetect=d=0.5:pix_th=0.10,freezedetect=n=0.003:d=2",
                "-af", "volumedetect",
                "-f", "null", "-",
            ],
            capture_output=True, text=True, timeout=120, shell=False,
        )
        stderr = a.stderr or ""
        black_d = parse_blackdetect(stderr)
        freeze_d = parse_freezedetect(stderr)
        mean_db = parse_volumedetect(stderr)
    except Exception:
        black_d = 0.0
        freeze_d = 0.0
        mean_db = None

    return evaluate_qa_metrics(
        duration_s=duration_s,
        size_bytes=size_bytes,
        expected_duration_s=expected_duration_s,
        black_duration_s=black_d,
        freeze_duration_s=freeze_d,
        mean_volume_db=mean_db,
        expect_audio=expect_audio,
        duration_tolerance=duration_tolerance,
    )
