"""Recovery coordinator, playbook lookup/promotion, and failure bundles (Phase 2.6, 2.18, 5.7)."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from jarvis2.cognition.task_engine.blockers import Blocker
from jarvis2.config import resolve_path
from jarvis2.core.diagnostics import redact_sensitive


def write_failure_bundle(
    root_task_id: str,
    node_id: str,
    *,
    blocker: Optional[Blocker] = None,
    screenshots: Optional[List[bytes]] = None,
    dom_outline: str = "",
    journal_rows: Optional[List[Dict[str, Any]]] = None,
    last_llm_exchange: Optional[Dict[str, Any]] = None,
    base_dir: Optional[Path] = None,
) -> Path:
    """Write a redacted failure bundle under logs/failures/<task>/<node>/ (G24)."""
    root = base_dir or resolve_path("logs/failures")
    bundle_dir = root / root_task_id[:32] / node_id[:32]
    bundle_dir.mkdir(parents=True, exist_ok=True)

    meta = {
        "timestamp": time.time(),
        "root_task_id": root_task_id,
        "node_id": node_id,
        "blocker": (
            {
                "type": blocker.blocker_type,
                "detail": blocker.detail,
                "recovery_order": blocker.recovery_order,
            }
            if blocker
            else None
        ),
        "journal_rows": redact_sensitive(journal_rows or []),
        "last_llm": redact_sensitive(last_llm_exchange or {}),
    }
    (bundle_dir / "failure.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")

    if dom_outline:
        (bundle_dir / "dom_outline.txt").write_text(dom_outline[:20000], encoding="utf-8")

    for idx, raw in enumerate((screenshots or [])[-3:], start=1):
        (bundle_dir / f"screen_{idx}.jpg").write_bytes(raw)

    return bundle_dir


class RecoveryCoordinator:
    """Tries matching host playbooks before LLM diagnosis and tracks playbook outcomes."""

    def __init__(self, memory_layer=None, max_recoveries_per_node: int = 5):
        self.memory = memory_layer
        self.max_recoveries_per_node = max_recoveries_per_node
        self._node_recovery_counts: Dict[str, int] = {}

    def can_recover(self, node_id: str) -> bool:
        return self._node_recovery_counts.get(node_id, 0) < self.max_recoveries_per_node

    def record_attempt(self, node_id: str) -> int:
        count = self._node_recovery_counts.get(node_id, 0) + 1
        self._node_recovery_counts[node_id] = count
        return count

    def find_matching_playbook(self, host: str, blocker: Blocker) -> Optional[Dict[str, Any]]:
        if self.memory is None or not host:
            return None
        return self.memory.find_playbook(host, blocker.blocker_type, min_successes=1)

    def promote_recovery(self, host: str, situation: str, steps: List[Dict[str, Any]]) -> Optional[str]:
        if self.memory is None or not host or not steps:
            return None
        return self.memory.save_or_promote_playbook(host, situation, steps)

    def record_playbook_result(self, playbook_id: str, success: bool) -> None:
        if self.memory is not None and playbook_id:
            self.memory.record_playbook_outcome(playbook_id, success)
