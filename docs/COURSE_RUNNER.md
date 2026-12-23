# CourseRunner Guide

The `CourseRunner` skill (`src/jarvis2/skills/course_runner.py`) watches and records web courses deterministically without polling the LLM on every frame.

## Lesson Loop

`open` → `login/CAPTCHA check` → `popup sweep (0 LLM calls)` → `recorder_start` → `play` → `MONITOR (2s tick, pure code)` → `recorder_stop` → `QA` → `mark verified` → `checkpoint` → `next`.

## Configuration (`config/jarvis.yaml` & `config/course_policy.yaml`)

- `course.default_confirm`: `each_lesson`, `every_n` (default `3`), or `until_end`.
- `course.stall_seconds`: seconds without `currentTime` progress before deterministic seek-nudge recovery.
- `recording.root`: output root (must stay inside `files.allowed_roots`).
- `recording.min_free_gb`: pauses and notifies if free disk drops below threshold.

## Voice / Force Text Commands

- `skip this lesson`
- `restart this lesson`
- `which lesson are you on`
- `continue until done`
- `pause the course` / `resume`
- `stop after this lesson`

Or via force CLI:

```powershell
python scripts/force_command.py --tool course_start '{"url":"http://127.0.0.1:PORT/course"}'
python scripts/force_command.py --tool course_status '{}'
python scripts/force_command.py --tool course_control '{"action":"skip_lesson"}'
```

## Run Reports & Resume

Every run writes `Course/<slug>/REPORT.md` summarizing lesson statuses, recordings, QA results, and blockers. Re-running the same course URL resumes from the first lesson not marked `verified`.
