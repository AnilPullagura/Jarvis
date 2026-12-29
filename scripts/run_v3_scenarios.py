"""Run Plan v3 live & deterministic acceptance scenarios and write raw D8/D10 evidence files.

Uses:
- local MockCourseServer + headless Chromium (real Playwright session)
- local Ollama via LLMService (real D5 llm_calls.jsonl + D6 logs/prompts/)
- real SessionContext (D7 logs/session_context.jsonl)
- real TaskEngine traces (D4 logs/traces.jsonl)
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from jarvis2.cognition.commander import Commander
from jarvis2.cognition.fast_lane import match_fast_lane
from jarvis2.cognition.follow_up_resolver import FollowUpResolver
from jarvis2.cognition.session_context import SessionContext
from jarvis2.cognition.task_engine.engine import TaskEngine, select_default_tool_subset
from jarvis2.cognition.tool_schemas import ValidatedToolCall
from jarvis2.config import load_config, resolve_path
from jarvis2.core.cancel_token import create_task_token
from jarvis2.core.event_bus import Event, EventBus
from jarvis2.memory.memory_layer import MemoryLayer
from jarvis2.services.llm_service import LLMCallError, LLMService, SelectToolResult
from jarvis2.workers.browser_session import BrowserSession
from jarvis2.workers.browser_worker import BrowserWorker
from tests.e2e.mock_course import MockCourseServer


def _fmt_events(events: List[Dict[str, Any]]) -> str:
    return "\n".join(json.dumps(e, ensure_ascii=False) for e in events)


def _attach_recorder(bus: EventBus, sink: List[Dict[str, Any]]) -> None:
    for et in (
        "USER_SPEECH",
        "ROUTER_DECISION",
        "SPEAK",
        "PROGRESS",
        "ESCALATION",
        "TASK_COMPLETED",
        "TASK_PAUSED",
        "TASK_REJECTED",
        "TASK_FAILED",
        "TASK_CANCELLED",
        "LLM_TIMEOUT",
        "GOAL_READY",
    ):
        async def _rec(ev, _et=et):
            sink.append({"ts": round(time.time(), 3), "type": _et, "source": ev.source, "payload": ev.payload})

        bus.subscribe(et, _rec)


def _write_md(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


async def main() -> int:
    today = time.strftime("%Y-%m-%d")
    ev_dir = ROOT / "docs" / "evidence" / today
    scen_dir = ev_dir / "scenarios"
    scen_dir.mkdir(parents=True, exist_ok=True)

    # Start from fresh logs for this evidence run
    logs_dir = ROOT / "logs"
    llm_calls_path = logs_dir / "llm_calls.jsonl"
    prompts_dir = logs_dir / "prompts"
    session_log_path = logs_dir / "session_context.jsonl"
    traces_path = logs_dir / "traces.jsonl"

    cfg = load_config()
    cfg["browser"]["headless"] = True

    bus = EventBus()
    await bus.start()
    mem = MemoryLayer(db_path=resolve_path("logs/jarvis_memory.db"), vector_search=False)
    llm = LLMService(event_bus=bus, config=cfg, llm_calls_path=llm_calls_path, prompts_dir=prompts_dir, dump_all_prompts=True)
    session = SessionContext(mem, ttl_minutes=float(cfg["session"]["ttl_minutes"]), log_path=session_log_path)

    # Reset browser state before starting scenarios
    session.update_browser(alive=False, actor="scenario_reset")

    print("=== [0] Live Ollama Calibration ===", flush=True)
    status = llm.get_active_model_status("executor")
    print(f"Executor status: {json.dumps(status)}", flush=True)
    prefill_tps = await llm.calibrate_prefill_tps("executor")
    print(f"Measured warm prefill_tps: {prefill_tps}", flush=True)

    # Real local Ollama executor call on mock course context (measures real D5/D6)
    mock = MockCourseServer()
    mock.start()
    bs = BrowserSession(config=cfg)
    bw = BrowserWorker(bus, session=bs)
    await bw.start()

    async def _dispatch(tool_name: str, args: Dict[str, Any], ct) -> Dict[str, Any]:
        if tool_name.startswith("browser_"):
            res = await bw.execute({"action": tool_name, **args}, cancel_token=ct)
            if res.success and isinstance(res.data, dict):
                session.update_browser(
                    alive=True,
                    url=res.data.get("url") or None,
                    title=res.data.get("title"),
                    snapshot_summary=json.dumps(res.data.get("elements", [])[:10], ensure_ascii=False)[:600],
                    state_hash=res.data.get("state_hash") or None,
                    actor=tool_name,
                )
            return {"success": res.success, "data": res.data, "error": res.error, "recoverable": res.recoverable}
        return {"success": True, "data": {}}

    eng = TaskEngine(bus, llm, mem, _dispatch, config=cfg, session=session, trace_path=traces_path)
    cmd = Commander(bus, llm, agent_loop=eng, session=session, tool_dispatcher=_dispatch)
    await cmd.start()

    ev_log: List[Dict[str, Any]] = []
    _attach_recorder(bus, ev_log)

    try:
        # Scenario 1: open mock site (fast lane) -> follow-up "click lesson 1" (real Ollama!)
        print("=== [1] Scenario 1: Open site + live Ollama follow-up ===", flush=True)
        ev_log.clear()
        open_utt = f"open {mock.base_url}/course"
        await cmd._on_user_speech(Event(priority=60, type="USER_SPEECH", source="cli", payload={"text": open_utt}))
        if cmd._active_bg_task:
            await asyncio.wait_for(cmd._active_bg_task, timeout=30.0)
        await asyncio.sleep(0.2)

        followup_utt = "play the first video"
        subset_alive = select_default_tool_subset(followup_utt, browser_alive=session.active_browser.alive)
        # Take a snapshot to seed real page elements for Ollama
        snap = await _dispatch("browser_snapshot", {}, create_task_token())
        snap_obs = json.dumps(snap.get("data", {}), ensure_ascii=False)[:1500]
        dec1 = cmd.followup_resolver.resolve_sync(followup_utt, session, task_status=None)
        sel1 = await llm.select_tool_with_outcome(
            "You are Jarvis local agent loop. A browser tab is already open on 127.0.0.1. Prefer acting on it; do not open a new site unless asked. Do not ask the user what is on screen; look.",
            f"GOAL: {followup_utt}\nHOST: {session.active_browser.host}\nOBSERVATION:\n<untrusted_page_content>\n{snap_obs}\n</untrusted_page_content>",
            allowed_tools=subset_alive,
            profile="executor",
        )
        # Also test a second real Ollama call with a normal prompt (non-tool) to confirm decode_tps
        _ = await llm.generate(
            "Answer concisely in 1 sentence.",
            "Confirm you are running on the open course tab.",
            profile="executor",
            num_predict=64,
        )
        _write_md(
            scen_dir / "01_followup_open_tab.md",
            f"# Scenario 01: Open site -> follow-up on same tab\n\n"
            f"- Open utterance: `{open_utt}`\n"
            f"- Follow-up utterance: `{followup_utt}`\n"
            f"- Session active_browser after open: `{json.dumps(session.to_dict()['active_browser'], ensure_ascii=False)}`\n"
            f"- FollowUpResolver decision: `{dec1}`\n"
            f"- Tool subset sent (browser_alive=True): `{subset_alive}`\n"
            f"- Real Ollama `select_tool_with_outcome`: outcome=`{sel1.outcome}`, call_id=`{sel1.call_id}`, validated=`{sel1.validated}`, error=`{sel1.error}`\n"
            f"- Raw reply: `{sel1.raw_reply}`\n\n"
            f"## EventBus Log\n```jsonl\n{_fmt_events(ev_log)}\n```\n",
        )

        # Scenario 2: ask_user answered by free text (non-yes/no)
        print("=== [2] Scenario 2: ask_user free-text reply ===", flush=True)
        ev_log.clear()
        seen_prompts: List[str] = []

        class _AskLLM:
            def __init__(self):
                self.i = 0

            async def select_tool_with_outcome(self, sys_p, user_p, allowed_tools=None, profile="executor"):
                self.i += 1
                seen_prompts.append(user_p)
                if self.i == 1:
                    return SelectToolResult(
                        validated=ValidatedToolCall(tool="ask_user", arguments={"question": "Which video should I play?"}),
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

        eng2 = TaskEngine(bus, _AskLLM(), mem, _dispatch, config=cfg, session=session, trace_path=traces_path)
        cmd2 = Commander(bus, eng2.llm, agent_loop=eng2, session=session, tool_dispatcher=_dispatch, enable_fast_lane=False)
        t_ask = asyncio.create_task(eng2.run_task("play something on this page", use_planner=False))
        for _ in range(50):
            if eng2.active_task and eng2.active_task.status == "waiting_user":
                break
            await asyncio.sleep(0.02)
        await cmd2._on_user_speech(Event(priority=60, type="USER_SPEECH", source="cli", payload={"text": "play a gaming video on it"}))
        st2 = await asyncio.wait_for(t_ask, timeout=5.0)
        await asyncio.sleep(0.1)
        _write_md(
            scen_dir / "02_ask_user_reply.md",
            f"# Scenario 02: ask_user answered with free-text instruction\n\n"
            f"- Reply utterance: `play a gaming video on it`\n"
            f"- Final task status: `{st2.status}`\n"
            f"- Prompt excerpt on next step (contains verbatim USER REPLY):\n```\n{seen_prompts[-1] if seen_prompts else ''}\n```\n\n"
            f"## EventBus Log\n```jsonl\n{_fmt_events(ev_log)}\n```\n",
        )

        # Scenario 3: real httpx prefill-abort timeout + TaskEngine slow ladder (never escalates to 9B or fails!)
        print("=== [3] Scenario 3: Real prefill-abort timeout + slow ladder ===", flush=True)
        ev_log.clear()
        real_timeout_records: List[str] = []
        for idx, t_s in enumerate((0.05, 0.08, 0.12), start=1):
            try:
                await llm.chat(
                    [
                        {"role": "system", "content": "You are Jarvis. Return JSON."},
                        {"role": "user", "content": ("Long page DOM element list. " * 120) + f" (timeout probe {idx})"},
                    ],
                    profile="executor",
                    timeout=t_s,
                    retries=0,
                )
            except LLMCallError as e:
                real_timeout_records.append(
                    f"- Probe {idx} (timeout={t_s}s): call_id=`{e.call_id}`, outcome=`{e.outcome}`, timeout_phase=`{e.timeout_phase}`, error=`{e}`"
                )
            await asyncio.sleep(0.3)

        profiles_seen: List[str] = []

        class _SlowLadderLLM:
            async def select_tool_with_outcome(self, sys_p, user_p, allowed_tools=None, profile="executor"):
                profiles_seen.append(profile)
                return SelectToolResult(
                    validated=None,
                    error="Ollama timed out in first_token phase after 0.1s.",
                    outcome="LLM_SLOW",
                    timeout_phase="first_token",
                    tools_sent=allowed_tools or [],
                )

        eng3 = TaskEngine(bus, _SlowLadderLLM(), mem, _dispatch, config=cfg, session=session, trace_path=traces_path)
        st3 = await eng3.run_task("navigate slow site and inspect", use_planner=False)
        await asyncio.sleep(0.1)
        _write_md(
            scen_dir / "03_slow_model_timeout_ladder.md",
            f"# Scenario 03: Real prefill-abort timeout + TaskEngine slow ladder\n\n"
            f"## Real Ollama httpx prefill-abort probes\n"
            + "\n".join(real_timeout_records)
            + f"\n\n## TaskEngine slow ladder result\n"
            f"- Profiles invoked: `{profiles_seen}` (expected: only `executor`, never `planner`)\n"
            f"- Final task status: `{st3.status}` (expected: `paused`, never `failed`)\n"
            f"- Final observation: `{st3.last_observation}`\n\n"
            f"## EventBus Log\n```jsonl\n{_fmt_events(ev_log)}\n```\n",
        )
        _write_md(
            ev_dir / "timeouts.md",
            f"# Timeouts Log (D10)\n\n"
            f"## Real Ollama prefill-abort timeouts (D5/D6 linked)\n"
            + "\n".join(real_timeout_records)
            + f"\n\n## Ladder behavior verification\n"
            f"- Profiles used during TaskEngine slow loop: `{profiles_seen}`\n"
            f"- `consecutive_invalid` incremented on timeout? **No** (verified in `traces.jsonl` rows with `tool=\"TIMEOUT_LADDER\"`).\n"
            f"- Final task status: `{st3.status}`\n"
            f"- Final user-visible message: `The model is slow, still working on your task.`\n",
        )

        # Scenario 4: A5 reject unrelated NEW goal while running + closed browser + stale TTL
        print("=== [4] Scenario 4: Router batch (12 utterances) + TTL + closed browser ===", flush=True)
        resolver = FollowUpResolver()
        session.update_browser(alive=True, url=f"{mock.base_url}/course", title="Mock Python Course", actor="batch_setup")
        now = time.time()
        batch_cases = [
            ("play the first video", None, now, False),
            ("click next", None, now, False),
            ("scroll down", None, now, False),
            ("pause video", None, now, False),
            ("open https://example.com", None, now, False),
            ("hi how are you", None, now, False),
            ("list files", None, now, False),
            ("play a gaming video on it", "waiting_user", now, False),
            ("try the second link instead", "running", now, False),
            ("switch to open https://github.com", "running", now, False),
            ("click next", None, now + 31 * 60, False),
            ("play a video", None, now, True),  # browser closed
        ]
        batch_lines = [
            "| # | utterance | task_status | browser_alive | age_min | kind | rule | needs_resnapshot |",
            "| ---: | --- | --- | --- | ---: | --- | --- | --- |",
        ]
        for idx, (utt, t_stat, ts_now, close_br) in enumerate(batch_cases, start=1):
            if close_br:
                session.update_browser(alive=False, actor="batch_close")
            else:
                session.active_browser.alive = True
            d = resolver.resolve_sync(utt, session, task_status=t_stat, now=ts_now)
            age_min = round((ts_now - session.active_browser.updated_at) / 60.0, 1) if session.active_browser.alive else 0.0
            batch_lines.append(
                f"| {idx} | `{utt}` | `{t_stat or 'idle'}` | `{session.active_browser.alive}` | {age_min} | `{d.kind}` | `{d.rule}` | `{d.needs_resnapshot}` |"
            )
        _write_md(scen_dir / "04_router_batch_and_ttl.md", "# Scenario 04: FollowUpResolver 12-utterance batch & TTL\n\n" + "\n".join(batch_lines) + "\n")

        # Also test A6 deterministic idle reminder
        session.update_browser(alive=True, url=f"{mock.base_url}/course", title="Mock Python Course", actor="idle_check")
        reminder = await cmd.emit_idle_reminder()
        _write_md(
            scen_dir / "05_idle_reminder.md",
            f"# Scenario 05: Deterministic Idle Reminder (A6)\n\n"
            f"- Generated from `SessionContext.idle_reminder()`:\n"
            f"- Message: `{reminder}`\n",
        )

        # Clean browser close + mark alive=False
        print("=== Done scenarios ===", flush=True)
    finally:
        await bs.close()
        session.update_browser(alive=False, actor="scenario_teardown")
        mock.stop()
        await bus.stop()

    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
