# Model Benchmark & Selection Notes

Verified primary defaults in `config/jarvis.yaml` follow Revision 3 of the plan:

| Role | Primary Profile | Fallback Profile | Installed Locally Right Now |
| --- | --- | --- | --- |
| Executor | `qwen3.5:4b` (8K ctx, `think: false`) | `qwen3:4b-instruct` | `llama3.2:latest` (runtime auto-fallback) |
| Normal Chat | `qwen3.5:4b` (8K ctx, `think: false`) | `qwen3:4b-instruct` | `llama3.2:latest` |
| Deep Chat | `qwen3.5:9b` (12K ctx, `think: true`) | `qwen3:8b` | `llama3.2:latest` |
| Planner | `qwen3.5:9b` (12K ctx, `think: true`) | `qwen3:8b` | `llama3.2:latest` |
| Verifier | `qwen3.5:9b` (12K ctx, `think: false`) | `qwen3:8b` | `llama3.2:latest` |
| Vision | `qwen3.5:4b` | `moondream` | `moondream:latest` |
| Embeddings | `nomic-embed-text` | — | `nomic-embed-text:latest` |

## Pending Live Benchmark

Pull the Qwen3.5 / Qwen3 models when ready to run comparative benchmarks on 16 GB RAM:

```powershell
. .\scripts\ollama_env.ps1
ollama pull qwen3.5:4b
ollama pull qwen3.5:9b
ollama pull qwen3:4b-instruct
ollama pull qwen3:8b
```

Verify runtime memory with `ollama ps` and measure prefill/decode tok/s with `ollama run <model> --verbose`.
