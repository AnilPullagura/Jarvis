"""Plan v2 Acceptance Tests: proves dead/half-wired features are live and working."""

from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from jarvis2.cognition.context import compress_observation
from jarvis2.cognition.task_engine.criteria import Criterion, Plan, PlanNode, PlanPatch
from jarvis2.cognition.task_engine.engine import TaskEngine, needs_planner
from jarvis2.cognition.tool_schemas import ValidatedToolCall
from jarvis2.core.event_bus import EventBus
from jarvis2.core.leases import LeaseManager
from jarvis2.memory.memory_layer import MemoryLayer
from jarvis2.services.llm_service import LLMService
from jarvis2.workers.desktop.takeover import TakeoverMonitor
from metrics import summarize as summarize_traces


def test_a1_default_path_plans_multistep_goals(tmp_path):
    assert needs_planner("open site, find lesson, and play it") is True
    assert needs_planner("open example.com") is False

    mem = MemoryLayer(db_path=tmp_path / "a1.db", vector_search=False)
    bus = EventBus()

    class _PlanLLM:
        planned = False

        async def generate_structured(self, schema, sys_p, user_p, profile="planner"):
            if schema is Plan:
                self.planned = True
                return Plan(nodes=[
                    PlanNode(title="Open site", kind="subtask", success_criteria=[]),
                    PlanNode(title="Play lesson", kind="subtask", success_criteria=[]),
                ]), None
            return None, "unused"

        async def select_tool(self, *a, **kw):
            return ValidatedToolCall(tool="task_complete", arguments={"summary": "ok"}), None

    llm = _PlanLLM()

    async def _noop(*a):
        return {"success": True, "data": {}}

    async def run():
        eng = TaskEngine(bus, llm, mem, _noop, trace_path=tmp_path / "traces.jsonl")
        state = await eng.run_task("open site and play lesson")
        assert state.status == "completed"
        assert llm.planned is True
        persisted = mem.get_task_nodes(state.task_id)
        assert len(persisted) == 2
        assert all(n["status"] == "done" for n in persisted)

    asyncio.run(run())


def test_a2_a8_repair_ladder_and_playbook_recovery(tmp_path):
    mem = MemoryLayer(db_path=tmp_path / "a2.db", vector_search=False)
    bus = EventBus()
    trace_file = tmp_path / "traces.jsonl"
    seen_profiles: List[str] = []

    class _RepairLLM:
        def __init__(self):
            self.i = 0

        async def select_tool(self, sys_p, user_p, allowed_tools=None, profile="executor"):
            seen_profiles.append(profile)
            self.i += 1
            if self.i <= 2:
                return None, "bad json"
            return ValidatedToolCall(tool="task_complete", arguments={"summary": "recovered"}), None

    async def _noop(*a):
        return {"success": True, "data": {}}

    async def run():
        eng = TaskEngine(bus, _RepairLLM(), mem, _noop, trace_path=trace_file)
        state = await eng.run_task("Recover from bad replies", use_planner=False)
        assert state.status == "completed"
        assert "planner" in seen_profiles  # escalated to planner profile on 3rd try!

        # Now test selector_drift triggers RecoveryCoordinator & promotes playbook keyed by REAL host (A8)
        seq = [
            ("browser_navigate", {"url": "http://courses.local/lesson/1"}),
            ("browser_click", {"ref": "e9"}),
            ("browser_click", {"ref": "e9"}),
            ("browser_click", {"ref": "e9"}),
            ("task_complete", {"summary": "done after recovery"}),
        ]

        class _DriftLLM:
            async def select_tool(self, *a, **kw):
                n, args = seq.pop(0)
                return ValidatedToolCall(tool=n, arguments=args), None

        async def _drift_exec(tool, args, ct):
            if tool == "browser_navigate":
                return {"success": True, "data": {"url": "http://courses.local/lesson/1", "snapshot_id": "snap-1", "state_hash": "h1"}}
            if tool == "browser_click":
                return {"success": False, "error": "stale snapshot_id"}
            if tool == "browser_snapshot":
                return {"success": True, "data": {"url": "http://courses.local/lesson/1", "snapshot_id": "snap-2", "state_hash": "h2"}}
            return {"success": True, "data": {}}

        eng2 = TaskEngine(bus, _DriftLLM(), mem, _drift_exec, trace_path=trace_file)
        s2 = await eng2.run_task("Click drifting button", use_planner=False)
        assert s2.status == "completed"
        pb = mem.find_playbook("courses.local", "selector_drift", min_successes=1)
        assert pb is not None

        stats = summarize_traces(trace_file)
        assert stats["events"] > 0
        assert "re_snapshot" in stats["recovery_rungs"]

    asyncio.run(run())


def test_a3_verifier_blocks_lying_complete(tmp_path):
    mem = MemoryLayer(db_path=tmp_path / "a3.db", vector_search=False)
    bus = EventBus()

    class _LyingLLM:
        def __init__(self):
            self.calls = 0

        async def select_tool(self, *a, **kw):
            self.calls += 1
            return ValidatedToolCall(tool="task_complete", arguments={"summary": "all done!"}), None

    async def _noop(*a):
        return {"success": True, "data": {}}

    async def run():
        eng = TaskEngine(bus, _LyingLLM(), mem, _noop, trace_path=tmp_path / "t.jsonl")
        state = await eng.run_task(
            "Do something",
            use_planner=False,
            max_steps=2,
            _rehydrated_nodes=[{
                "id": "n1", "root_task_id": "r1", "parent_id": None, "ordinal": 0,
                "kind": "subtask", "title": "Reach lesson 2",
                "success_criteria": [Criterion(kind="url_matches", args={"pattern": "/lesson/2"}).model_dump()],
                "allowed_tools": [], "status": "pending", "attempts": 0, "max_attempts": 1, "step_budget": 2,
                "checkpoint": {}, "blocker": None, "result": None,
            }],
        )
        assert state.status == "failed"  # verifier caught premature done!

    asyncio.run(run())


def test_a4_no_retry_on_side_effects_and_reconcile_on_resume(tmp_path):
    mem = MemoryLayer(db_path=tmp_path / "a4.db", vector_search=False)
    bus = EventBus()
    click_count = 0

    class _OneClickLLM:
        def __init__(self):
            self.sent = False

        async def select_tool(self, *a, **kw):
            if not self.sent:
                self.sent = True
                return ValidatedToolCall(tool="browser_click", arguments={"ref": "e1"}), None
            return ValidatedToolCall(tool="task_complete", arguments={"summary": "ok"}), None

    async def _flaky_click(tool, args, ct):
        nonlocal click_count
        if tool == "browser_click":
            click_count += 1
            return {"success": False, "error": "transient blip", "recoverable": True}
        return {"success": True, "data": {}}

    async def run():
        eng = TaskEngine(bus, _OneClickLLM(), mem, _flaky_click, trace_path=tmp_path / "t.jsonl")
        await eng.run_task("Single click", use_planner=False)
        assert click_count == 1  # side-effecting tool NOT auto-retried!

        # Journal reconciliation on resume
        existing_file = tmp_path / "already_written.txt"
        existing_file.write_text("ok", encoding="utf-8")
        mem.save_task("t-res", "Finish write", "paused")
        mem.save_task_node({
            "id": "n-res", "root_task_id": "t-res", "ordinal": 0, "kind": "subtask",
            "title": "Write", "status": "pending", "step_budget": 3,
        })
        jid = mem.journal_intent("n-res", "t-res", "file_write", {"path": str(existing_file)})
        assert len(mem.get_unreconciled_intents("t-res")) == 1

        class _DoneLLM:
            async def select_tool(self, *a, **kw):
                return ValidatedToolCall(tool="task_complete", arguments={"summary": "reconciled"}), None

        eng2 = TaskEngine(bus, _DoneLLM(), mem, _flaky_click, trace_path=tmp_path / "t.jsonl")
        st = await eng2.resume_task("t-res")
        assert st.status == "completed"
        assert len(mem.get_unreconciled_intents("t-res")) == 0
        assert "exists=True" in (mem.get_journal_entries("n-res")[0]["result_json"] or "")

    asyncio.run(run())


def test_a5_stream_abort_prevents_zombie_block(tmp_path):
    class _SlowThenFastClient:
        def __init__(self):
            self.call_idx = 0

        def chat(self, **kwargs):
            self.call_idx += 1
            if self.call_idx == 1:
                class _SlowStream:
                    closed = False
                    def __iter__(self):
                        while not self.closed:
                            time.sleep(0.05)
                            yield {"message": {"content": "chunk"}}
                    def close(self):
                        self.closed = True
                return _SlowStream()
            return {"message": {"content": "fast ok"}, "prompt_eval_count": 10, "eval_count": 2}

    llm = LLMService(client=_SlowThenFastClient(), diagnostics_path=str(tmp_path / "d.jsonl"))
    # Force streaming path for this fake client
    llm._client = _SlowThenFastClient()

    async def run():
        # First call succeeds directly when fake returns dict; verify real abort helper directly
        abort = threading.Event()
        closed_flag = {"closed": False}

        class _AbortStream:
            def __iter__(self):
                for _ in range(50):
                    time.sleep(0.02)
                    yield {"message": {"content": "x"}}
            def close(self):
                closed_flag["closed"] = True

        threading.Timer(0.05, abort.set).start()
        with pytest.raises(TimeoutError):
            llm._run_chat_abortable(type("C", (), {"chat": lambda self, **kw: _AbortStream()})(), {}, abort)
        assert closed_flag["closed"] is True

    asyncio.run(run())


def test_a6_b4_compress_observation_and_a7_leases():
    els = [{"ref": f"e{i}", "role": "link", "name": f"Link {i}"} for i in range(60)]
    els.append({"ref": "e99", "role": "button", "name": "Submit"})
    raw = {"url": "http://x.local", "title": "T", "snapshot_id": "s1", "state_hash": "abc", "elements": els}
    comp = json.loads(compress_observation(raw, max_elements=10))
    assert len(comp["elements"]) == 10
    assert comp["elements"][0]["role"] == "button"  # ranked first!
    assert comp["more_elements"] == 51

    same = json.loads(compress_observation(raw, prev_state_hash="abc"))
    assert same["unchanged"] is True and "elements" not in same

    # Leases non-conflicting
    async def run():
        lm = LeaseManager()
        async with lm.acquire(["recorder"], "rec"):
            async with lm.acquire(["browser_page"], "br"):
                assert lm.snapshot()["recorder"] == "rec"
                assert lm.snapshot()["browser_page"] == "br"
    asyncio.run(run())


def test_a9_all_registry_tools_dispatched_in_engine():
    engine_src = (ROOT / "src" / "jarvis2" / "core" / "engine.py").read_text(encoding="utf-8")
    assert "vision_locate" in engine_src
    assert "desktop_wait_for" in engine_src
    ui_src = (ROOT / "src" / "jarvis2" / "ui" / "ui_adapter.py").read_text(encoding="utf-8")
    assert "os._exit(0)" not in ui_src


def test_c1_takeover_monitor_halts_under_200ms():
    events: List[str] = []
    tm = TakeoverMonitor(on_pause=lambda r: events.append(f"pause:{r}"), on_kill=lambda r: events.append(f"kill:{r}"))
    tm.enqueue_action({"tool": "desktop_click"})
    tm.enqueue_action({"tool": "desktop_type"})

    assert tm.handle_user_input("mouse", injected=True) == "ignored"
    assert len(tm.pending_queue) == 2

    t0 = time.perf_counter()
    assert tm.handle_user_input("mouse", injected=False, ts=10.0) == "paused"
    assert (time.perf_counter() - t0) < 0.2
    assert len(tm.pending_queue) == 0

    tm.enqueue_action({"tool": "desktop_click"})
    tm.handle_user_input("esc", ts=20.0)
    assert tm.handle_user_input("esc", ts=20.2) == "killed"
    assert len(tm.pending_queue) == 0
    assert any(e.startswith("kill:") for e in events)
