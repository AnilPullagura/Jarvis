# Jarvis 2.0

A **100% local** personal voice and desktop assistant for Windows built around a local Ollama tool-calling agent loop, persistent Playwright Chromium automation, sandboxed file operations, continuous voice control, and SQLite + `sqlite-vec` memory.

No hosted AI APIs, paid search APIs, or AI credits are required.

## Capabilities

- **Local Tool-Calling Agent Loop** (`AgentLoop` + `LLMService`): Observes state, asks the local Ollama model for one Pydantic-validated tool call, executes it via deterministic workers, verifies the outcome, and repeats. Unknown tools and arguments are rejected; invalid responses retry once before failing safely.
- **Real Browser Automation** (`BrowserSession` + `BrowserWorker`): Controls a persistent visible Chromium window (`data/browser-profile/`) with accessibility-based snapshots (`snapshot_id` + element `ref`), stale snapshot rejection, navigation restricted to `http`/`https`, tabs, scroll, form fill, click, select, screenshots, and text extraction.
- **YouTube Playback & Controls** (`MediaWorker`): Navigates to YouTube search results, opens a matching video, verifies `<video>` element playback state, and supports `play`, `pause`, `resume`, `mute`, `unmute`, and `fullscreen`.
- **GitHub & Confirmed PR Workflow** (`GitHubOperations` + `BrowserWorker`): Opens repositories, commit history, and files in the browser. Preparing a PR inspects local git status/branch/commits; pushing and creating a PR require explicit user confirmation and block duplicates.
- **Safe File Operations & Verification** (`FileWorker` + `ObservationEngine`): Supports `read`, `list`, `search`, `write`, `append`, `edit`, `move`, `rename`, `copy`, and `delete` strictly inside resolved `allowed_roots`. Uses atomic writes with `fsync` + read-back verification and gates overwrites and deletions behind confirmation.
- **Multi-Source Local Research** (`ResearchWorker`): Queries a local SearXNG instance, fetches up to `max_sources` pages (with Playwright JS fallback), skips failing sources, summarizes with the local LLM, cites URLs, and saves reports via `FileWorker`.
- **Safe Windows System Control** (`SystemWorker`): Discovers apps from Windows Start Menu shortcuts and PATH executables, matches fuzzily without `shell=True`, rejects shell metacharacters, verifies launched processes, indexes filenames in SQLite, and prompts instead of opening an arbitrary match when multiple files or apps match.
- **Continuous Voice Control** (`WakeListener` + `SpeechListener` + `WhisperSTT` + `VoiceWorker`): Loads openWakeWord ONNX models locally from `models/openwakeword/`, listens with VAD during active tasks and TTS playback with echo suppression, routes `stop`, `pause`, `resume`, status questions, confirmations, and live goal corrections via per-task `CancelToken`s.
- **Local Semantic Memory** (`MemoryLayer`): Single SQLite database (`logs/jarvis_memory.db`) with `sqlite-vec` vector search using local `nomic-embed-text` embeddings, plus persistence for tasks, task actions, preferences, document chunks, and the filename index.
- **On-Demand Vision & Resource Guards** (`VisionWorker` + `diagnostics.py`): Loads `moondream` only on visual requests, refuses to load when available RAM is below 1.5 GB, unloads immediately (`keep_alive=0`), limits concurrent LLM generations to 1, and redacts sensitive fields from `logs/diagnostics.jsonl`.
- **Ultron Orb UI**: Next.js / React / Three.js orb interface connected over WebSocket (`ws://localhost:8765`).

## Target Hardware & Memory Budget

Designed for Windows with **16 GB DDR5 RAM**, Intel Core i5 (13th gen), and integrated Intel Iris Xe graphics (shared system memory):

| Component | Approximate RAM |
| --- | --- |
| Windows & background apps | 4–5 GB |
| Local LLM (`llama3.2:latest`, 3B, 4-bit) | 2.5–4 GB |
| Speech recognition (`faster-whisper` `base`, int8 CPU) | 0.5–1.5 GB |
| Embeddings (`nomic-embed-text`) | 0.3–0.8 GB |
| Controlled Chromium | 1–2.5 GB |
| Jarvis backend, UI & SQLite indexes | 1–2 GB |

## Project Layout

```text
config/jarvis.yaml                  # Central runtime configuration
models/openwakeword/                # Local wake-word ONNX models
run_jarvis.py                       # Main launcher (startup check + Ultron UI + backend)
start_jarvis.py                     # Headless backend launcher
requirements.txt                    # Pinned local Python dependencies
src/jarvis2/
  config.py                         # YAML config loader & path resolution
  core/
    agent_loop.py                   # Observe -> validated tool -> execute -> verify loop
    cancel_token.py                 # Per-task & legacy cancellation tokens
    command_router.py               # Live command classification & TTS echo filter
    diagnostics.py                  # Redacted JSONL logging & memory checks
    engine.py                       # JarvisEngine orchestrator
    event_bus.py                    # Priority async event bus
    interrupt_controller.py         # Stop / pause / resume / confirm / correction handling
    observation_engine.py           # Filesystem & worker outcome verification
    startup_check.py                # Local dependency & model checker
    state_machine.py                # Interaction state machine
  cognition/
    commander.py                    # Speech/command routing to AgentLoop
    tool_schemas.py                 # Strict Pydantic tool schemas (extra="forbid")
    reasoning_queue.py              # Serialized FIFO reasoning queue
    evaluator.py, self_model.py
  memory/memory_layer.py            # SQLite + sqlite-vec memory & task/file indexes
  perception/
    wake_listener.py                # Local openWakeWord listener
    speech_listener.py              # Continuous VAD listener with echo suppression
    whisper_stt.py                  # Local faster-whisper STT
    system_watcher.py               # CPU/RAM/battery monitoring
  services/llm_service.py           # Local Ollama chat, tool calling, streaming & embed
  ui/ui_adapter.py                  # WebSocket bridge for Ultron UI
  workers/
    browser_session.py              # Persistent Playwright Chromium session manager
    browser_worker.py               # Browser & GitHub tool execution
    github_ops.py                   # Local git & gh CLI PR workflow with confirmation
    file_worker.py                  # Sandboxed atomic file operations
    media_worker.py                 # YouTube playback & state verification
    research_worker.py              # Local SearXNG multi-source researcher
    system_worker.py                # Safe Windows app launcher & indexed file finder
    vision_worker.py                # On-demand moondream with RAM guard & unload
    voice_worker.py                 # Local Piper TTS + offline Windows Speech fallback
    chat_worker.py                  # Conversation mode worker
tests/test_jarvis_upgrade.py        # Automated unit & local-server integration tests
ultron/ultron-by-sagar-builds/      # Next.js + Three.js Ultron orb UI
```

## Setup

### 1. Python dependencies & browser binary

Requires Python 3.10+ on Windows:

```powershell
pip install -r requirements.txt
python -m playwright install chromium
```

### 2. Local Ollama models

Ensure [Ollama](https://ollama.com/) is running at `http://127.0.0.1:11434`, then pull:

```powershell
ollama pull llama3.2:latest
ollama pull nomic-embed-text
ollama pull moondream   # Optional: on-demand vision
```

### 3. Local voice models & optional tools

- **Wake word**: Already included under `models/openwakeword/` (`hey_jarvis_v0.1.onnx`, `melspectrogram.onnx`, `embedding_model.onnx`).
- **Speech-to-text**: Downloads/loads `faster-whisper` `base` (place locally under `models/whisper/` for fully offline startup).
- **Piper TTS (optional)**: Download a local voice (e.g. `en_US-lessac-medium.onnx` + `.json`) to `models/piper/en_US-lessac-medium.onnx`. Without it, `VoiceWorker` falls back offline to Windows `System.Speech`.
- **Local SearXNG (optional, for research)**: Run a local SearXNG instance at `http://127.0.0.1:8080`.
- **GitHub CLI (optional, for PR creation)**: Install and authenticate `gh` locally.

## Configuration

Edit [config/jarvis.yaml](config/jarvis.yaml) to customize:

- `llm`: Ollama host, model (`llama3.2:latest`), context window (`4096`), `keep_alive` (`10m`), temperature (`0.1`)
- `speech`: STT model, Piper voice path, continuous listening during tasks/TTS, 60s safety cap
- `browser`: Playwright engine, persistent profile dir (`data/browser-profile`), `headless`, timeouts, snapshot element cap
- `files`: Allowed root directories and default output directory (`~/Downloads/Jarvis 2.0`)
- `research`: Local SearXNG URL and `max_sources`
- `memory`: SQLite path (`logs/jarvis_memory.db`), `vector_search`, `embedding_model`
- `agent`: `max_steps_per_task`, transient retry cap, repeat-failure guard, and `confirm_actions`

## Running

With Ultron UI (requires Node.js dependencies installed in `ultron/ultron-by-sagar-builds`):

```powershell
python run_jarvis.py
```

Headless backend only:

```powershell
python start_jarvis.py
```

## Testing

Run the automated suite (uses temporary directories and a local HTTP server — no public websites required):

```powershell
python -m pytest tests/test_jarvis_upgrade.py -v
```

Covers:
1. File path traversal rejection and resolved allowed-root sandboxing.
2. Verified atomic writes, reads, edits, moves, renames, copies, deletes, and intentionally empty files.
3. Unconfirmed overwrite and delete protection.
4. Invalid tool-call rejection, retry-once behavior, latency logging, and removal of the 20s delay.
5. Real Playwright Chromium snapshot, click, fill, and hidden-element filtering.
6. Stale `snapshot_id` rejection.
7. Live cancellation stopping a multi-step task.
8. Pause and resume preserving task state.
9. Live goal corrections updating subsequent actions.
10. Multi-source local SearXNG research skipping failed sources and citing URLs.
11. Ambiguous file matches not auto-opening and shell-metacharacter rejection.
12. Semantic memory retrieval (`sqlite-vec`) and task/pattern persistence across restart.
13. Confirmation gating for PR creation and secret redaction in diagnostics.

## Safety & Out of Scope

- No hosted LLMs, paid search APIs, or cloud STT/TTS dependencies.
- Destructive and external actions (`file_overwrite`, `file_delete`, `file_move_overwrite`, `git_push`, `pull_request_create`, `form_submission_with_external_effect`) require explicit confirmation; silence is never treated as approval.
- Never attempts to bypass logins, CAPTCHAs, or access controls. Sign in manually inside the persistent Chromium profile when needed.
- Does not auto-merge pull requests or store passwords/tokens/cookies in logs, prompts, or memory.
