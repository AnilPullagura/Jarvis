"""Automated verification suite for Jarvis Upgrade Build Plan (all 13 required cases)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import parse_qs, urlparse

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvis2.cognition.tool_schemas import validate_tool_call
from jarvis2.core.agent_loop import AgentLoop
from jarvis2.core.cancel_token import create_task_token
from jarvis2.core.command_router import is_echo, route_command
from jarvis2.core.diagnostics import redact_sensitive
from jarvis2.core.event_bus import EventBus
from jarvis2.core.observation_engine import ObservationEngine
from jarvis2.core.startup_check import check_local_dependencies
from jarvis2.memory.memory_layer import MemoryLayer
from jarvis2.services.llm_service import LLMService
from jarvis2.workers.browser_session import BrowserSession, validate_http_url
from jarvis2.workers.browser_worker import BrowserWorker
from jarvis2.workers.file_worker import FileWorker
from jarvis2.workers.github_ops import GitHubOperations
from jarvis2.workers.research_worker import ResearchWorker
from jarvis2.workers.system_worker import SystemWorker


# --- Local Test HTTP Server (no public websites) ---

class _LocalTestHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
        return

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/search":
            qs = parse_qs(parsed.query)
            q = qs.get("q", [""])[0]
            base = f"http://127.0.0.1:{self.server.server_port}"
            body = json.dumps(
                {
                    "query": q,
                    "results": [
                        {"title": "Source Alpha", "url": f"{base}/source-a", "content": "Alpha snippet"},
                        {"title": "Broken Source", "url": f"{base}/source-fail", "content": "Will 500"},
                        {"title": "Source Beta", "url": f"{base}/source-b", "content": "Beta snippet"},
                    ],
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed.path == "/source-a":
            html = (
                "<html><head><title>Source Alpha</title></head><body><article>"
                "<h1>Local Assistant Research Alpha</h1>"
                "<p>" + ("Playwright automation enables deterministic browser control locally. " * 12) + "</p>"
                "</article></body></html>"
            )
            self._send_html(html)
            return

        if parsed.path == "/source-b":
            html = (
                "<html><head><title>Source Beta</title></head><body><article>"
                "<h1>Local Assistant Research Beta</h1>"
                "<p>" + ("SQLite with vector extensions supports offline semantic memory search. " * 12) + "</p>"
                "</article></body></html>"
            )
            self._send_html(html)
            return

        if parsed.path == "/source-fail":
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b"Internal error")
            return

        if parsed.path == "/page1":
            html = """
            <html><head><title>Test Page 1</title></head><body>
              <h1>Welcome</h1>
              <label for="name-input">Username</label>
              <input id="name-input" type="text" placeholder="Enter name" />
              <button id="go-btn" onclick="document.getElementById('out').innerText = 'Hello ' + document.getElementById('name-input').value;">Submit</button>
              <a href="/page2">Go to Page 2</a>
              <button style="display:none">Hidden Button</button>
              <div id="out"></div>
            </body></html>
            """
            self._send_html(html)
            return

        if parsed.path == "/page2":
            self._send_html("<html><head><title>Test Page 2</title></head><body><h1>Arrived Page 2</h1></body></html>")
            return

        self.send_response(404)
        self.end_headers()

    def _send_html(self, html: str):
        data = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture(scope="module")
def local_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _LocalTestHandler)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


# --- Fake Ollama Client for deterministic LLM tests ---

class _FakeOllamaClient:
    def __init__(self, responses: List[Dict[str, Any]]):
        self.responses = list(responses)
        self.calls: List[Dict[str, Any]] = []

    def chat(self, **kwargs):
        self.calls.append(kwargs)
        if not self.responses:
            return {"message": {"content": '{"tool": "task_complete", "arguments": {"summary": "done"}}'}}
        return self.responses.pop(0)


# --- Tests 1, 2, 3: File Safety & Verification ---

def test_file_path_traversal_rejected(tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside_with_documents_name = tmp_path / "fake_Documents_outside" / "evil.txt"
    outside_with_documents_name.parent.mkdir()

    bus = EventBus()
    fw = FileWorker(bus, allowed_roots=[allowed], default_output=allowed)

    async def run():
        assert not await fw.validate({"action": "write", "path": "../../outside.txt", "content": "nope"})
        assert not await fw.validate({"action": "write", "path": str(outside_with_documents_name), "content": "nope"})
        res = await fw.execute({"action": "write", "path": "../../outside.txt", "content": "nope"})
        assert not res.success
        res2 = await fw.execute({"action": "write", "path": str(outside_with_documents_name), "content": "nope"})
        assert not res2.success
        assert not outside_with_documents_name.exists()

    asyncio.run(run())


def test_file_write_and_verification(tmp_path):
    out_dir = tmp_path / "jarvis_out"
    bus = EventBus()
    fw = FileWorker(bus, allowed_roots=[out_dir], default_output=out_dir)
    oe = ObservationEngine(bus, allowed_roots=[out_dir])

    async def run():
        # Normal nested write
        res = await fw.execute({"action": "write", "path": "notes/test.txt", "content": "hello jarvis"})
        assert res.success
        assert await oe._verify_reality("FileWorker", res.data)

        # Read returns exact saved content
        read_res = await fw.execute({"action": "read", "path": "notes/test.txt"})
        assert read_res.success
        assert read_res.data["content"] == "hello jarvis"

        # Empty file allowed when intentionally empty
        empty_res = await fw.execute({"action": "write", "path": "notes/empty.txt", "content": ""})
        assert empty_res.success
        assert await oe._verify_reality("FileWorker", empty_res.data)

        # Edit unique fragment
        edit_res = await fw.execute(
            {"action": "edit", "path": "notes/test.txt", "old_text": "jarvis", "new_text": "world"}
        )
        assert edit_res.success
        assert await oe._verify_reality("FileWorker", edit_res.data)
        assert (out_dir / "notes/test.txt").read_text(encoding="utf-8") == "hello world"

        # Move, rename, copy, delete verification
        cp_res = await fw.execute({"action": "copy", "path": "notes/test.txt", "destination": "notes/copy.txt"})
        assert cp_res.success and await oe._verify_reality("FileWorker", cp_res.data)

        rn_res = await fw.execute({"action": "rename", "path": "notes/copy.txt", "new_name": "renamed.txt"})
        assert rn_res.success and await oe._verify_reality("FileWorker", rn_res.data)

        mv_res = await fw.execute({"action": "move", "path": "notes/renamed.txt", "destination": "sub/moved.txt"})
        assert mv_res.success and await oe._verify_reality("FileWorker", mv_res.data)

        del_blocked = await fw.execute({"action": "delete", "path": "sub/moved.txt"})
        assert not del_blocked.success
        assert del_blocked.data["requires_confirmation"] is True
        assert (out_dir / "sub/moved.txt").exists()

        del_ok = await fw.execute({"action": "delete", "path": "sub/moved.txt", "confirm_delete": True})
        assert del_ok.success and await oe._verify_reality("FileWorker", del_ok.data)

    asyncio.run(run())


def test_file_overwrite_protection(tmp_path):
    out_dir = tmp_path / "out"
    bus = EventBus()
    fw = FileWorker(bus, allowed_roots=[out_dir], default_output=out_dir)

    async def run():
        res1 = await fw.execute({"action": "write", "path": "keep.txt", "content": "original"})
        assert res1.success

        res2 = await fw.execute({"action": "write", "path": "keep.txt", "content": "clobbered"})
        assert not res2.success
        assert res2.data["requires_confirmation"] is True
        assert (out_dir / "keep.txt").read_text(encoding="utf-8") == "original"

        res3 = await fw.execute(
            {"action": "write", "path": "keep.txt", "content": "updated", "confirm_overwrite": True}
        )
        assert res3.success
        assert (out_dir / "keep.txt").read_text(encoding="utf-8") == "updated"

    asyncio.run(run())


# --- Test 4: Invalid Model Tool Calls Rejected & No 20s Delay ---

def test_invalid_tool_calls_rejected_and_fast_consecutive_calls(tmp_path):
    val_bad_tool, err1 = validate_tool_call({"tool": "delete_everything", "arguments": {}})
    assert val_bad_tool is None and "Unknown tool" in err1

    val_bad_arg, err2 = validate_tool_call(
        {"tool": "browser_click", "arguments": {"ref": "e1", "snapshot_id": "snap-1", "extra": 123}}
    )
    assert val_bad_arg is None and "Invalid arguments" in err2

    diag_path = tmp_path / "diag.jsonl"
    fake_client = _FakeOllamaClient(
        [
            {"message": {"content": '{"tool": "bogus_tool", "arguments": {}}'}},
            {"message": {"content": '{"tool": "bogus_tool", "arguments": {"bad": 1}}'}},
        ]
    )
    llm = LLMService(client=fake_client, diagnostics_path=str(diag_path))

    async def run():
        t0 = time.perf_counter()
        validated, err = await llm.select_tool("sys", "user")
        elapsed = time.perf_counter() - t0
        assert validated is None
        assert err is not None
        assert len(fake_client.calls) == 2  # initial + 1 retry
        assert elapsed < 5.0  # no 20s delay!
        assert diag_path.exists()
        assert "duration_ms" in diag_path.read_text(encoding="utf-8")

    asyncio.run(run())


# --- Tests 5 & 6: Browser Snapshot Click/Fill + Stale Ref Rejection ---

def test_browser_snapshot_click_fill_and_stale_ref(tmp_path, local_server):
    pytest.importorskip("playwright")
    if check_local_dependencies(check_ollama=False).missing_binaries:
        pytest.skip("Playwright Chromium binary not yet installed")

    assert validate_http_url("file:///etc/passwd") is None
    assert validate_http_url("javascript:alert(1)") is None

    session = BrowserSession(profile_dir=tmp_path / "profile", headless=True, action_timeout_ms=10000)

    async def run():
        try:
            snap1 = await session.navigate(f"{local_server}/page1")
            assert snap1["snapshot_id"].startswith("snap-")
            names = [e["name"] for e in snap1["elements"]]
            assert "Hidden Button" not in names

            input_el = next(e for e in snap1["elements"] if e["role"] == "textbox")
            submit_el = next(e for e in snap1["elements"] if e["name"] == "Submit")

            snap2 = await session.fill(input_el["ref"], snap1["snapshot_id"], "JarvisUser")
            assert snap2["snapshot_id"] != snap1["snapshot_id"]

            # Stale snapshot_id must be rejected!
            with pytest.raises(ValueError, match="Stale snapshot_id"):
                await session.click(submit_el["ref"], snap1["snapshot_id"])

            submit_el2 = next(e for e in snap2["elements"] if e["name"] == "Submit")
            await session.click(submit_el2["ref"], snap2["snapshot_id"])
            text_res = await session.read_text()
            assert "Hello JarvisUser" in text_res["content"]

            link_el = next(e for e in (await session.snapshot())["elements"] if e["name"] == "Go to Page 2")
            snap4 = await session.click(link_el["ref"], session.latest_snapshot.snapshot_id)
            assert "/page2" in snap4["url"]
        finally:
            await session.close()

    asyncio.run(run())


# --- Tests 7, 8, 9: Cancel, Pause/Resume, Correction ---

def test_agent_loop_cancel_pause_resume_and_correction(tmp_path):
    assert is_echo("I am pausing the task now", "I am pausing the task now")
    assert not is_echo("stop", "Here is a summary of your search results.")
    assert route_command("open the history page instead", task_active=True).kind == "correction"
    assert route_command("what are you doing", task_active=True).kind == "status_question"
    assert route_command("pause", task_active=True).kind == "pause"
    assert route_command("resume", task_active=True).kind == "resume"
    assert route_command("stop", task_active=True).kind == "stop"

    mem = MemoryLayer(db_path=tmp_path / "agent.db", vector_search=False)
    bus = EventBus()

    class _StepLLM:
        def __init__(self, steps):
            self.steps = list(steps)
            self.seen_goals = []

        async def select_tool(self, system_prompt, user_prompt, allowed_tools=None):
            from jarvis2.cognition.tool_schemas import ValidatedToolCall
            goal = ""
            if user_prompt.lstrip().startswith("{"):
                goal = json.loads(user_prompt).get("goal", "")
            else:
                for line in user_prompt.splitlines():
                    if line.startswith("GOAL:"):
                        goal = line[len("GOAL:"):].strip()
                        break
            self.seen_goals.append(goal)
            if not self.steps:
                return ValidatedToolCall(tool="task_complete", arguments={"summary": "ok"}), None
            name, args = self.steps.pop(0)
            return ValidatedToolCall(tool=name, arguments=args), None

    async def run():
        # 7. Cancellation stops multi-step task
        executed = []
        llm_cancel = _StepLLM(
            [
                ("browser_snapshot", {}),
                ("browser_snapshot", {}),
                ("browser_snapshot", {}),
            ]
        )

        async def exec_cancel(tool, args, ct):
            executed.append(tool)
            if len(executed) == 1:
                loop_cancel.cancel_active("user said stop")
            return {"success": True, "data": {"snapshot_id": f"snap-{len(executed)}"}}

        loop_cancel = AgentLoop(bus, llm_cancel, mem, exec_cancel)
        state = await loop_cancel.run_task("Browse site")
        assert state.status == "cancelled"
        assert len(executed) == 1
        assert mem.get_task(state.task_id)["status"] == "cancelled"

        # 8. Pause and resume preserve progress
        pause_llm = _StepLLM([("browser_snapshot", {}), ("browser_snapshot", {})])
        step_hits = []

        async def exec_pause(tool, args, ct):
            step_hits.append(len(step_hits) + 1)
            return {"success": True, "data": {"url": "http://127.0.0.1/page1"}}

        loop_pause = AgentLoop(bus, pause_llm, mem, exec_pause)
        t = asyncio.create_task(loop_pause.run_task("Inspect page"))
        await asyncio.sleep(0.05)
        loop_pause.pause_active()
        assert loop_pause.active_task is None or loop_pause.active_task.status in ("paused", "completed")
        if loop_pause.active_task and loop_pause.active_task.status == "paused":
            loop_pause.resume_active()
        state2 = await t
        assert state2.status == "completed"
        assert len(step_hits) == 2

        # 9. Correction updates goal for subsequent steps
        corr_llm = _StepLLM([("browser_snapshot", {}), ("browser_snapshot", {})])

        async def exec_corr(tool, args, ct):
            if len(corr_llm.seen_goals) == 1:
                loop_corr.apply_correction("Open commit history instead")
            return {"success": True, "data": {"snapshot_id": "snap-1"}}

        loop_corr = AgentLoop(bus, corr_llm, mem, exec_corr)
        await loop_corr.run_task("Open repository home")
        assert "Open commit history instead" in corr_llm.seen_goals[-1]

    asyncio.run(run())


# --- Test 10: Research combines multiple sources & cites URLs ---

def test_research_multi_source_and_skips_failed(tmp_path, local_server):
    out_dir = tmp_path / "reports"
    bus = EventBus()
    fw = FileWorker(bus, allowed_roots=[out_dir], default_output=out_dir)
    oe = ObservationEngine(bus, allowed_roots=[out_dir])
    rw = ResearchWorker(bus, file_worker=fw, searxng_url=local_server, max_sources=3)

    async def run():
        res = await rw.execute({"topic": "local assistant", "save_report": True})
        assert res.success
        urls = [s["url"] for s in res.data["sources"]]
        assert f"{local_server}/source-a" in urls
        assert f"{local_server}/source-b" in urls
        assert f"{local_server}/source-fail" in res.data["failed_urls"]
        assert res.data["report_path"] is not None
        report_text = Path(res.data["report_path"]).read_text(encoding="utf-8")
        assert f"{local_server}/source-a" in report_text
        assert f"{local_server}/source-b" in report_text
        assert await oe._verify_reality(
            "FileWorker",
            {"action": "write", "path": res.data["report_path"], "expected_content": report_text},
        )

    asyncio.run(run())


# --- Test 11: Ambiguous file matches & shell injection rejection ---

def test_system_worker_ambiguous_files_and_shell_safety(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "report_2025.txt").write_text("a", encoding="utf-8")
    (docs / "report_2026.txt").write_text("b", encoding="utf-8")

    bus = EventBus()
    mem = MemoryLayer(db_path=tmp_path / "sys.db", vector_search=False)
    sw = SystemWorker(bus, memory_layer=mem, search_roots=[docs])

    async def run():
        # Shell metacharacters rejected
        assert not await sw.validate({"action": "open_app", "target": "notepad & calc"})
        bad_res = await sw.execute({"action": "open_app", "target": "notepad;whoami"})
        assert not bad_res.success

        # Multiple matching files must NOT auto-open
        res = await sw.execute({"action": "find_file", "target": "report", "open_if_unique": True})
        assert not res.success
        assert res.data["ambiguous"] is True
        assert len(res.data["matches"]) == 2

        # Unique file match succeeds without opening (open_if_unique=False)
        uniq = await sw.execute({"action": "find_file", "target": "2026", "open_if_unique": False})
        assert uniq.success
        assert uniq.data["file_path"].endswith("report_2026.txt")

    asyncio.run(run())


# --- Test 12: Semantic memory retrieval & persistence across restart ---

def test_memory_semantic_retrieval_and_restart(tmp_path):
    db_file = tmp_path / "jarvis_mem.db"

    def fake_embed(text: str) -> List[float]:
        t = text.lower()
        return [
            1.0 if any(w in t for w in ("cat", "kitten", "feline")) else 0.0,
            1.0 if any(w in t for w in ("coffee", "espresso", "latte")) else 0.0,
            1.0 if any(w in t for w in ("python", "playwright", "browser")) else 0.0,
        ]

    m1 = MemoryLayer(db_path=db_file, embedder=fake_embed, vector_search=True)
    m1.store_pattern("user_name", "Anil")
    m1.add_memory("My feline loves sleeping near the heater.", source="note:pets")
    m1.add_memory("I prefer dark roast espresso in the morning.", source="note:drinks")
    m1.save_task("t-1", "Check commits", "paused", [{"tool": "browser_navigate"}], "at repo")

    # Reopen from disk to simulate restart
    m2 = MemoryLayer(db_path=db_file, embedder=fake_embed, vector_search=True)
    assert m2.get_pattern("user_name") == "Anil"
    assert m2.get_task("t-1")["status"] == "paused"

    hits = m2.semantic_search_with_meta("where is my cat?", n_results=1)
    assert len(hits) == 1
    assert "feline" in hits[0]["content"]
    assert hits[0]["source"] == "note:pets"
    assert hits[0]["timestamp"]


# --- Test 13: Confirmed actions (PR creation) do not run before approval ---

def test_pr_creation_requires_confirmation(tmp_path):
    called = []
    mem = MemoryLayer(db_path=tmp_path / "pr.db", vector_search=False)
    bus = EventBus()

    class _PRLLM:
        def __init__(self):
            self.sent = False

        async def select_tool(self, system_prompt, user_prompt, allowed_tools=None):
            from jarvis2.cognition.tool_schemas import ValidatedToolCall
            if not self.sent:
                self.sent = True
                return ValidatedToolCall(tool="github_create_pr", arguments={"title": "Upgrade Jarvis", "base": "master"}), None
            return ValidatedToolCall(tool="task_complete", arguments={"summary": "PR done"}), None

    async def exec_pr(tool, args, ct):
        called.append((tool, dict(args)))
        return {"success": True, "data": {"url": "https://github.com/example/repo/pull/1"}}

    async def run():
        loop = AgentLoop(bus, _PRLLM(), mem, exec_pr)
        t = asyncio.create_task(loop.run_task("Create PR for upgrade"))
        await asyncio.sleep(0.1)
        # Must NOT have executed before approval!
        assert called == []
        assert loop.active_task is not None
        assert loop.active_task.status == "waiting_confirmation"

        # Decline -> never executes
        loop.resolve_confirmation(False)
        state = await t
        assert state.status == "cancelled"
        assert called == []

        # Approve -> executes once
        loop2 = AgentLoop(bus, _PRLLM(), mem, exec_pr)
        t2 = asyncio.create_task(loop2.run_task("Create PR for upgrade"))
        await asyncio.sleep(0.1)
        assert called == []
        loop2.resolve_confirmation(True)
        state2 = await t2
        assert state2.status == "completed"
        assert len(called) == 1
        assert called[0][1]["confirmed"] is True

    asyncio.run(run())


def test_diagnostics_redaction():
    cleaned = redact_sensitive({"password": "abc", "token": "ghp_1234567890123456789012345", "note": "ok"})
    assert cleaned["password"] == "[REDACTED]"
    assert cleaned["token"] == "[REDACTED]"
    assert cleaned["note"] == "ok"
