# Jarvis 2.0 → Resilient Autonomous Agent — Implemented Plan

Repo: `AnilPullagura/Jarvis` (baseline `53bd24e`). Target: Windows, 16 GB RAM, i5-13th gen, Intel Iris Xe, 100% local.

## Implementation Status Summary

| Phase | Scope | Status | Primary Modules |
| --- | --- | --- | --- |
| Phase 0 | Baseline, legacy quarantine, per-task confirmed keys (G10), startup check table, `pyproject.toml` | Implemented & tested | `docs/BASELINE.md`, `src/jarvis2/_legacy/`, `src/jarvis2/core/startup_check.py`, `pyproject.toml` |
| Phase 6 | Typed Pydantic config (G23), LLM profiles (`qwen3.5` primary / `qwen3` fallback), `generate_structured`, `strip_thinking`, compact tool schemas (G13), `ContextManager` (G17), untrusted fencing, `ChatWorker` routing | Implemented & tested | `config/jarvis.yaml`, `src/jarvis2/config.py`, `src/jarvis2/cognition/tool_schemas.py`, `src/jarvis2/cognition/context.py`, `src/jarvis2/services/llm_service.py`, `src/jarvis2/workers/chat_worker.py`, `scripts/ollama_env.ps1` |
| Phase 1 | CDP attach mode, iframe + shadow-DOM snapshots, `state_hash` + diffs, `browser_wait_for`, `browser_dom_query`, `browser_dom_patch`, restricted `browser_eval`, `browser_download_wait`, dialog handling, crash recovery, popup watcher (`config/popup_rules.yaml`), password guard | Implemented & tested (real Chromium) | `src/jarvis2/workers/browser_session.py`, `src/jarvis2/workers/browser_guards.py`, `src/jarvis2/workers/browser_worker.py`, `config/popup_rules.yaml`, `scripts/start_debug_chromium.ps1` |
| Phase 2 | Hierarchical `TaskEngine` (`Plan`/`PlanNode`/`Criterion`/`PlanPatch`), rules-first blocker taxonomy, deterministic-first verifier, playbook recovery, failure bundles (G24), non-terminal `ask_user` escalation (G3), live `TaskInbox` (G8), stagnation detector, write-ahead `action_journal` (G20), checkpoint/resume (G4), per-task confirmation dedupe (G10), transparent `snapshot_id` injection (G14), `LeaseManager` (G19) | Implemented & tested | `src/jarvis2/cognition/task_engine/*`, `src/jarvis2/core/agent_loop.py`, `src/jarvis2/core/leases.py` |
| Phase 3 | `RecorderManager` (`media_element` + `ffmpeg_screen`), QA parser (`blackdetect`, `freezedetect`, `volumedetect`, duration), safe slug naming & disk guard, `KeepAwake` power inhibitor, `VoiceWorker.set_silent(True)` (G18) | Implemented & tested | `src/jarvis2/workers/recorder/*`, `src/jarvis2/core/power.py`, `src/jarvis2/workers/voice_worker.py` |
| Phase 4 | `CourseRunner` deterministic skill (discovery, monitor loop, stall nudge, popup sweeps, `CoursePolicy` checkpoints, resume, `REPORT.md`, course voice commands) | Implemented & tested | `src/jarvis2/skills/base.py`, `src/jarvis2/skills/course_runner.py`, `config/course_policy.yaml`, `src/jarvis2/core/command_router.py` |
| Phase 5 | Numbered SQLite migrations, `VectorStore`/`SqliteVecStore`, FTS5 + vector RRF hybrid retrieval, host/type metadata filtering, playbook promotion & decay, `reindex()`, `nomic-embed-text` task prefixes | Implemented & tested | `src/jarvis2/memory/migrations/*.sql`, `src/jarvis2/memory/vector_store.py`, `src/jarvis2/memory/memory_layer.py` |
| Phase 7 | `NotifyService` (EventBus + optional `winotify` + TTS + `logs/notifications.jsonl`), course `REPORT.md` | Implemented & tested | `src/jarvis2/services/notify.py` |
| Phase 8 | Local `MockCourseServer` (iframe, shadow DOM, popup modal, locked lesson, quiz, login wall) + comprehensive pytest suite | Implemented & tested | `tests/e2e/mock_course.py`, `tests/test_resilient_agent.py`, `tests/test_jarvis_upgrade.py` |
| Phase 9 | Heartbeat `Supervisor`, `retention.py` log rotation & failure-bundle pruning, CDP-safe shutdown, typed config CLI (`--print-effective`), docs | Implemented & tested | `src/jarvis2/core/supervisor.py`, `src/jarvis2/core/retention.py`, `docs/*` |
| Phase 10 | Desktop computer-use layer (opt-in `desktop.enabled: false`): `UIASession`, `DesktopPolicy` (app allowlist, password refusal, always-confirm), `ScreenDiffTracker` (changed/settled/stuck), `OverlayController` (point/circle/note) | Implemented & tested | `src/jarvis2/workers/desktop/*`, `src/jarvis2/perception/screen_stream.py`, `src/jarvis2/ui/overlay.py` |
| Force Testing | Headless/visible text-command console (`--cmd`, `--tool`, `--demo`, interactive REPL) so every feature can be tested in real time without voice/mic | Implemented | `scripts/force_command.py` |

## Deferred / Hardware-Pending Verification Items

- Pulling `qwen3.5:4b`, `qwen3.5:9b`, `qwen3:4b-instruct`, and `qwen3:8b` in Ollama and running the 4-hour soak / live model benchmark (`docs/MODEL_BENCH.md`). Currently `llama3.2:latest`, `moondream:latest`, and `nomic-embed-text:latest` are installed and used cleanly as local fallback models.
- Installing full `ffmpeg` + `ffprobe` on system PATH (Playwright ships `ffmpeg-win64.exe` without `ffprobe`).
- Full live desktop `SendInput`/hook takeover tests (`desktop.enabled` remains `false` by default until manually verified on the target desktop).
