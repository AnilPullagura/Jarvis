"""Safe recording path naming, slug sanitization, and disk guard (Phase 3.4)."""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import List, Optional

from jarvis2.config import get_allowed_roots, get_recording_root, load_config


def sanitize_slug(text: str, max_len: int = 60, fallback: str = "item") -> str:
    """Reject path traversal characters and produce a safe filesystem slug."""
    raw = (text or "").strip().lower()
    raw = raw.replace("..", " ").replace("/", " ").replace("\\", " ")
    slug = re.sub(r"[^a-z0-9]+", "-", raw).strip("-")
    slug = slug[:max_len].strip("-")
    return slug or fallback


def build_recording_path(
    course_slug: str,
    lesson_ordinal: int,
    lesson_title: str,
    *,
    recording_root: Optional[Path] = None,
    allowed_roots: Optional[List[Path]] = None,
    ext: str = ".mp4",
) -> Path:
    cfg = load_config()
    root = (recording_root or get_recording_root(cfg)).expanduser().resolve()
    allowed = [p.expanduser().resolve() for p in (allowed_roots or get_allowed_roots(cfg))]

    if not any(root.is_relative_to(ar) for ar in allowed):
        raise PermissionError(f"Recording root {root} must be inside allowed_roots.")

    c_slug = sanitize_slug(course_slug, fallback="course")
    l_slug = sanitize_slug(lesson_title, fallback="lesson")
    ext_clean = ext if ext.startswith(".") else f".{ext}"
    target = (root / c_slug / f"{int(lesson_ordinal):02d}-{l_slug}{ext_clean}").resolve()
    if not target.is_relative_to(root):
        raise PermissionError("Recording target escaped recording root.")
    return target


def check_disk_space_ok(target_dir: Path, min_free_gb: float = 10.0) -> tuple[bool, float]:
    probe = target_dir.expanduser().resolve()
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    free_gb = shutil.disk_usage(probe).free / (1024 ** 3)
    return free_gb >= min_free_gb, round(free_gb, 2)
