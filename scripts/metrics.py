"""Offline trace metrics summarizer for logs/traces.jsonl (Plan v2 E2)."""

from __future__ import annotations

import json
import statistics
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRACE_PATH = ROOT / "logs" / "traces.jsonl"


def summarize(path: Path = TRACE_PATH) -> dict:
    if not path.exists():
        return {"events": 0, "message": f"No trace file yet at {path}"}

    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue

    total = len(rows)
    ok_count = sum(1 for r in rows if r.get("outcome") == "ok")
    durations = [float(r["duration_ms"]) for r in rows if isinstance(r.get("duration_ms"), (int, float))]
    rungs = Counter(r.get("recovery_rung") for r in rows if r.get("recovery_rung"))
    tools = Counter(r.get("tool") for r in rows if r.get("tool"))
    return {
        "events": total,
        "success_rate": round(ok_count / total, 3) if total else 0.0,
        "median_duration_ms": round(statistics.median(durations), 2) if durations else 0.0,
        "top_tools": tools.most_common(10),
        "recovery_rungs": dict(rungs),
    }


if __name__ == "__main__":
    p = Path(sys.argv[1]) if len(sys.argv) > 1 else TRACE_PATH
    print(json.dumps(summarize(p), indent=2))
