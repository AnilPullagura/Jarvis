# Jarvis 2.0

A **100% local** resilient autonomous voice, browser, and desktop assistant for Windows — built around a hierarchical `TaskEngine`, local Ollama model profiles (`qwen3.5` primary / `qwen3` fallback), persistent Playwright Chromium automation (launch or CDP attach, iframes, shadow DOM), deterministic `CourseRunner` recording skill, sandboxed file operations, continuous voice control, and hybrid SQLite + `sqlite-vec` + FTS5 memory.

No hosted AI APIs, paid search APIs, or AI credits are required.

## What's New (Resilient Autonomous Agent Upgrade)

See [docs/RESILIENT_AGENT_PLAN.md](docs/RESILIENT_AGENT_PLAN.md) for the full phase-by-phase status, [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/COURSE_RUNNER.md](docs/COURSE_RUNNER.md), [docs/RUNBOOK.md](docs/RUNBOOK.md), [docs/MODEL_BENCH.md](docs/MODEL_BENCH.md), and [docs/BASELINE.md](docs/BASELINE.md).

- **Typed, validated config** (`config.py` + `config/jarvis.yaml`): Pydantic `extra="forbid"` catches typos at startup. Inspect with `python -m jarvis2.config --print-effective`.
- **LLM profiles & context guard** (`LLMService` + `ContextManager`): `executor`, `chat`, `chat_deep`, `planner`, `verifier`, `vision`, `embed` profiles with automatic local fallback, `generate_structured(schema=...)`, `<think>` stripping before TTS/memory, compact tool schemas (≤ 600 tokens/node), untrusted-content fencing (`<untrusted_page_content>`), and rule-based `chat` vs `chat_deep` routing.
- **Browser Layer v2** (`BrowserSession` + `browser_guards.py`): `launch` or `cdp` attach mode (`scripts/start_debug_chromium.ps1`), iframe (`f1:e2`) and open shadow-DOM snapshots, `state_hash` + post-action diffs, `browser_wait_for`, `browser_dom_query`, allow-listed `browser_dom_patch`, restricted `browser_eval` (off by default), `browser_download_wait`, dialog auto-handling, crash recovery, password-field refusal, and YAML popup dismissal (`config/popup_rules.yaml`).
- **Hierarchical `TaskEngine`** (`cognition/task_engine/`): persisted `task_nodes`, deterministic-first `CriterionEvaluator`, rules-first blocker taxonomy, playbook recovery + failure bundles (`logs/failures/`), non-terminal `ask_user` escalation, live `TaskInbox` steering, stagnation & A-B-A-B loop detection, write-ahead `action_journal`, checkpoint/resume, per-task confirmation dedupe, transparent `snapshot_id` injection, and `LeaseManager` resource leases.
- **Recorder & `CourseRunner` Skill**: `media_element` (`MediaRecorder` via Playwright binding) + `ffmpeg_screen` segmented MKV capture, ffprobe/ffmpeg QA parser, safe slug naming & disk guard, `KeepAwake` power inhibitor, silent TTS mode during recording, deterministic lesson monitor loop, policy checkpoints (`each_lesson` / `every_n` / `until_end`), and `REPORT.md`.
- **Hybrid Memory** (`MemoryLayer` + `SqliteVecStore`): numbered SQL migrations, `sqlite-vec` + FTS5 BM25 merged with Reciprocal Rank Fusion (RRF), host/type metadata filtering, playbook promotion/decay, and `reindex()`.
- **Notifications, Retention & Supervisor**: `NotifyService` (UI event, optional `winotify` toast, TTS, `logs/notifications.jsonl`), log rotation & failure-bundle pruning (`retention.py`), heartbeat `Supervisor` (`supervisor.py`).
- **Opt-in Desktop Layer (Phase 10)**: `desktop.enabled: false` by default. `UIASession`, `DesktopPolicy` (app allowlist, password-field refusal, always-confirm), `ScreenDiffTracker` (changed/settled/stuck), and `OverlayController` (teach-mode point/circle/note).
- **Force Text-Command Console** (`scripts/force_command.py`): test **every feature in real time via text commands** with no microphone required.

## Quick Start

### 1. Install dependencies & browser binary

```powershell
pip install -r requirements.txt
python -m playwright install chromium
```

### 2. Local Ollama models

```powershell
. .\scripts\ollama_env.ps1      # 16 GB RAM recommended settings
ollama pull llama3.2:latest     # or primary: qwen3.5:4b & qwen3.5:9b
ollama pull nomic-embed-text
ollama pull moondream           # optional vision fallback
```

### 3. Verify environment

```powershell
python -m jarvis2.core.startup_check
python -m jarvis2.config --print-effective
```

### 4. Run Jarvis

```powershell
python run_jarvis.py      # Full backend + Ultron orb UI
python start_jarvis.py    # Headless backend only
```

## Testing Every Feature Without Voice (`scripts/force_command.py`)

Interactive real-time console (no microphone needed, visible Chromium window by default):

```powershell
python scripts/force_command.py
```

One-shot live smoke tour across core features:

```powershell
python scripts/force_command.py --demo
```

One-shot natural-language command (routes through `Commander` → `TaskEngine` → Ollama):

```powershell
python scripts/force_command.py --cmd "open https://example.com"
```

One-shot direct deterministic tool calls (PowerShell-friendly `key=value` or JSON):

```powershell
python scripts/force_command.py --tool file_write path=notes/test.txt content=hello
python scripts/force_command.py --tool file_read path=notes/test.txt
python scripts/force_command.py --tool browser_navigate url=https://example.com
python scripts/force_command.py --tool browser_dom_query selector=h1 limit=5
python scripts/force_command.py --tool memory_search query=playwright
python scripts/force_command.py --tool system_find_file target=test.txt open_if_unique=false
python scripts/force_command.py --tool notify_user level=info title=Test body="Hello from CLI"
```

Inside the interactive `jarvis>` prompt you can also use `/check`, `/tools`, `/status`, `/chat <msg>`, `/pause`, `/resume`, `/stop`, `/yes`, `/no`, `/correct <new goal>`, `/course <url>`, `/demo`, and `/quit`.

## Automated Test Suite

```powershell
python -m pytest tests -v
```

Uses temporary directories and local HTTP servers (including `tests/e2e/mock_course.py` with iframe, shadow DOM, popup modal, locked lesson, and quiz) — no public websites required.
