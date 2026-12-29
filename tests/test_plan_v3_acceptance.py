"""Plan v3 Acceptance Tests: SessionContext, FollowUpResolver, FastLane, ask_user reply,
timeout ladder (never escalates to 9B or fails for slowness), prefill abort, and report CI gate."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from jarvis2.cognition.commander import Commander
from jarvis2.cognition.fast_lane import match_fast_lane
from jarvis2.cognition.follow_up_resolver import FollowUpResolver
from jarvis2.cognition.session_context import SessionContext
from jarvis2.cognition.task_engine.engine import TaskEngine, select_default_tool_subset
from jarvis2.cognition.tool_schemas import ValidatedToolCall
from jarvis2.config import load_settings
from jarvis2.core.event_bus import Event, EventBus
from jarvis2.memory.memory_layer import MemoryLayer
from jarvis2.services.llm_service import LLMCallError, LLMService, SelectToolResult


def test_a1_a3_followup_same_tab_and_state_aware_tools(tmp_path):
    # Without browser alive, "play gaming video" picks media subset
    cold_tools = select_default_tool_subset("play gaming video", browser_alive=False)
    assert "youtube_play" in cold_tools

    # With browser alive, subset MUST include browser_snapshot & browser_click!
    warm_tools = select_default_tool_subset("play gaming video", browser_alive=True)
    for required in ("browser_snapshot", "browser_click", "browser_fill", "browser_press", "browser_scroll", "browser_wait_for"):
        assert required in warm_tools

    mem = MemoryLayer(db_path=tmp_path / "sess.db", vector_search=False)
    ctx = SessionContext(mem, ttl_minutes=30.0, log_path=tmp_path / "session_context.jsonl")
    ctx.update_browser(alive=True, url="http://mock.local/videos", title="Videos", snapshot_summary="First video button e1")

    resolver = FollowUpResolver()
    dec = resolver.resolve_sync("play the first video", ctx)
    assert dec.kind == "FOLLOWUP"
    assert dec.rule == "fresh_browser_page_verb"
    assert dec.needs_resnapshot is False
    assert "mock.local" in dec.ack

    # Closed browser -> NEW task (no stale-page assumptions)
    ctx.update_browser(alive=False)
    dec_closed = resolver.resolve_sync("play a video", ctx)
    assert dec_closed.kind == "NEW"

    # 31 minutes later -> stale TTL triggers needs_resnapshot=True
    ctx.update_browser(alive=True, url="http://mock.local/videos", title="Videos")
    dec_stale = resolver.resolve_sync("click next", ctx, now=time.time() + 31 * 60)
    assert dec_stale.kind == "FOLLOWUP"
    assert dec_stale.rule == "stale_browser_needs_resnapshot"
    assert dec_stale.needs_resnapshot is True

    # Persisted to SQLite across instances
    ctx_reloaded = SessionContext(mem, ttl_minutes=30.0, log_path=tmp_path / "session_context.jsonl")
    assert ctx_reloaded.active_browser.alive is True
    assert ctx_reloaded.active_browser.host == "mock.local"


def test_a4_ask_user_reply_reaches_next_prompt_and_capped(tmp_path):
    mem = MemoryLayer(db_path=tmp_path / "ask.db", vector_search=False)
    bus = EventBus()
    ctx = SessionContext(mem, log_path=tmp_path / "session.jsonl")
    seen_prompts: List[str] = []

    class _AskThenCheckLLM:
        def __init__(self):
            self.step = 0

        async def select_tool_with_outcome(self, sys_p, user_p, allowed_tools=None, profile="executor"):
            self.step += 1
            seen_prompts.append(user_p)
            if self.step == 1:
                return SelectToolResult(
                    validated=ValidatedToolCall(tool="ask_user", arguments={"question": "Which video should I play?"}),
                    error=None,
                    outcome="ok",
                    tools_sent=allowed_tools or [],
                )
            if self.step == 2:
                # Try asking a second time in the same node -> should be capped!
                return SelectToolResult(
                    validated=ValidatedToolCall(tool="ask_user", arguments={"question": "Are you sure?"}),
                    error=None,
                    outcome="ok",
                    tools_sent=allowed_tools or [],
                )
            return SelectToolResult(
                validated=ValidatedToolCall(tool="task_complete", arguments={"summary": "played gaming video"}),
                error=None,
                outcome="ok",
                tools_sent=allowed_tools or [],
            )

    async def _noop(*a):
        return {"success": True, "data": {}}

    async def run():
        await bus.start()
        eng = TaskEngine(bus, _AskThenCheckLLM(), mem, _noop, session=ctx, trace_path=tmp_path / "traces.jsonl")
        cmd = Commander(bus, eng.llm, agent_loop=eng, session=ctx, enable_fast_lane=False)
        await cmd.start()

        task = asyncio.create_task(eng.run_task("play something", use_planner=False))
        # Poll until waiting_user
        for _ in range(40):
            if eng.active_task and eng.active_task.status == "waiting_user":
                break
            await asyncio.sleep(0.02)
        assert eng.active_task and eng.active_task.status == "waiting_user"
        assert ctx.open_question is not None

        # User sends a non-yes/no instruction while waiting_user -> routed as ANSWER, NOT queued behind lock!
        await cmd._on_user_speech(Event(priority=60, type="USER_SPEECH", source="test", payload={"text": "play a gaming video on it"}))
        state = await asyncio.wait_for(task, timeout=3.0)
        assert state.status == "completed"
        assert any("USER REPLY: play a gaming video on it" in p for p in seen_prompts)
        assert ctx.open_question is None
        await bus.stop()

    asyncio.run(run())


def test_a5_rejects_unrelated_new_goal_while_running(tmp_path):
    mem = MemoryLayer(db_path=tmp_path / "a5.db", vector_search=False)
    bus = EventBus()
    ctx = SessionContext(mem, log_path=tmp_path / "session.jsonl")
    events: List[Event] = []

    class _SlowLLM:
        async def select_tool_with_outcome(self, *a, **kw):
            await asyncio.sleep(0.3)
            return SelectToolResult(
                validated=ValidatedToolCall(tool="task_complete", arguments={"summary": "done"}),
                error=None,
                outcome="ok",
            )

    async def _noop(*a):
        return {"success": True, "data": {}}

    async def run():
        await bus.start()
        bus.subscribe("TASK_REJECTED", lambda e: events.append(e))
        bus.subscribe("SPEAK", lambda e: events.append(e))
        eng = TaskEngine(bus, _SlowLLM(), mem, _noop, session=ctx, trace_path=tmp_path / "traces.jsonl")
        cmd = Commander(bus, eng.llm, agent_loop=eng, session=ctx, enable_fast_lane=False)
        await cmd.start()

        bg = asyncio.create_task(eng.run_task("first long task", use_planner=False))
        await asyncio.sleep(0.05)
        await cmd._on_user_speech(Event(priority=60, type="USER_SPEECH", source="test", payload={"text": "open https://other.example.com"}))
        await asyncio.sleep(0.05)
        await bg
        await bus.stop()

    asyncio.run(run())
    assert any(e.type == "TASK_REJECTED" for e in events)
    assert any("say 'switch'" in str(e.payload.get("message", "")).lower() for e in events if e.type == "SPEAK")


def test_b2_b3_timeout_never_escalates_to_planner_or_fails_task(tmp_path):
    mem = MemoryLayer(db_path=tmp_path / "to.db", vector_search=False)
    bus = EventBus()
    trace_file = tmp_path / "traces.jsonl"
    profiles_seen: List[str] = []
    spoken: List[str] = []

    class _AlwaysSlowLLM:
        async def select_tool_with_outcome(self, sys_p, user_p, allowed_tools=None, profile="executor"):
            profiles_seen.append(profile)
            return SelectToolResult(
                validated=None,
                error="Ollama timed out in first_token phase",
                outcome="LLM_SLOW",
                timeout_phase="first_token",
                tools_sent=allowed_tools or [],
            )

    async def _noop(*a):
        return {"success": True, "data": {}}

    async def run():
        await bus.start()
        bus.subscribe("SPEAK", lambda e: spoken.append(str(e.payload.get("message", ""))))
        eng = TaskEngine(bus, _AlwaysSlowLLM(), mem, _noop, trace_path=trace_file)
        state = await eng.run_task("slow task", use_planner=False)
        await asyncio.sleep(0.05)
        await bus.stop()
        return state

    state = asyncio.run(run())
    # Must NEVER escalate to planner (9B) on timeout!
    assert "planner" not in profiles_seen
    assert all(p == "executor" for p in profiles_seen)
    # Must NEVER end as failed for slowness!
    assert state.status == "paused"
    assert any("still working" in s.lower() for s in spoken)

    traces = [json.loads(line) for line in trace_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert any(t.get("tool") == "TIMEOUT_LADDER" and t.get("consecutive_invalid") == 0 for t in traces)


def test_b6_fast_lane_and_a6_idle_reminder(tmp_path):
    assert match_fast_lane("open https://example.com").tool == "browser_navigate"
    assert match_fast_lane("open youtube").arguments["url"] == "https://www.youtube.com"
    assert match_fast_lane("scroll down", browser_alive=True).tool == "browser_scroll"
    assert match_fast_lane("scroll down", browser_alive=False) is None
    assert match_fast_lane("open youtube and play jazz") is None

    ctx = SessionContext(log_path=tmp_path / "sess.jsonl")
    assert ctx.idle_reminder() is None
    ctx.update_browser(alive=True, url="https://example.com/a", title="Example")
    assert ctx.idle_reminder() == "The browser is still open on example.com. Tell me what to do next."


def test_b1_d5_d6_config_defaults_and_remote_off():
    settings = load_settings()
    assert settings.llm.allow_hosted is False
    assert settings.llm.remote.enabled is False
    assert settings.llm.remote.trust == "self_hosted"
    assert settings.agent.escalation.max_wait_minutes == 10.0
    assert settings.session.ttl_minutes == 30.0
    assert settings.desktop.enabled is False


def test_e_report_and_evidence_exist():
    report_path = ROOT / "docs" / "IMPLEMENTATION_REPORT_V3.md"
    assert report_path.exists(), "docs/IMPLEMENTATION_REPORT_V3.md must exist"
    text = report_path.read_text(encoding="utf-8")
    required_sections = [
        "## 1. Scope and commit",
        "## 2. Change log by item",
        "## 3. Behaviour proof",
        "## 4. Latency report",
        "## 5. Timeout handling evidence",
        "## 6. Follow-up routing evidence",
        "## 7. Clarifications and answers",
        "## 8. Known gaps",
        "## 9. How to reproduce",
        "## 10. Decision log",
    ]
    for sec in required_sections:
        assert sec in text, f"Missing required section in report: {sec}"
    evidence_dir = ROOT / "docs" / "evidence" / "2026-12-29"
    assert evidence_dir.exists(), f"Evidence directory missing: {evidence_dir}"
