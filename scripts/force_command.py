"""Force Text-Command CLI for testing EVERY Jarvis 2.0 feature without a microphone.

Usage:
  Interactive REPL (real-time streaming output, visible browser by default):
    python scripts/force_command.py

  One-shot natural language command (routes through Commander -> TaskEngine -> Ollama):
    python scripts/force_command.py --cmd "open https://example.com"

  One-shot direct tool call (deterministic, zero LLM needed):
    python scripts/force_command.py --tool browser_navigate '{"url":"https://example.com"}'
    python scripts/force_command.py --tool file_write '{"path":"notes/hello.txt","content":"hi"}'

  Run built-in live smoke tour across features:
    python scripts/force_command.py --demo
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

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
Send ANY natural language command directly (just like speaking to Jarvis):
  open https://example.com
  play lofi hip hop on youtube
  pause / resume / stop / status
  yes / no                          (answer confirmation prompts)
  open the history page instead     (live goal correction)
  skip this lesson / restart this lesson / continue until done
  conversation mode / back to normal

Direct slash commands (deterministic, instant):
  /check                            Run local dependency & Ollama check
  /tools                            List all registered tools & policy tiers
  /tool <name> <json_args>          Force-execute ANY tool directly
  /chat <message>                   Test ChatWorker (chat vs chat_deep routing)
  /status                           Show active task + browser + course + recorder state
  /pause | /resume | /stop          Immediate task controls
  /yes | /no                        Confirm / decline pending confirmation
  /correct <new goal>               Live steer active task via Inbox
  /course <url>                     Start CourseRunner on a course URL
  /demo                             Run safe interactive feature smoke test
  /help                             Show this help
  /quit                             Shut down cleanly
""".strip()


async def _attach_console_listeners(engine: JarvisEngine) -> None:
    async def _log(label: str, event):
        print(f"  [{label}] {event.source}: {json.dumps(event.payload, ensure_ascii=False)[:400]}", flush=True)

    for ev_type, label in (
        ("SPEAK", "SPEAK"),
        ("PROGRESS", "PROGRESS"),
        ("ESCALATION", "ESCALATION"),
        ("CONFIRMATION_REQUIRED", "CONFIRM"),
        ("TASK_COMPLETED", "DONE"),
        ("TASK_FAILED", "FAIL"),
        ("TASK_CANCELLED", "CANCEL"),
        ("OVERLAY_UPDATE", "OVERLAY"),
    ):
        async def _handler(e, lbl=label):
            await _log(lbl, e)
        engine.bus.subscribe(ev_type, _handler)


def _parse_tool_args(raw_parts: list[str]) -> dict:
    """Parse JSON string, @file.json, or PowerShell-friendly key=value pairs."""
    if not raw_parts:
        return {}
    joined = " ".join(raw_parts).strip()
    if not joined:
        return {}
    if joined.startswith("@"):
        return json.loads(Path(joined[1:]).read_text(encoding="utf-8"))
    if joined.startswith("{"):
        return json.loads(joined)
    # key=value fallback (super easy in Windows PowerShell 5.1)
    out = {}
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


async def _exec_direct_tool(engine: JarvisEngine, name: str, raw_args: str | list[str]) -> None:
    parts = raw_args if isinstance(raw_args, list) else ([raw_args] if raw_args.strip() else [])
    try:
        args = _parse_tool_args(parts)
    except Exception as e:
        print(f"[ERROR] Invalid tool args ({e}). Tip: use key=value or @file.json in PowerShell.", flush=True)
        return

    validated, err = validate_tool_call({"tool": name, "arguments": args}, allow_coercion=True)
    if validated is None:
        print(f"[REJECTED] {err}", flush=True)
        return

    print(f"[FORCE TOOL] {validated.tool}({json.dumps(validated.arguments)})", flush=True)
    ct = create_task_token()
    res = await engine._dispatch_tool(validated.tool, validated.arguments, ct)
    status = "OK" if res.get("success") else "ERROR"
    print(f"[{status}] {json.dumps(res, indent=2, ensure_ascii=False)[:2000]}", flush=True)


async def _run_demo(engine: JarvisEngine) -> None:
    print("\n=== Running safe live feature smoke demo ===", flush=True)
    print("\n1) Startup dependency check:")
    print(check_local_dependencies(engine.config, check_ollama=True).format_summary())

    print("\n2) FileWorker write + read + edit + verification:")
    await _exec_direct_tool(engine, "file_write", json.dumps({"path": "force_demo/test.txt", "content": "hello jarvis", "confirm_overwrite": True}))
    await _exec_direct_tool(engine, "file_read", json.dumps({"path": "force_demo/test.txt"}))
    await _exec_direct_tool(engine, "file_edit", json.dumps({"path": "force_demo/test.txt", "old_text": "jarvis", "new_text": "autonomous agent"}))

    print("\n3) Memory store + hybrid search:")
    engine.memory.add_memory("Force CLI demo note about Playwright iframes and shadow DOM.", source="force_demo")
    await _exec_direct_tool(engine, "memory_search", json.dumps({"query": "Playwright iframes", "n_results": 2}))

    print("\n4) Browser navigate + snapshot + dom_query:")
    await _exec_direct_tool(engine, "browser_navigate", json.dumps({"url": "https://example.com"}))
    await _exec_direct_tool(engine, "browser_dom_query", json.dumps({"selector": "h1, a", "limit": 5}))

    print("\n5) NotifyUser (visual log):")
    await _exec_direct_tool(engine, "notify_user", json.dumps({"level": "info", "title": "Force CLI Demo", "body": "All smoke steps executed."}))

    print("\n6) Cleanup demo file:")
    await _exec_direct_tool(engine, "file_delete", json.dumps({"path": "force_demo/test.txt", "confirm_delete": True}))
    print("\n=== Demo finished ===\n", flush=True)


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
    if text == "/tools":
        for name, (_, desc, tier) in sorted(TOOL_REGISTRY.items()):
            print(f"  {name.ljust(24)} [{tier.ljust(10)}] {desc}")
        return True
    if text == "/status":
        print("Agent:", engine.agent_loop.get_status_summary())
        print("Browser:", engine.browser_session.health())
        print("Recorder:", await engine.recorder.status())
        print("Course:", engine.course_runner.control("status"))
        print("Leases:", engine.leases.snapshot())
        return True
    if text == "/pause":
        engine.agent_loop.pause_active()
        print("Paused active task.")
        return True
    if text == "/resume":
        engine.agent_loop.resume_active()
        print("Resumed active task.")
        return True
    if text == "/stop":
        engine.agent_loop.cancel_active("Stopped via force CLI.")
        engine.course_runner.cancel()
        print("Cancelled active task/course.")
        return True
    if text == "/yes":
        await engine.bus.emit(Event(priority=100, type="CONFIRMATION_RECEIVED", source="force_cli", payload={"choice": "yes"}))
        return True
    if text == "/no":
        await engine.bus.emit(Event(priority=100, type="CONFIRMATION_RECEIVED", source="force_cli", payload={"choice": "no"}))
        return True
    if text.startswith("/correct "):
        goal = text[len("/correct ") :].strip()
        engine.agent_loop.apply_correction(goal)
        print(f"Sent correction: {goal}")
        return True
    if text.startswith("/chat "):
        query = text[len("/chat ") :].strip()
        res = await engine.chat_worker.execute({"user_query": query})
        print(f"[CHAT profile={(res.data or {}).get('profile')}] {(res.data or {}).get('response') or res.error}")
        return True
    if text.startswith("/course "):
        url = text[len("/course ") :].strip()
        await _exec_direct_tool(engine, "course_start", json.dumps({"url": url}))
        return True
    if text.startswith("/tool "):
        rest = text[len("/tool ") :].strip()
        parts = rest.split(" ", 1)
        tool_name = parts[0]
        raw_args = parts[1] if len(parts) > 1 else "{}"
        await _exec_direct_tool(engine, tool_name, raw_args)
        return True
    if text == "/demo":
        await _run_demo(engine)
        return True

    # Default: send raw text command straight through Commander -> TaskEngine
    await engine.bus.emit(Event(priority=60, type="USER_SPEECH", source="force_cli", payload={"text": text}))
    return True


async def _amain(args) -> int:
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
        if args.tool:
            await _exec_direct_tool(engine, args.tool[0], args.tool[1:])
            return 0
        if args.cmd:
            await _handle_line(engine, args.cmd)
            # Wait for background task launched by Commander to settle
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
        await engine.shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(description="Jarvis 2.0 Force Text-Command Tester")
    parser.add_argument("--cmd", type=str, default=None, help="Send one natural-language command and wait for completion")
    parser.add_argument("--tool", nargs="+", default=None, help="Force-run a tool: --tool <name> '<json_args>'")
    parser.add_argument("--demo", action="store_true", help="Run safe smoke demo across core features")
    parser.add_argument("--headless", action="store_true", help="Run Chromium headless instead of visible")
    parser.add_argument("--cdp", action="store_true", help="Attach to debug Chromium via CDP (port 9222)")
    parser.add_argument("--timeout", type=float, default=120.0, help="Timeout (s) for --cmd mode")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_amain(args)))


if __name__ == "__main__":
    main()
