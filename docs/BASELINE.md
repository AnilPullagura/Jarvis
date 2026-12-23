# Baseline Report (Phase 0.1)

Recorded at commit `53bd24e` before executing the Resilient Autonomous Agent plan.

## Environment

- **OS:** Windows (target: 16 GB RAM, Intel Core i5 13th gen, Intel Iris Xe)
- **Python:** 3.11.9
- **Free disk (C:):** ~717 GB (668 GiB)
- **Installed packages count:** 196 (`pip freeze`)

## Local Ollama Models (`ollama list`)

| Model | Size | Modified |
| --- | --- | --- |
| `nomic-embed-text:latest` | 274 MB | 24 hours ago |
| `moondream:latest` | 1.7 GB | 9 months ago |
| `llama3.2:latest` | 2.0 GB | 9 months ago |

> Note: `qwen3.5:4b`, `qwen3.5:9b`, `qwen3:4b-instruct`, and `qwen3:8b` are not pulled yet in this environment. The runtime supports configured profiles plus automatic fallback to whichever local models are available.

## Media Binaries

- `ffmpeg` on PATH: **not found**
- `ffprobe` on PATH: **not found**
- Playwright bundled binary present: `%LOCALAPPDATA%\ms-playwright\ffmpeg-1013\ffmpeg-win64.exe` (3.99 MB) — note: `ffprobe` is not bundled, so install full `ffmpeg` on PATH for screen capture + QA.

## Baseline Test Results

Command: `python -m pytest tests/test_jarvis_upgrade.py -q`

- **Result:** `11 passed in 7.41s`
- **Failures:** None in `tests/test_jarvis_upgrade.py`.
- **Legacy tests (`tests/jarvis2/test_batch*.py`, `test_final.py`, `test_real_world.py`, `test_system_e2e.py`, `test_torture.py`):** Script-style manual tests from earlier builds; quarantined under `tests/_legacy/` where they depend on legacy modules (`planner`, `task_queue`, `graph_engine`, `llm_mock`, `mock_worker`).
