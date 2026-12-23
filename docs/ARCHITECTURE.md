# Jarvis 2.0 Architecture

```text
Voice / UI / force_command.py
        │
        ▼
   Commander ──▶ TaskEngine (via AgentLoop façade)
                    │  ├─ Hierarchical task_nodes (SQLite)
                    │  ├─ CriterionEvaluator (deterministic first, LLM judge second)
                    │  ├─ Blocker classifier & RecoveryCoordinator (playbooks + failure bundles)
                    │  ├─ TaskInbox (live steering) & StagnationDetector
                    │  ├─ Write-ahead action_journal & checkpoint/resume
                    │  └─ LeaseManager (browser_page, recorder, speaker, microphone)
                    │
                    ├─▶ CourseRunner skill (deterministic state machine)
                    ├─▶ LLMService (profiles, compact tools, JSON-schema format, thinking-strip)
                    ├─▶ Workers: Browser (CDP/launch, iframes, shadow DOM) · Media · Recorder
                    │            File · Research (SearXNG) · System · Vision · Chat · Voice · Desktop (opt-in)
                    ├─▶ NotifyService (UI events, optional toast, TTS, notifications.jsonl)
                    └─▶ MemoryLayer (SQLite WAL + migrations + sqlite-vec + FTS5 RRF)
```

## Key Safety Guarantees

1. **Strict schemas & policy tiers:** All tools are Pydantic models with `extra="forbid"` and declared tiers (`safe`, `guarded`, `restricted`, `confirm`).
2. **Untrusted content fencing:** Web/screen observations are wrapped in `<untrusted_page_content>` tags and treated as data only.
3. **Per-task confirmation dedupe:** `executed_confirmed_keys` lives on `AgentTaskState`, so repeat workflows across tasks work while intra-task duplicates are blocked.
4. **No silent self-contamination:** `RecorderManager` enables `VoiceWorker.set_silent(True)` while recording.
5. **No destructive surprises:** `browser_eval` is disabled by default; password/payment fields are refused; desktop control is opt-in (`desktop.enabled: false`).
