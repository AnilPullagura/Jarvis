# Jarvis 2.0 → Resilient Autonomous Agent — Plan & Plan v2 Status

Repo: `AnilPullagura/Jarvis`. Target: Windows, 16 GB RAM, i5-13th gen, Intel Iris Xe, 100% local.

## Plan v2 Status (Audit Fixes Wired & Verified)

| Item | Status | Evidence / Notes |
| --- | --- | --- |
| A1 Default path = planned | **Wired & tested** | `needs_planner()` auto-plans multi-step goals in `TaskEngine.run_task`; `test_a1_default_path_plans_multistep_goals` |
| A2 7-rung failure ladder | **Wired & tested** | Repair → narrow tools → `planner` profile → `RecoveryCoordinator` (playbook + rules) → `PlanPatch` (`add_after`/`remove`/`reorder`/`update_criteria`/`replace_goal`) → `waiting_user` → failure bundle; `test_a2_a8_repair_ladder_and_playbook_recovery` |
| A3 Real verification | **Wired & tested** | `CriterionEvaluator` rejects premature `task_complete`; `test_a3_verifier_blocks_lying_complete` |
| A4 Idempotent side-effects & reconciliation | **Wired & tested** | Only `_READ_ONLY_TOOLS` auto-retry; `resume_task()` reconciles `action_journal` intents; `test_a4_no_retry_on_side_effects_and_reconcile_on_resume` |
| A5 Real stream abort on timeout | **Wired & tested** | `LLMService._run_chat_abortable()` streams real Ollama calls (fixed `_is_fake_client` bug caught in live run!), closes stream on timeout; `test_a5_stream_abort_prevents_zombie_block` |
| A6 `ContextManager` wired | **Wired & tested** | Every `TaskEngine` step calls `self.context_mgr.assemble(...)` with `<untrusted_page_content>` fencing and graceful shrinking |
| A7 `LeaseManager` wired | **Wired & tested** | `TaskEngine._execute_tool_with_leases()` acquires `browser_page` / `recorder` leases |
| A8 Real `host` keying | **Wired & tested** | `task.current_host` parsed from `task.current_url`, never JSON observation; playbook promotion verified for `courses.local` |
| A9 Dispatcher gaps closed | **Wired & tested** | Implemented & dispatched `vision_locate` and `desktop_wait_for`; removed `os._exit(0)` from `UIAdapter` |
| B3 Async hygiene | **Wired** | Blocking SQLite & embedding calls in `TaskEngine` run via `asyncio.to_thread()` |
| B4 Observation compression | **Wired & tested** | `compress_observation()` ranks interactive elements (inputs/buttons/video first) & skips unchanged `state_hash` |
| B7 Thinking budget floor | **Wired** | Enforces `num_predict >= think_budget_tokens + 512` for thinking profiles |
| B8 Explicit fallback warning | **Verified live** | Prints warning at startup (`qwen3.5:4b -> qwen3:4b-instruct`), provides `refresh_models()` and `get_active_model_status()` |
| C1 Takeover & Esc-Esc kill switch | **Implemented & tested** | `TakeoverMonitor` flushes queue & halts in < 200 ms; `test_c1_takeover_monitor_halts_under_200ms` (desktop remains opt-in `desktop.enabled: false`) |
| C2 Unified confirmation table | **Wired** | Covers `file_delete`, `github_create_pr`, `confirm`-tier tools, and sensitive `desktop_*` actions |
| D2 CourseRunner agent hand-off | **Wired** | Invokes optional `agent_handoff` callback if DOM discovery yields 0 lessons |
| E1/E2 Trace store, replay & metrics | **Verified live** | Writes `logs/traces.jsonl`; inspected via `scripts/replay.py` and `scripts/metrics.py` |

## Live Runtime Bugs Found & Fixed (2026-12-25)

1. **`file_read` crashed with `int(None)`:** Pydantic passed `max_bytes: null` and `int(params.get("max_bytes", default))` failed. Fixed `max_bytes` and `limit` in `src/jarvis2/workers/file_worker.py`.
2. **All 54 tools sent on CPU (`httpx.ReadTimeout`):** Added `select_default_tool_subset()` in `TaskEngine` to pick a tight ≤10-tool subset automatically.
3. **Real Ollama streaming disabled after `_list_installed_models()`:** `use_stream = self._client is None` became `False` after client initialization. Added `self._is_fake_client` so real Ollama calls always stream and abort cleanly.
4. **Premature `task_complete` check blocked valid recovery:** `REPAIR:` formatting hints no longer block a subsequent valid `task_complete`.
5. **`UIAdapter` killed process before graceful shutdown:** Removed `os._exit(0)`, added `stop()`, and wired `ESCALATION`, `PROGRESS`, `CONFIRMATION_REQUIRED`, `TASK_COMPLETED`, `TASK_FAILED`, and incoming UI control actions.

## Measured Local Ollama Footprint (`ollama ps`, 2026-12-25)

| Model | Size | Processor | Context |
| --- | --- | --- | --- |
| `qwen3:4b-instruct` | 4.1 GB | 100% CPU | 8192 |
| `nomic-embed-text:latest` | 565 MB | 100% CPU | 2048 |

## Remaining Hardware/Follow-Up Items

- Upgrade Ollama (`0.20.3` → `0.40.25`) if you want to pull `qwen3.5:4b` / `qwen3.5:9b` and run comparative benchmarks (Stage B1).
- Wire Win32 low-level mouse/keyboard hook feed into `TakeoverMonitor` before setting `desktop.enabled: true`.
- Run a 4-hour soak test on `tests/e2e/mock_course.py` once platform adapters are finalized.

## Plan v3 Status (`docs/IMPLEMENTATION_REPORT_V3.md`)

See [`docs/IMPLEMENTATION_REPORT_V3.md`](IMPLEMENTATION_REPORT_V3.md) and raw evidence in [`docs/evidence/2026-12-29/`](evidence/2026-12-29/):
- **Done & tested:** A1–A7 (`SessionContext`, `FollowUpResolver`, state-aware tool subsets, `ask_user` free-text reply + cap, hidden-queue rejection, deterministic idle reminder), B1–B5 (separate deadlines + warm `prefill_tps`, typed failures, timeout ladder without 9B escalation, prefill-abortable `httpx` streaming, 10s heartbeats).
- **Partial / not done:** B6 (fast lane + `keep_alive: -1` done; multi-action chunking not done), B7–B9 (pending), C1–C3 (stubbed & disabled by default), C4–C6 (deferred).
