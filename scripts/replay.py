"""Offline trace replay/inspector for logs/traces.jsonl (Plan v2 E1)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRACE_PATH = ROOT / "logs" / "traces.jsonl"


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect/replay recorded Jarvis task traces")
    parser.add_argument("--file", type=Path, default=TRACE_PATH)
    parser.add_argument("--task-id", type=str, default=None)
    parser.add_argument("--limit", type=int, default=30)
    args = parser.parse_args()

    if not args.file.exists():
        print(f"No trace file found at {args.file}")
        return

    entries = []
    for line in args.file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if args.task_id and row.get("task_id") != args.task_id:
            continue
        entries.append(row)

    for row in entries[-args.limit :]:
        print(
            f"[{row.get('outcome','?').upper():6}] {str(row.get('tool','?')).ljust(22)} "
            f"{str(row.get('duration_ms','-')).rjust(7)}ms  "
            f"tokens={row.get('prompt_tokens','-')}  "
            f"rung={row.get('recovery_rung','-')}  "
            f"err={row.get('error') or ''}"
        )


if __name__ == "__main__":
    main()
