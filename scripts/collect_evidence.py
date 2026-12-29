"""Collect raw Plan v3 Evidence Pack (D1-D7) into docs/evidence/<YYYY-MM-DD>/ (Plan v3 Part D).

Refuses to run on a dirty git tree unless --allow-dirty is passed (and then records git.diff).
"""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import List

import psutil

ROOT = Path(__file__).resolve().parents[1]


def _run(cmd: List[str], *, cwd: Path = ROOT, timeout: int = 120) -> str:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
        out = proc.stdout or ""
        if proc.stderr:
            out += ("\n--- STDERR ---\n" + proc.stderr)
        if proc.returncode != 0:
            out += f"\n[exit_code={proc.returncode}]"
        return out.strip() + "\n"
    except Exception as exc:
        return f"[command_failed: {cmd} -> {exc}]\n"


def _copy_if_exists(src: Path, dst: Path) -> bool:
    if not src.exists():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return True


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def collect(out_dir: Path, *, allow_dirty: bool = False, skip_pytest: bool = False) -> int:
    status_out = _run(["git", "status", "--short"]).strip()
    is_dirty = bool(status_out)
    if is_dirty and not allow_dirty:
        print("ERROR: Working tree is dirty. Commit changes first or pass --allow-dirty.", file=sys.stderr)
        print(status_out, file=sys.stderr)
        return 2

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "scenarios").mkdir(parents=True, exist_ok=True)
    (out_dir / "prompts").mkdir(parents=True, exist_ok=True)

    # D2: git.txt (+ git.diff if dirty)
    git_txt = (
        "=== git rev-parse HEAD ===\n"
        + _run(["git", "rev-parse", "HEAD"])
        + "\n=== git log --oneline -20 ===\n"
        + _run(["git", "log", "--oneline", "-20"])
        + "\n=== git status --short ===\n"
        + (status_out + "\n" if status_out else "(clean)\n")
    )
    (out_dir / "git.txt").write_text(git_txt, encoding="utf-8")
    if is_dirty:
        diff_text = _run(["git", "diff"])
        (out_dir / "git.diff").write_text(diff_text, encoding="utf-8")

    # D1: env.txt
    ollama_env = {k: v for k, v in os.environ.items() if k.startswith("OLLAMA_")}
    vm = psutil.virtual_memory()
    env_txt = (
        f"collected_at: {time.strftime('%Y-%m-%d %H:%M:%S %z')}\n"
        f"os: {platform.platform()}\n"
        f"cpu: {platform.processor()}\n"
        f"physical_cores: {psutil.cpu_count(logical=False)}\n"
        f"logical_cores: {psutil.cpu_count(logical=True)}\n"
        f"ram_total_gb: {round(vm.total / (1024**3), 2)}\n"
        f"ram_available_gb: {round(vm.available / (1024**3), 2)}\n"
        f"python: {sys.version}\n"
        f"OLLAMA_* env vars: {ollama_env}\n\n"
        "=== ollama --version ===\n"
        + _run(["ollama", "--version"], timeout=15)
        + "\n=== ollama list ===\n"
        + _run(["ollama", "list"], timeout=15)
        + "\n=== ollama ps ===\n"
        + _run(["ollama", "ps"], timeout=15)
        + "\n=== pip freeze ===\n"
        + _run([sys.executable, "-m", "pip", "freeze"], timeout=30)
    )
    (out_dir / "env.txt").write_text(env_txt, encoding="utf-8")

    # D3: tests.txt
    if not skip_pytest:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT / "src")
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "tests", "-v"],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=300,
            encoding="utf-8",
            errors="replace",
        )
        tests_out = (proc.stdout or "") + (("\n--- STDERR ---\n" + proc.stderr) if proc.stderr else "")
        tests_out += f"\n[exit_code={proc.returncode}]\n"
        (out_dir / "tests.txt").write_text(tests_out, encoding="utf-8")

    # D4, D5, D7: raw log slices
    manifest_lines = []
    for name in ("traces.jsonl", "llm_calls.jsonl", "session_context.jsonl"):
        src = ROOT / "logs" / name
        dst = out_dir / name
        if _copy_if_exists(src, dst):
            manifest_lines.append(f"{name}: {src} sha256={_sha256(dst)} bytes={dst.stat().st_size}")
        else:
            manifest_lines.append(f"{name}: MISSING ({src})")

    # D6: copy prompt dumps (up to 20 most recent)
    prompts_src = ROOT / "logs" / "prompts"
    if prompts_src.exists():
        files = sorted(prompts_src.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:20]
        for pf in files:
            _copy_if_exists(pf, out_dir / "prompts" / pf.name)
        manifest_lines.append(f"prompts/: copied {len(files)} file(s) from {prompts_src}")
    else:
        manifest_lines.append(f"prompts/: MISSING ({prompts_src})")

    (out_dir / "manifest.txt").write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")
    print(f"Evidence collected into: {out_dir}")
    return 0


def main() -> int:
    today = time.strftime("%Y-%m-%d")
    parser = argparse.ArgumentParser(description="Collect Plan v3 raw evidence pack.")
    parser.add_argument("--out", type=str, default=str(ROOT / "docs" / "evidence" / today))
    parser.add_argument("--allow-dirty", action="store_true")
    parser.add_argument("--skip-pytest", action="store_true")
    args = parser.parse_args()
    return collect(Path(args.out), allow_dirty=args.allow_dirty, skip_pytest=args.skip_pytest)


if __name__ == "__main__":
    raise SystemExit(main())
