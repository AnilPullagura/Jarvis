# Jarvis 2.0 Local Model Benchmark (`docs/MODEL_BENCH.md`)

Measured on **Windows 10 (build 26300), 15.73 GB RAM, Intel Core (12 phys / 16 log cores), 100% CPU**, **Ollama `0.40.26`**, `num_ctx=8192`, `think=false`, `keep_alive=-1`, using the 30-case human-like text-command suite ([`scripts/benchmark_models.py`](../scripts/benchmark_models.py)).

Raw evidence:
- CSV: [`docs/evidence/2026-12-29/benchmark.csv`](evidence/2026-12-29/benchmark.csv) (90 rows = 30 cases × 3 models)
- Summary: [`docs/evidence/2026-12-29/benchmark_summary.md`](evidence/2026-12-29/benchmark_summary.md)
- Raw prompts & replies: [`docs/evidence/2026-12-29/benchmark_raw/`](evidence/2026-12-29/benchmark_raw/)

## Results (2026-12-29, Ollama `0.40.26`, 5.5–6.6 GB RAM available)

| model | n_cases | json_valid | step_success | p50/p95 prompt_tok | p50/p95 ttft_ms | prefill_tps (p50) | decode_tps (p50) | p50/p95 total_ms | errors |
| --- | ---: | ---: | ---: | --- | --- | ---: | ---: | --- | ---: |
| `qwen3.5:4b` | 30 | 30/30 (100%) | 23/30 (77%) | 1013.0/1086.0 | 16628.5/18754.8 | 76.3 | 11.5 | 16715.5/18849.3 | 0 |
| `qwen3:4b-instruct` | 30 | 30/30 (100%) | 22/30 (73%) | 889.0/953.0 | 6329.7/15851.5 | 333.4 | 11.0 | 6330.0/15851.9 | 0 |
| `llama3.2:latest` | 30 | 27/30 (90%) | 19/30 (63%) | 717.0/783.0 | 3828.0/8847.5 | 405.3 | 15.5 | 3894.4/8917.2 | 3 |

## Before vs after upgrading Ollama (`0.20.3` → `0.40.26`) & freeing RAM

- **Before (`0.20.3`, 1.85 GB free RAM, single cold/live tool call):** `qwen3:4b-instruct` ran at **12.6 tok/s prefill / 9.3 tok/s decode**, **81.3 s** total (`873` tokens).
- **After (`0.40.26`, 6.42 GB free RAM, `keep_alive: -1`):** `qwen3:4b-instruct` reached **333.4 tok/s p50 effective prefill** (spiking up to `2,518` tok/s on repeated prefix!), **6.3 s p50 / 15.9 s p95** total — a **~12.8× p50 speedup**!

## Key takeaways

1. **Keep `qwen3:4b-instruct` for fast CPU interactive loops**, or use `qwen3.5:4b` when accuracy matters more than speed:
   - `qwen3:4b-instruct` is **2.6× faster at p50** (`6.3 s` vs `16.7 s`) with 100% valid JSON.
   - **6 of 7** `qwen3:4b-instruct` browser misses (`01, 02, 03, 06, 10, 12` + `23`) were caused by over-calling `browser_snapshot` when elements were already present in `OBSERVATION`; prompt rule updated in `TaskEngine` to say `"only call browser_snapshot if OBSERVATION has no element refs yet"`.
2. **`qwen3.5:4b`** achieved the highest raw accuracy (**23/30, 77%**) and **30/30 valid JSON**, rarely over-snapshotted, but missed `youtube_control` (`21–23`, calling `youtube_play` instead) and showed **no prefix-cache speedup** (~76 tok/s flat prefill on CPU).
3. **`llama3.2:latest`** is fastest (`3.9 s` p50, `8.9 s` p95), but failed Pydantic tool validation on **3/30 cases** (`extra_forbidden`, `amount: 0 < 50`, `confirm_overwrite: null`) and scored **63%**.
4. **Part C threshold check:** `qwen3:4b-instruct` **p50 (`6.3 s`) is under 8 s**, while **p95 (`15.9 s`) is ~2× above 8 s**. Re-benchmarking after the prompt wording fix and tuning `OLLAMA_NUM_THREAD` to P-core count is recommended before paying for a remote GPU.
