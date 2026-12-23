"""Deterministic-first CriterionEvaluator / Verifier (Phase 2.4)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from jarvis2.cognition.task_engine.criteria import Criterion, JudgeVerdict


class CriterionEvaluator:
    """Evaluates explicit success criteria deterministically before falling back to LLM judge."""

    def __init__(self, llm_service=None):
        self.llm = llm_service
        self._handlers: Dict[str, Callable[[Dict[str, Any], Dict[str, Any]], Tuple[bool, str]]] = {
            "url_matches": self._check_url_matches,
            "text_present": self._check_text_present,
            "selector_visible": self._check_selector_visible,
            "media_state": self._check_media_state,
            "file_exists": self._check_file_exists,
            "file_min_size": self._check_file_min_size,
            "recorder_state": self._check_recorder_state,
        }

    def _check_url_matches(self, args: Dict[str, Any], ctx: Dict[str, Any]) -> Tuple[bool, str]:
        pat = str(args.get("pattern", ""))
        url = str(ctx.get("url", ""))
        ok = bool(pat and re.search(pat, url))
        return ok, f"url {url!r} {'matches' if ok else 'does not match'} {pat!r}"

    def _check_text_present(self, args: Dict[str, Any], ctx: Dict[str, Any]) -> Tuple[bool, str]:
        needle = str(args.get("text", "")).lower()
        hay = str(ctx.get("page_text", "") or ctx.get("last_observation", "")).lower()
        ok = bool(needle and needle in hay)
        return ok, f"text {needle!r} {'found' if ok else 'not found'}"

    def _check_selector_visible(self, args: Dict[str, Any], ctx: Dict[str, Any]) -> Tuple[bool, str]:
        sel = str(args.get("selector", ""))
        visible = set(ctx.get("visible_selectors") or [])
        ok = sel in visible
        return ok, f"selector {sel!r} visible={ok}"

    def _check_media_state(self, args: Dict[str, Any], ctx: Dict[str, Any]) -> Tuple[bool, str]:
        ms = ctx.get("media_state") or {}
        for k, v in args.items():
            if ms.get(k) != v:
                return False, f"media_state.{k}={ms.get(k)!r} != {v!r}"
        return True, "media_state matched"

    def _check_file_exists(self, args: Dict[str, Any], ctx: Dict[str, Any]) -> Tuple[bool, str]:
        p = Path(str(args.get("path", "")))
        ok = bool(str(p) and p.exists())
        return ok, f"file {p} exists={ok}"

    def _check_file_min_size(self, args: Dict[str, Any], ctx: Dict[str, Any]) -> Tuple[bool, str]:
        p = Path(str(args.get("path", "")))
        min_bytes = int(args.get("min_bytes", 1))
        ok = p.exists() and p.stat().st_size >= min_bytes
        sz = p.stat().st_size if p.exists() else 0
        return ok, f"file {p} size={sz} (min {min_bytes})"

    def _check_recorder_state(self, args: Dict[str, Any], ctx: Dict[str, Any]) -> Tuple[bool, str]:
        expected = str(args.get("state", "stopped"))
        actual = str(ctx.get("recorder_state", "stopped"))
        ok = actual == expected
        return ok, f"recorder_state={actual!r} expected={expected!r}"

    async def verify_all(
        self,
        criteria: List[Criterion],
        context: Dict[str, Any],
    ) -> Tuple[bool, List[str]]:
        if not criteria:
            return True, ["no explicit criteria"]
        reasons: List[str] = []
        all_ok = True
        for crit in criteria:
            if crit.kind == "llm_judge":
                if self.llm is None:
                    reasons.append("llm_judge skipped (no LLM)")
                    continue
                verdict, err = await self.llm.generate_structured(
                    JudgeVerdict,
                    "Verify whether the criterion is satisfied using only the provided observation.",
                    f"Criterion: {crit.args}\nObservation: {str(context.get('last_observation', ''))[:2000]}",
                    profile="verifier",
                )
                if verdict is None:
                    all_ok = False
                    reasons.append(f"llm_judge error: {err}")
                else:
                    if not verdict.passed:
                        all_ok = False
                    reasons.append(f"llm_judge={verdict.passed}: {verdict.reason}")
            else:
                handler = self._handlers.get(crit.kind)
                if handler is None:
                    all_ok = False
                    reasons.append(f"unknown criterion kind: {crit.kind}")
                else:
                    ok, msg = handler(crit.args, context)
                    if not ok:
                        all_ok = False
                    reasons.append(msg)
        return all_ok, reasons
