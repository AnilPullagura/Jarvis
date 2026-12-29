"""Compute raw per-profile/model latency table from D5 llm_calls.jsonl (Plan v3 Part E §4).

Usage:
  python scripts/latency_report.py logs/llm_calls.jsonl
  python scripts/latency_report.py docs/evidence/2026-12-29/llm_calls.jsonl --format markdown
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List


def _pct(values: List[float], p: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
    return round(s[idx], 2)


def _fmt(v: float | None) -> str:
    return "-" if v is None else f"{v:.1f}"


def compute_report(jsonl_path: Path) -> List[Dict[str, Any]]:
    groups: Dict[tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    if not jsonl_path.exists():
        return []
    with open(jsonl_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            key = (str(rec.get("profile", "unknown")), str(rec.get("model_resolved", "unknown")))
            groups[key].append(rec)

    rows: List[Dict[str, Any]] = []
    for (profile, model), recs in sorted(groups.items()):
        prompt_toks = [float(r["prompt_tokens"]) for r in recs if isinstance(r.get("prompt_tokens"), (int, float))]
        ttfts = [float(r["ttft_ms"]) for r in recs if isinstance(r.get("ttft_ms"), (int, float))]
        totals = [float(r["total_ms"]) for r in recs if isinstance(r.get("total_ms"), (int, float))]
        prefill_tps_vals = [
            float(r["prompt_tokens"]) / (float(r["prefill_ms"]) / 1000.0)
            for r in recs
            if isinstance(r.get("prompt_tokens"), (int, float))
            and isinstance(r.get("prefill_ms"), (int, float))
            and float(r["prefill_ms"]) > 0
        ]
        decode_tps_vals = [
            float(r["completion_tokens"]) / (float(r["decode_ms"]) / 1000.0)
            for r in recs
            if isinstance(r.get("completion_tokens"), (int, float))
            and isinstance(r.get("decode_ms"), (int, float))
            and float(r["decode_ms"]) > 0
        ]
        timeout_by_phase: Dict[str, int] = defaultdict(int)
        for r in recs:
            if r.get("outcome") in ("timeout", "LLM_SLOW") or r.get("timeout_phase"):
                phase = str(r.get("timeout_phase") or "unknown")
                timeout_by_phase[phase] += 1

        rows.append(
            {
                "profile": profile,
                "model": model,
                "n_calls": len(recs),
                "p50_prompt_tokens": _pct(prompt_toks, 50),
                "p95_prompt_tokens": _pct(prompt_toks, 95),
                "p50_ttft_ms": _pct(ttfts, 50),
                "p95_ttft_ms": _pct(ttfts, 95),
                "prefill_tps_p50": _pct(prefill_tps_vals, 50),
                "decode_tps_p50": _pct(decode_tps_vals, 50),
                "p50_total_ms": _pct(totals, 50),
                "p95_total_ms": _pct(totals, 95),
                "timeouts": sum(timeout_by_phase.values()),
                "timeouts_by_phase": dict(timeout_by_phase),
            }
        )
    return rows


def render_markdown(rows: List[Dict[str, Any]]) -> str:
    if not rows:
        return "No LLM call records found."
    lines = [
        "| profile | model | n_calls | p50/p95 prompt_tokens | p50/p95 ttft_ms | prefill_tps | decode_tps | p50/p95 total_ms | timeouts (by phase) |",
        "| --- | --- | ---: | --- | --- | ---: | ---: | --- | --- |",
    ]
    for r in rows:
        t_phase = (
            ", ".join(f"{k}:{v}" for k, v in sorted(r["timeouts_by_phase"].items()))
            if r["timeouts_by_phase"]
            else "none"
        )
        lines.append(
            f"| {r['profile']} | {r['model']} | {r['n_calls']} | "
            f"{_fmt(r['p50_prompt_tokens'])}/{_fmt(r['p95_prompt_tokens'])} | "
            f"{_fmt(r['p50_ttft_ms'])}/{_fmt(r['p95_ttft_ms'])} | "
            f"{_fmt(r['prefill_tps_p50'])} | {_fmt(r['decode_tps_p50'])} | "
            f"{_fmt(r['p50_total_ms'])}/{_fmt(r['p95_total_ms'])} | "
            f"{r['timeouts']} ({t_phase}) |"
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Compute raw latency table from D5 llm_calls.jsonl")
    parser.add_argument("path", type=str, help="Path to llm_calls.jsonl")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    args = parser.parse_args()

    rows = compute_report(Path(args.path))
    if args.format == "json":
        print(json.dumps(rows, indent=2))
    else:
        print(render_markdown(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
