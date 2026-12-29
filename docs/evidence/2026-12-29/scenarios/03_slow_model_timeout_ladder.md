# Scenario 03: Real prefill-abort timeout + TaskEngine slow ladder

## Real Ollama httpx prefill-abort probes
- Probe 1 (timeout=0.05s): call_id=`331d5a8fb6df4248b82df3dda0ac1084`, outcome=`LLM_SLOW`, timeout_phase=`first_token`, error=`Ollama chat failed (LLM_SLOW): Ollama timed out waiting for response headers after 0.1s.`
- Probe 2 (timeout=0.08s): call_id=`b8fa2f5e8f6a434f82b23679a09c4846`, outcome=`LLM_SLOW`, timeout_phase=`first_token`, error=`Ollama chat failed (LLM_SLOW): Ollama timed out waiting for response headers after 0.1s.`
- Probe 3 (timeout=0.12s): call_id=`615f016d9d9e418280837d04047b430d`, outcome=`LLM_SLOW`, timeout_phase=`first_token`, error=`Ollama chat failed (LLM_SLOW): Ollama timed out waiting for response headers after 0.1s.`

## TaskEngine slow ladder result
- Profiles invoked: `['executor', 'executor', 'executor']` (expected: only `executor`, never `planner`)
- Final task status: `paused` (expected: `paused`, never `failed`)
- Final observation: `Model is slow (LLM_SLOW, phase=first_token); task paused with context kept.`

## EventBus Log
```jsonl
{"ts": 1798555116.977, "type": "LLM_TIMEOUT", "source": "llm_service", "payload": {"error": "Ollama timed out waiting for response headers after 0.1s.", "profile": "executor", "outcome": "LLM_SLOW", "timeout_phase": "first_token"}}
{"ts": 1798555119.117, "type": "LLM_TIMEOUT", "source": "llm_service", "payload": {"error": "Ollama timed out waiting for response headers after 0.1s.", "profile": "executor", "outcome": "LLM_SLOW", "timeout_phase": "first_token"}}
{"ts": 1798555119.489, "type": "ESCALATION", "source": "task_engine", "payload": {"task_id": "02401407-4256-4195-969f-7fb17fd76609", "level": "info", "title": "Model is slow", "body": "The model is slow, still working on your task."}}
{"ts": 1798555119.489, "type": "SPEAK", "source": "task_engine", "payload": {"message": "The model is slow, still working on your task."}}
```
