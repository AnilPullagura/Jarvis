# Scenario 01: Open site -> follow-up on same tab

- Open utterance: `open http://127.0.0.1:59628/course`
- Follow-up utterance: `play the first video`
- Session active_browser after open: `{"alive": true, "url": "http://127.0.0.1:59628/course", "host": "127.0.0.1", "title": "Mock Python Course", "last_snapshot_summary": "[{\"ref\": \"e1\", \"frame_id\": \"f0\", \"role\": \"link\", \"name\": \"Lesson 1: Intro\", \"href\": \"/lesson/1\"}, {\"ref\": \"e2\", \"frame_id\": \"f0\", \"role\": \"link\", \"name\": \"Lesson 2: Popup Test\", \"href\": \"/lesson/2\"}, {\"ref\": \"e3\", \"frame_id\": \"f0\", \"role\": \"link\", \"name\": \"Lesson 3: Locked Pro Lesson\", \"href\": \"/lesson/3\"}, {\"ref\": \"e4\", \"frame_id\": \"f0\", \"role\": \"link\", \"name\": \"Lesson 4: Quiz\", \"href\": \"/lesson/4\"}]", "last_state_hash": "76faa9b2bc9e7f03", "updated_at": 1798555029.0801532}`
- FollowUpResolver decision: `FollowUpDecision(kind='FOLLOWUP', rule='fresh_browser_page_verb', ack='On 127.0.0.1, play the first video.', needs_resnapshot=False)`
- Tool subset sent (browser_alive=True): `['browser_snapshot', 'browser_click', 'browser_fill', 'browser_press', 'browser_scroll', 'browser_wait_for', 'youtube_play', 'youtube_control', 'task_complete', 'ask_user']`
- Real Ollama `select_tool_with_outcome`: outcome=`ok`, call_id=`3447949422644ee3a4ff98b99eabb873`, validated=`tool='browser_click' arguments={'ref': 'e1', 'snapshot_id': 'snap-2'}`, error=`None`
- Raw reply: `{"role": "assistant", "content": "", "tool_calls": [{"id": "call_561ztwgj", "function": {"index": 0, "name": "browser_click", "arguments": {"ref": "e1", "snapshot_id": "snap-2"}}}]}`

## EventBus Log
```jsonl
{"ts": 1798555027.009, "type": "ROUTER_DECISION", "source": "commander", "payload": {"utterance": "open http://127.0.0.1:59628/course", "kind": "NEW", "rule": "explicit_new_url", "ack": "", "needs_resnapshot": false, "task_status": null, "browser_alive": false}}
{"ts": 1798555027.009, "type": "GOAL_READY", "source": "commander", "payload": {"goal": "open http://127.0.0.1:59628/course"}}
{"ts": 1798555028.856, "type": "PROGRESS", "source": "fast_lane", "payload": {"step": 1, "tool": "browser_navigate", "outcome": "ok", "fast_lane": true, "duration_ms": 0}}
{"ts": 1798555028.856, "type": "TASK_COMPLETED", "source": "fast_lane", "payload": {"goal": "open http://127.0.0.1:59628/course", "message": "Opening http://127.0.0.1:59628/course", "fast_lane": true}}
{"ts": 1798555039.888, "type": "PROGRESS", "source": "llm_service", "payload": {"kind": "llm_heartbeat", "profile": "executor", "model": "qwen3:4b-instruct", "elapsed_s": 10.8, "message": "Model is slow, still working (10s elapsed)..."}}
{"ts": 1798555049.893, "type": "PROGRESS", "source": "llm_service", "payload": {"kind": "llm_heartbeat", "profile": "executor", "model": "qwen3:4b-instruct", "elapsed_s": 20.8, "message": "Model is slow, still working (20s elapsed)..."}}
{"ts": 1798555059.897, "type": "PROGRESS", "source": "llm_service", "payload": {"kind": "llm_heartbeat", "profile": "executor", "model": "qwen3:4b-instruct", "elapsed_s": 30.8, "message": "Model is slow, still working (30s elapsed)..."}}
{"ts": 1798555069.897, "type": "PROGRESS", "source": "llm_service", "payload": {"kind": "llm_heartbeat", "profile": "executor", "model": "qwen3:4b-instruct", "elapsed_s": 40.8, "message": "Model is slow, still working (40s elapsed)..."}}
{"ts": 1798555079.904, "type": "PROGRESS", "source": "llm_service", "payload": {"kind": "llm_heartbeat", "profile": "executor", "model": "qwen3:4b-instruct", "elapsed_s": 50.8, "message": "Model is slow, still working (50s elapsed)..."}}
{"ts": 1798555089.908, "type": "PROGRESS", "source": "llm_service", "payload": {"kind": "llm_heartbeat", "profile": "executor", "model": "qwen3:4b-instruct", "elapsed_s": 60.8, "message": "Model is slow, still working (60s elapsed)..."}}
{"ts": 1798555099.911, "type": "PROGRESS", "source": "llm_service", "payload": {"kind": "llm_heartbeat", "profile": "executor", "model": "qwen3:4b-instruct", "elapsed_s": 70.8, "message": "Model is slow, still working (70s elapsed)..."}}
{"ts": 1798555109.923, "type": "PROGRESS", "source": "llm_service", "payload": {"kind": "llm_heartbeat", "profile": "executor", "model": "qwen3:4b-instruct", "elapsed_s": 80.8, "message": "Model is slow, still working (80s elapsed)..."}}
```
