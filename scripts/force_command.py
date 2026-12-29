"""Force Text-Command CLI for real-time testing of EVERY Jarvis 2.0 feature without a microphone.

Usage:
  Interactive REPL (real-time streaming output, visible Chromium by default):
    python scripts/force_command.py

  One-shot natural language command (routes through Commander -> TaskEngine -> Ollama):
    python scripts/force_command.py --cmd "open https://example.com"

  One-shot direct tool call (PowerShell-friendly key=value, JSON, or @file.json):
    python scripts/force_command.py --tool browser_navigate url=https://example.com
    python scripts/force_command.py --tool file_write path=notes/hello.txt content=hi

  Built-in demos:
    python scripts/force_command.py --demo           # Safe core feature smoke tour
    python scripts/force_command.py --demo-midtask   # Live Chromium navigation + mid-task pause/correct/resume/stop
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shlex
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from jarvis2.cognition.tool_schemas import TOOL_REGISTRY, validate_tool_call
from jarvis2.config import load_config
from jarvis2.core.cancel_token import create_task_token
from jarvis2.core.engine import JarvisEngine
from jarvis2.core.event_bus import Event
from jarvis2.core.startup_check import check_local_dependencies

HELP_TEXT = """
=== Jarvis 2.0 Force Text-Command Console ===
Send ANY natural-language command (just like speaking to Jarvis; runs in background so you can steer mid-task!):
  open https://example.com and click learn more
  list files in current directory
  play lofi hip hop on youtube
  pause / resume / stop / status
  yes / no                          (answer confirmation prompts)
  open the history page instead     (live mid-task correction)
  skip this lesson / restart this lesson / continue until done
  conversation mode / back to normal

Live Chromium shortcuts (instant, zero LLM wait):
  /mock                             Start local test course site (iframe, shadow DOM, popups, locked lesson)
  /open <url>                       Navigate visible Chromium & list interactive refs
  /snap                             Capture fresh snapshot & show element refs
  /click <ref>                      Click element ref using latest snapshot_id
  /fill <ref> <text>                Fill input ref using latest snapshot_id
  /scroll <up|down|top|bottom>      Scroll active page
  /back                             Browser back
  /demo-midtask                     Watch live Chromium nav + pause + correct + resume!

System / tool / control shortcuts:
  /check                            Run local dependency & Ollama check
  /tools                            List all registered tools & policy tiers
  /tool <name> key=value ...        Force-execute ANY tool directly (also accepts JSON or @file.json)
  /chat <message>                   Test ChatWorker (chat vs chat_deep routing)
  /status                           Show active task + browser + course + recorder + leases
  /pause | /resume | /stop          Immediate mid-task controls
  /yes | /no                        Confirm / decline pending confirmation
  /correct <new goal>               Live steer active task via Inbox
  /course <url>                     Start CourseRunner on a course URL
  /demo                             Run safe feature smoke demo
  /help                             Show this help
  /quit                             Shut down cleanly
""".strip()

_mock_server = None


def _print_snapshot(data: Dict[str, Any], max_els: int = 25) -> None:
    print(f"  URL: {data.get('url', '')}  |  Title: {data.get('title', '')}", flush=True)
    print(f"  Snapshot: {data.get('snapshot_id', '')}  |  Hash: {data.get('state_hash', '')}", flush=True)
    els = data.get("elements") or []
    for el in els[:max_els]:
        flags = []
        if el.get("shadow"):
            flags.append("shadow")
        if el.get("disabled"):
            flags.append("disabled")
        flag_str = f" ({', '.join(flags)})" if flags else ""
        print(f"    [{el.get('ref')}] {el.get('role')}: {str(el.get('name', ''))[:70]}{flag_str}", flush=True)
    if len(els) > max_els:
        print(f"    ... (+{len(els) - max_els} more elements)", flush=True)
    if data.get("diff"):
        print(f"  Diff: {data['diff']}", flush=True)


async def _attach_console_listeners(engine: JarvisEngine) -> None:
    async def _log(label: str, event):
        p = event.payload or {}
        if label == "PROGRESS" and "tool" in p:
            url_part = f" url={p['url']}" if p.get("url") else ""
            snap_part = f" snap={p['snapshot_id']}" if p.get("snapshot_id") else ""
            err_part = f" err={p['error']}" if p.get("error") else ""
            print(
                f"  [STEP {p.get('step', '?')}] {p['tool']} -> {str(p.get('outcome', '')).upper()} "
                f"({p.get('duration_ms', 0)}ms){url_part}{snap_part}{err_part}",
                flush=True,
            )
            return
        print(f"  [{label}] {event.source}: {json.dumps(p, ensure_ascii=False)[:400]}", flush=True)

    for ev_type, label in (
        ("SPEAK", "SPEAK"),
        ("PROGRESS", "PROGRESS"),
        ("ESCALATION", "ESCALATION"),
        ("CONFIRMATION_REQUIRED", "CONFIRM"),
        ("TASK_COMPLETED", "DONE"),
        ("TASK_PAUSED", "PAUSE"),
        ("TASK_REJECTED", "REJECT"),
        ("TASK_FAILED", "FAIL"),
        ("TASK_CANCELLED", "CANCEL"),
        ("ROUTER_DECISION", "ROUTER"),
        ("LLM_TIMEOUT", "TIMEOUT"),
        ("OVERLAY_UPDATE", "OVERLAY"),
    ):
        async def _handler(e, lbl=label):
            await _log(lbl, e)

        engine.bus.subscribe(ev_type, _handler)


def _parse_tool_args(raw_parts: List[str]) -> Dict[str, Any]:
    if not raw_parts:
        return {}
    joined = " ".join(raw_parts).strip()
    if not joined:
        return {}
    if joined.startswith("@"):
        return json.loads(Path(joined[1:]).read_text(encoding="utf-8"))
    if joined.startswith("{"):
        return json.loads(joined)
    out: Dict[str, Any] = {}
    for token in raw_parts:
        if "=" not in token:
            raise ValueError(f"Expected JSON object or key=value, got: {token!r}")
        k, v = token.split("=", 1)
        vl = v.lower()
        if vl == "true":
            out[k] = True
        elif vl == "false":
            out[k] = False
        else:
            try:
                out[k] = int(v)
            except ValueError:
                try:
                    out[k] = float(v)
                except ValueError:
                    out[k] = v
    return out


async def _exec_direct_tool(engine: JarvisEngine, name: str, raw_args: str | List[str], *, quiet_snap: bool = False) -> Dict[str, Any]:
    if isinstance(raw_args, list):
        parts = raw_args
    else:
        raw_str = raw_args.strip()
        if raw_str.startswith("{") or raw_str.startswith("@"):
            parts = [raw_str]
        else:
            try:
                parts = shlex.split(raw_str) if raw_str else []
            except ValueError:
                parts = raw_str.split() if raw_str else []
    try:
        args = _parse_tool_args(parts)
    except Exception as e:
        print(f"[ERROR] Invalid tool args ({e}). Tip: use key=value or @file.json.", flush=True)
        return {"success": False, "error": str(e)}

    # Auto-inject latest snapshot_id for direct browser/desktop ref commands!
    if name in ("browser_click", "browser_fill", "browser_select") and "snapshot_id" not in args:
        if engine.browser_session.latest_snapshot is not None:
            args["snapshot_id"] = engine.browser_session.latest_snapshot.snapshot_id

    validated, err = validate_tool_call({"tool": name, "arguments": args}, allow_coercion=True)
    if validated is None:
        print(f"[REJECTED] {err}", flush=True)
        return {"success": False, "error": err}

    print(f"[FORCE TOOL] {validated.tool}({json.dumps(validated.arguments)})", flush=True)
    ct = create_task_token()
    res = await engine._dispatch_tool(validated.tool, validated.arguments, ct)
    status = "OK" if res.get("success") else "ERROR"
    if quiet_snap and res.get("success") and isinstance(res.get("data"), dict) and "elements" in res["data"]:
        print(f"[{status}]", flush=True)
        _print_snapshot(res["data"])
    else:
        print(f"[{status}] {json.dumps(res, indent=2, ensure_ascii=False)[:2000]}", flush=True)
    return res


def _ensure_mock_server() -> str:
    global _mock_server
    if _mock_server is None:
        sys.path.insert(0, str(ROOT / "tests" / "e2e"))
        from mock_course import MockCourseServer
        _mock_server = MockCourseServer()
        _mock_server.start()
    return _mock_server.base_url


async def _run_demo(engine: JarvisEngine) -> None:
    print("\n=== Running safe live feature smoke demo ===", flush=True)
    print("\n1) Startup dependency check:")
    print(check_local_dependencies(engine.config, check_ollama=True).format_summary())

    print("\n2) FileWorker write + read + edit + verification:")
    await _exec_direct_tool(engine, "file_write", {"path": "force_demo/test.txt", "content": "hello jarvis", "confirm_overwrite": True} if False else json.dumps({"path": "force_demo/test.txt", "content": "hello jarvis", "confirm_overwrite": True}))
    await _exec_direct_tool(engine, "file_read", json.dumps({"path": "force_demo/test.txt"}))
    await _exec_direct_tool(engine, "file_edit", json.dumps({"path": "force_demo/test.txt", "old_text": "jarvis", "new_text": "autonomous agent"}))

    print("\n3) Memory store + hybrid search:")
    engine.memory.add_memory("Force CLI demo note about Playwright iframes and shadow DOM.", source="force_demo")
    await _exec_direct_tool(engine, "memory_search", json.dumps({"query": "Playwright iframes", "n_results": 2}))

    print("\n4) Browser navigate + dom_query:")
    await _exec_direct_tool(engine, "browser_navigate", json.dumps({"url": "https://example.com"}), quiet_snap=True)
    await _exec_direct_tool(engine, "browser_dom_query", json.dumps({"selector": "h1, a", "limit": 5}))

    print("\n5) NotifyUser:")
    await _exec_direct_tool(engine, "notify_user", json.dumps({"level": "info", "title": "Force CLI Demo", "body": "All smoke steps executed."}))

    print("\n6) Cleanup demo file:")
    await _exec_direct_tool(engine, "file_delete", json.dumps({"path": "force_demo/test.txt", "confirm_delete": True}))
    print("\n=== Demo finished ===\n", flush=True)


async def _run_midtask_demo(engine: JarvisEngine) -> None:
    """Visual real-time demo of Chromium navigation + mid-task pause, status, correction, resume, and popup sweep."""
    base = _ensure_mock_server()
    print(f"\n=== Live Chromium + Mid-Task Control Demo ({base}) ===", flush=True)
    print("1) Navigating to Mock Course -> Lesson 1 (iframe + shadow DOM + cookie overlay)...", flush=True)
    res = await _exec_direct_tool(engine, "browser_navigate", json.dumps({"url": f"{base}/lesson/1"}), quiet_snap=True)
    els = (res.get("data") or {}).get("elements") or []
    shadow_btn = next((e for e in els if e.get("shadow")), None)
    if shadow_btn:
        print(f"\n2) Clicking Shadow DOM button [{shadow_btn['ref']}]...", flush=True)
        await _exec_direct_tool(engine, "browser_click", json.dumps({"ref": shadow_btn["ref"]}), quiet_snap=True)

    print("\n3) Running deterministic popup watcher (0 LLM calls)...", flush=True)
    triggered = await engine.browser_session.sweep_popups()
    print(f"   Dismissed popups: {triggered}", flush=True)

    print("\n4) Starting multi-step TaskEngine run & sending mid-task PAUSE -> STATUS -> CORRECTION -> RESUME...", flush=True)
    from jarvis2.cognition.tool_schemas import ValidatedToolCall

    steps = [
        ("browser_navigate", {"url": f"{base}/lesson/2"}),
        ("browser_snapshot", {}),
        ("task_complete", {"summary": "Finished steered task on Lesson 2!"}),
    ]

    class _DemoLLM:
        def __init__(self):
            self.seen_goals: List[str] = []

        async def select_tool(self, sys_p, user_p, allowed_tools=None, profile="executor"):
            for line in user_p.splitlines():
                if line.startswith("GOAL:"):
                    self.seen_goals.append(line[5:].strip())
                    break
            await asyncio.sleep(0.6)
            n, a = steps.pop(0) if steps else ("task_complete", {"summary": "done"})
            return ValidatedToolCall(tool=n, arguments=a), None

    orig_llm = engine.agent_loop.llm
    demo_llm = _DemoLLM()
    engine.agent_loop.llm = demo_llm
    try:
        task_coro = asyncio.create_task(engine.agent_loop.run_task("Browse lesson 1", use_planner=False))
        await asyncio.sleep(0.35)
        print("   >> MID-TASK: PAUSE", flush=True)
        engine.agent_loop.pause_active()
        await asyncio.sleep(0.2)
        print("   >> MID-TASK: STATUS ->", engine.agent_loop.get_status_summary(), flush=True)
        print("   >> MID-TASK: CORRECT -> 'Switch to lesson 2 instead'", flush=True)
        engine.agent_loop.apply_correction("Switch to lesson 2 instead")
        state = await task_coro
        print(f"   >> FINAL STATUS: {state.status} | Goals seen by model: {demo_llm.seen_goals}", flush=True)
    finally:
        engine.agent_loop.llm = orig_llm

    print("\n5) Popup watcher on Lesson 2 ('Are you still watching?' modal)...", flush=True)
    triggered2 = await engine.browser_session.sweep_popups()
    print(f"   Dismissed popups: {triggered2}", flush=True)
    print("\n=== Mid-Task Chromium Demo Finished ===\n", flush=True)


async def _handle_line(engine: JarvisEngine, line: str) -> bool:
    text = line.strip()
    if not text:
        return True

    if text in ("/quit", "/exit", "quit", "exit"):
        return False
    if text == "/help":
        print(HELP_TEXT)
        return True
    if text == "/check":
        print(check_local_dependencies(engine.config, check_ollama=True).format_summary())
        return True
    if text == "/mock":
        url = _ensure_mock_server()
        print(f"Mock course server running:\n  Course:   {url}/course\n  Lesson 1: {url}/lesson/1 (iframe + shadow DOM + cookie)\n  Lesson 2: {url}/lesson/2 (still-watching modal)\n  Login:    {url}/login")
        return True
    if text == "/open" or text.startswith("/open "):
        url = text[len("/open"):].strip()
        if not url:
            print("Usage: /open <url>")
            return True
        await _exec_direct_tool(engine, "browser_navigate", json.dumps({"url": url}), quiet_snap=True)
        return True
    if text == "/snap":
        await _exec_direct_tool(engine, "browser_snapshot", "{}", quiet_snap=True)
        return True
    if text.startswith("/click "):
        ref = text[len("/click "):].strip()
        await _exec_direct_tool(engine, "browser_click", json.dumps({"ref": ref}), quiet_snap=True)
        return True
    if text.startswith("/fill "):
        parts = text[len("/fill "):].strip().split(" ", 1)
        if len(parts) < 2:
            print("Usage: /fill <ref> <text>")
            return True
        await _exec_direct_tool(engine, "browser_fill", json.dumps({"ref": parts[0], "text": parts[1]}), quiet_snap=True)
        return True
    if text == "/back":
        await _exec_direct_tool(engine, "browser_back", "{}", quiet_snap=True)
        return True
    if text.startswith("/scroll"):
        direction = text[len("/scroll"):].strip() or "down"
        await _exec_direct_tool(engine, "browser_scroll", json.dumps({"direction": direction}), quiet_snap=True)
        return True
    if text == "/tools":
        for name, (_, desc, tier) in sorted(TOOL_REGISTRY.items()):
            print(f"  {name.ljust(24)} [{tier.ljust(10)}] {desc}")
        return True
    if text == "/status":
        print("Agent:   ", engine.agent_loop.get_status_summary())
        print("Browser: ", engine.browser_session.health())
        print("Recorder:", await engine.recorder.status())
        print("Course:  ", engine.course_runner.control("status"))
        print("Leases:  ", engine.leases.snapshot())
        return True
    if text == "/pause":
        ok = engine.agent_loop.pause_active()
        print("Paused active task." if ok else "No running task to pause.")
        return True
    if text == "/resume":
        ok = engine.agent_loop.resume_active()
        print("Resumed active task." if ok else "No paused/waiting task to resume.")
        return True
    if text == "/stop":
        ok = engine.agent_loop.cancel_active("Stopped via force CLI.")
        engine.course_runner.cancel()
        print("Cancelled active task/course." if ok else "No active task (course cancel signalled).")
        return True
    if text == "/yes":
        await engine.bus.emit(Event(priority=100, type="CONFIRMATION_RECEIVED", source="force_cli", payload={"choice": "yes"}))
        return True
    if text == "/no":
        await engine.bus.emit(Event(priority=100, type="CONFIRMATION_RECEIVED", source="force_cli", payload={"choice": "no"}))
        return True
    if text.startswith("/correct "):
        goal = text[len("/correct "):].strip()
        ok = engine.agent_loop.apply_correction(goal)
        print(f"Sent correction: {goal}" if ok else "No active task to correct right now.")
        return True
    if text.startswith("/chat "):
        query = text[len("/chat "):].strip()
        res = await engine.chat_worker.execute({"user_query": query})
        print(f"[CHAT profile={(res.data or {}).get('profile')}] {(res.data or {}).get('response') or res.error}")
        return True
    if text.startswith("/course "):
        url = text[len("/course "):].strip()
        await _exec_direct_tool(engine, "course_start", json.dumps({"url": url}))
        return True
    if text.startswith("/tool "):
        rest = text[len("/tool "):].strip()
        parts = rest.split(" ", 1)
        tool_name = parts[0]
        raw_args = parts[1] if len(parts) > 1 else ""
        await _exec_direct_tool(engine, tool_name, raw_args)
        return True
    if text == "/demo":
        await _run_demo(engine)
        return True
    if text == "/demo-midtask":
        await _run_midtask_demo(engine)
        return True

    # Default: emit USER_SPEECH immediately (non-blocking so user can steer mid-task!)
    await engine.bus.emit(Event(priority=60, type="USER_SPEECH", source="force_cli", payload={"text": text}))
    return True


async def _amain(args) -> int:
    global _mock_server
    cfg = load_config()
    if args.headless:
        cfg["browser"]["headless"] = True
    if args.cdp:
        cfg["browser"]["mode"] = "cdp"

    engine = JarvisEngine(config=cfg, no_audio=True, no_ui=True)
    await engine.initialize()
    await _attach_console_listeners(engine)

    try:
        if args.demo:
            await _run_demo(engine)
            return 0
        if args.demo_midtask:
            await _run_midtask_demo(engine)
            return 0
        if args.tool:
            await _exec_direct_tool(engine, args.tool[0], args.tool[1:])
            return 0
        if args.cmd:
            await _handle_line(engine, args.cmd)
            await asyncio.sleep(0.3)
            if engine.commander._active_bg_task is not None:
                await asyncio.wait_for(engine.commander._active_bg_task, timeout=args.timeout)
            return 0

        print(HELP_TEXT, flush=True)
        loop = asyncio.get_running_loop()
        while True:
            try:
                line = await loop.run_in_executor(None, lambda: input("\njarvis> "))
            except (EOFError, KeyboardInterrupt):
                break
            keep_going = await _handle_line(engine, line)
            if not keep_going:
                break
        return 0
    finally:
        if _mock_server is not None:
            _mock_server.stop()
            _mock_server = None
        await engine.shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(description="Jarvis 2.0 Force Text-Command Tester")
    parser.add_argument("--cmd", type=str, default=None, help="Send one natural-language command and wait for completion")
    parser.add_argument("--tool", nargs="+", default=None, help="Force-run a tool: --tool <name> key=value ...")
    parser.add_argument("--demo", action="store_true", help="Run safe smoke demo across core features")
    parser.add_argument("--demo-midtask", action="store_true", help="Run live Chromium + mid-task pause/correct/resume demo")
    parser.add_argument("--headless", action="store_true", help="Run Chromium headless instead of visible")
    parser.add_argument("--cdp", action="store_true", help="Attach to debug Chromium via CDP (port 9222)")
    parser.add_argument("--timeout", type=float, default=120.0, help="Timeout (s) for --cmd mode")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_amain(args)))


if __name__ == "__main__":
    main()
