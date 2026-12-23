"""Log/failure-bundle/screenshot retention & DB maintenance (Phase 9.6, G22)."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Dict, Optional

from jarvis2.config import load_config, resolve_path


def rotate_file(path: Path, max_mb: int = 50, max_files: int = 5) -> bool:
    if not path.exists():
        return False
    size_mb = path.stat().st_size / (1024 * 1024)
    if size_mb < max_mb:
        return False
    for idx in range(max_files - 1, 0, -1):
        src = path.with_suffix(f"{path.suffix}.{idx}")
        dst = path.with_suffix(f"{path.suffix}.{idx + 1}")
        if src.exists():
            src.replace(dst)
    path.replace(path.with_suffix(f"{path.suffix}.1"))
    return True


def prune_failure_bundles(failures_dir: Path, keep_last: int = 20) -> int:
    if not failures_dir.exists():
        return 0
    bundles = [p for p in failures_dir.iterdir() if p.is_dir()]
    bundles.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    removed = 0
    for old in bundles[keep_last:]:
        shutil.rmtree(old, ignore_errors=True)
        removed += 1
    return removed


def run_retention(config: Optional[Dict[str, Any]] = None, memory_layer=None) -> Dict[str, Any]:
    cfg = config if config is not None else load_config()
    ret = cfg.get("retention", {})
    rotated = rotate_file(
        resolve_path("logs/diagnostics.jsonl"),
        max_mb=int(ret.get("diagnostics_mb", 50)),
        max_files=int(ret.get("diagnostics_files", 5)),
    )
    pruned = prune_failure_bundles(resolve_path("logs/failures"), keep_last=int(ret.get("failure_bundles", 20)))
    return {"diagnostics_rotated": rotated, "failure_bundles_pruned": pruned}
