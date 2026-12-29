# Timeouts Log (D10)

## Real Ollama prefill-abort timeouts (D5/D6 linked)
- Probe 1 (timeout=0.05s): call_id=`331d5a8fb6df4248b82df3dda0ac1084`, outcome=`LLM_SLOW`, timeout_phase=`first_token`, error=`Ollama chat failed (LLM_SLOW): Ollama timed out waiting for response headers after 0.1s.`
- Probe 2 (timeout=0.08s): call_id=`b8fa2f5e8f6a434f82b23679a09c4846`, outcome=`LLM_SLOW`, timeout_phase=`first_token`, error=`Ollama chat failed (LLM_SLOW): Ollama timed out waiting for response headers after 0.1s.`
- Probe 3 (timeout=0.12s): call_id=`615f016d9d9e418280837d04047b430d`, outcome=`LLM_SLOW`, timeout_phase=`first_token`, error=`Ollama chat failed (LLM_SLOW): Ollama timed out waiting for response headers after 0.1s.`

## Ladder behavior verification
- Profiles used during TaskEngine slow loop: `['executor', 'executor', 'executor']`
- `consecutive_invalid` incremented on timeout? **No** (verified in `traces.jsonl` rows with `tool="TIMEOUT_LADDER"`).
- Final task status: `paused`
- Final user-visible message: `The model is slow, still working on your task.`
