"""Deterministic CourseRunner skill: discovery, lesson loop, QA, resume, policy (Phase 4)."""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional
from urllib.parse import urlparse

from jarvis2.config import get_recording_root, load_config
from jarvis2.core.cancel_token import CancelToken, create_task_token
from jarvis2.core.power import KeepAwake
from jarvis2.skills.base import Skill, SkillEvent
from jarvis2.workers.recorder.naming import sanitize_slug


@dataclass
class CoursePolicy:
    confirm_mode: str = "every_n"  # each_lesson | every_n | until_end
    n: int = 3
    max_lessons_per_run: int = 50
    skip_quizzes: bool = True
    on_locked: str = "skip"  # skip | notify
    speed: float = 1.0
    max_hours: float = 12.0


@dataclass
class CourseLesson:
    id: str
    ordinal: int
    title: str
    url: str
    locked: bool = False
    is_quiz: bool = False
    status: str = "pending"  # pending|playing|recorded|verified|failed|skipped
    recording_path: Optional[str] = None
    qa: Optional[Dict[str, Any]] = None
    attempts: int = 0
    last_error: Optional[str] = None


class CourseRunner(Skill):
    """
    Deterministic course-watching and recording state machine.
    Per-lesson loop:
      open -> ready-check -> recorder_start -> play -> MONITOR (pure code) -> ended -> recorder_stop -> QA -> mark verified -> next
    """

    name = "course_runner"

    def __init__(
        self,
        *,
        browser_session,
        recorder,
        memory_layer=None,
        notify_service=None,
        config: Optional[Dict[str, Any]] = None,
        agent_handoff=None,
    ):
        self.session = browser_session
        self.recorder = recorder
        self.memory = memory_layer
        self.notify = notify_service
        self.agent_handoff = agent_handoff
        cfg = config if config is not None else load_config()
        c_cfg = cfg.get("course", {})
        self.stall_seconds = float(c_cfg.get("stall_seconds", 20.0))
        self.monitor_interval_s = float(c_cfg.get("monitor_interval_s", 2.0))
        self.recording_root = get_recording_root(cfg)

        self.policy = CoursePolicy(
            confirm_mode=str(c_cfg.get("default_confirm", "every_n")),
            n=int(c_cfg.get("every_n", 3)),
        )
        self.active_course_id: Optional[str] = None
        self.current_lesson_ordinal: int = 0
        self._skip_current = False
        self._restart_current = False
        self._stop_after_current = False
        self._paused = False
        self._cancel_token: CancelToken = create_task_token()
        self._confirm_event = asyncio.Event()
        self._confirm_choice = True

    def control(self, action: str) -> Dict[str, Any]:
        act = action.lower().strip()
        if act == "skip_lesson":
            self._skip_current = True
            return {"ok": True, "message": "Skipping current lesson."}
        if act == "restart_lesson":
            self._restart_current = True
            return {"ok": True, "message": "Restarting current lesson."}
        if act == "pause":
            self._paused = True
            return {"ok": True, "message": "Course runner paused."}
        if act == "resume":
            self._paused = False
            self._confirm_choice = True
            self._confirm_event.set()
            return {"ok": True, "message": "Course runner resumed."}
        if act == "stop_after_lesson":
            self._stop_after_current = True
            return {"ok": True, "message": "Will stop after the current lesson finishes."}
        if act == "until_end":
            self.policy.confirm_mode = "until_end"
            self._confirm_choice = True
            self._confirm_event.set()
            return {"ok": True, "message": "Continuing until the course ends."}
        if act == "status":
            return {
                "ok": True,
                "course_id": self.active_course_id,
                "current_lesson": self.current_lesson_ordinal,
                "paused": self._paused,
                "confirm_mode": self.policy.confirm_mode,
            }
        return {"ok": False, "error": f"Unknown course control action: {action}"}

    def cancel(self) -> None:
        self._cancel_token.cancel("Course cancelled by user.")
        self._confirm_choice = False
        self._confirm_event.set()

    async def discover_lessons(self, course_url: str) -> tuple[str, List[CourseLesson]]:
        """Discover course title & lesson links directly from DOM (0 LLM calls)."""
        snap = await self.session.navigate(course_url, cancel_token=self._cancel_token)
        title = snap.get("title") or "Untitled Course"
        base_host = urlparse(course_url).netloc

        raw_items = await self.session.evaluate(
            """() => {
              const out = [];
              const links = Array.from(document.querySelectorAll('a[href]'));
              for (const a of links) {
                const href = a.href || '';
                const text = (a.innerText || a.getAttribute('aria-label') || '').trim();
                const isLesson = a.dataset.lesson === 'true' || /lesson|lecture|video|module|chapter/i.test(href + ' ' + text);
                if (isLesson && href && text) {
                  out.push({
                    title: text.slice(0, 120),
                    url: href,
                    locked: a.dataset.locked === 'true' || /locked/i.test(text) || a.classList.contains('locked'),
                    is_quiz: /quiz/i.test(text)
                  });
                }
              }
              return out;
            }""",
            cancel_token=self._cancel_token,
        )
        seen = set()
        lessons: List[CourseLesson] = []
        for idx, item in enumerate(raw_items or [], start=1):
            u = str(item.get("url", ""))
            if not u or u in seen:
                continue
            if urlparse(u).netloc and base_host and urlparse(u).netloc != base_host:
                continue
            seen.add(u)
            lessons.append(
                CourseLesson(
                    id=f"l-{uuid.uuid4().hex[:8]}",
                    ordinal=len(lessons) + 1,
                    title=str(item.get("title", f"Lesson {idx}")),
                    url=u,
                    locked=bool(item.get("locked", False)),
                    is_quiz=bool(item.get("is_quiz", False)),
                )
            )
        return title, lessons

    def write_run_report(self, course_title: str, course_slug: str, lessons: List[CourseLesson], blockers: List[str]) -> Path:
        """Write Course/<slug>/REPORT.md summarizing run outcomes (Phase 7.3)."""
        report_dir = self.recording_root / course_slug
        report_dir.mkdir(parents=True, exist_ok=True)
        report_path = report_dir / "REPORT.md"
        lines = [
            f"# Course Run Report: {course_title}",
            "",
            f"Generated: {time.strftime('%Y-%m-%d %H:%M:%S')}",
            "",
            "| # | Lesson | Status | Recording | Notes |",
            "| --- | --- | --- | --- | --- |",
        ]
        for l in lessons:
            rec = Path(l.recording_path).name if l.recording_path else "-"
            note = l.last_error or ("QA pass" if l.qa and l.qa.get("passed") else "-")
            lines.append(f"| {l.ordinal} | {l.title} | {l.status} | {rec} | {note} |")
        if blockers:
            lines.extend(["", "## Blockers Encountered", ""])
            for b in blockers:
                lines.append(f"- {b}")
        report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return report_path

    async def _emit_notify(self, level: str, title: str, body: str, task_id: str = "") -> None:
        if self.notify is not None:
            await self.notify.notify(level, title, body, task_id=task_id)

    async def run(self, ctx: Dict[str, Any]) -> AsyncIterator[SkillEvent]:
        """Run or resume a course from ctx={'url': ..., 'policy': ..., 'task_id': ...}."""
        course_url = str(ctx["url"])
        task_id = str(ctx.get("task_id", uuid.uuid4().hex[:10]))
        if isinstance(ctx.get("policy"), CoursePolicy):
            self.policy = ctx["policy"]

        self._cancel_token = create_task_token()
        self._stop_after_current = False
        host = urlparse(course_url).netloc
        blockers_seen: List[str] = []

        # Rehydrate if previously run (Phase 4.5)
        existing = self.memory.get_course_by_url(course_url) if self.memory else None
        if existing:
            course_id = existing["id"]
            course_title = existing.get("title") or "Course"
            saved_lessons = self.memory.get_course_lessons(course_id)
            lessons = [
                CourseLesson(
                    id=r["id"],
                    ordinal=r["ordinal"],
                    title=r["title"] or f"Lesson {r['ordinal']}",
                    url=r["url"] or "",
                    status=r["status"],
                    recording_path=r.get("recording_path"),
                    qa=r.get("qa"),
                    attempts=r.get("attempts", 0),
                    last_error=r.get("last_error"),
                )
                for r in saved_lessons
            ]
        else:
            course_id = f"c-{uuid.uuid4().hex[:8]}"
            course_title, lessons = await self.discover_lessons(course_url)
            # D2: agent hand-off when deterministic discovery finds no lessons
            if not lessons and self.agent_handoff is not None:
                try:
                    await self.agent_handoff(f"Discover lesson links on {course_url}")
                    course_title, lessons = await self.discover_lessons(course_url)
                except Exception:
                    pass
            if self.memory:
                self.memory.save_course(
                    {"id": course_id, "root_task_id": task_id, "url": course_url, "title": course_title, "host": host, "policy": self.policy.__dict__, "status": "active"}
                )
                for l in lessons:
                    self.memory.save_lesson(
                        {"id": l.id, "course_id": course_id, "ordinal": l.ordinal, "title": l.title, "url": l.url, "status": l.status}
                    )

        self.active_course_id = course_id
        course_slug = sanitize_slug(course_title, fallback="course")
        verified_since_confirm = 0

        with KeepAwake(display=True):
            for lesson in lessons[: self.policy.max_lessons_per_run]:
                if self._cancel_token.is_cancelled():
                    yield SkillEvent("failed", "Course run cancelled.")
                    break
                if lesson.status == "verified":
                    continue

                self.current_lesson_ordinal = lesson.ordinal
                self._skip_current = False
                self._restart_current = False

                if lesson.locked:
                    lesson.status = "skipped"
                    lesson.last_error = "locked"
                    blockers_seen.append(f"Lesson {lesson.ordinal} locked -> skipped")
                    if self.memory:
                        self.memory.save_lesson({"id": lesson.id, "course_id": course_id, "ordinal": lesson.ordinal, "title": lesson.title, "url": lesson.url, "status": "skipped", "last_error": "locked"})
                    yield SkillEvent("progress", f"Skipped locked lesson {lesson.ordinal}: {lesson.title}")
                    continue

                if lesson.is_quiz and self.policy.skip_quizzes:
                    lesson.status = "skipped"
                    lesson.last_error = "quiz"
                    if self.memory:
                        self.memory.save_lesson({"id": lesson.id, "course_id": course_id, "ordinal": lesson.ordinal, "title": lesson.title, "url": lesson.url, "status": "skipped", "last_error": "quiz"})
                    yield SkillEvent("progress", f"Skipped quiz {lesson.ordinal}: {lesson.title}")
                    continue

                # Open lesson & check login/captcha
                snap = await self.session.navigate(lesson.url, cancel_token=self._cancel_token)
                body_lower = (await self.session.read_text(cancel_token=self._cancel_token)).get("content", "").lower()
                if "captcha" in body_lower or "verify you are human" in body_lower:
                    blockers_seen.append(f"Lesson {lesson.ordinal}: captcha")
                    await self._emit_notify("action_needed", "CAPTCHA detected", f"Solve CAPTCHA on lesson {lesson.ordinal} and say continue.", task_id)
                    yield SkillEvent("escalation", f"CAPTCHA detected on lesson {lesson.ordinal}.", {"blocker": "captcha_or_2fa"})
                    break
                if "/login" in snap.get("url", "").lower() or ("sign in" in body_lower and "password" in body_lower):
                    blockers_seen.append(f"Lesson {lesson.ordinal}: login_required")
                    await self._emit_notify("action_needed", "Sign-in required", f"Log in manually for lesson {lesson.ordinal} and say continue.", task_id)
                    yield SkillEvent("escalation", f"Login required on lesson {lesson.ordinal}.", {"blocker": "login_required"})
                    break

                # Sweep popups deterministically (0 LLM calls)
                popups = await self.session.sweep_popups()
                if popups:
                    blockers_seen.append(f"Lesson {lesson.ordinal}: dismissed popups {popups}")

                # Start recording
                rec_info = None
                try:
                    rec_info = await self.recorder.start(
                        course_slug=course_slug,
                        lesson_ordinal=lesson.ordinal,
                        lesson_title=lesson.title,
                    )
                    lesson.recording_path = rec_info.get("path")
                except Exception as e:
                    lesson.last_error = f"recorder_start failed: {e}"
                    yield SkillEvent("blocker", lesson.last_error, {"lesson": lesson.ordinal})

                # Play video
                await self.session.evaluate(
                    "() => { const v = document.querySelector('video'); if (v && v.paused) { v.play().catch(()=>{}); } }",
                    cancel_token=self._cancel_token,
                )

                # MONITOR loop (pure deterministic code, 0 LLM calls)
                last_media_time = -1.0
                stall_since: Optional[float] = None
                lesson_done = False

                while not self._cancel_token.is_cancelled():
                    while self._paused and not self._cancel_token.is_cancelled():
                        await asyncio.sleep(0.3)
                    if self._skip_current:
                        lesson.status = "skipped"
                        lesson.last_error = "skipped by user"
                        break
                    if self._restart_current:
                        self._restart_current = False
                        await self.session.evaluate("() => { const v = document.querySelector('video'); if (v) { v.currentTime = 0; v.play().catch(()=>{}); } }")
                        last_media_time = -1.0
                        stall_since = None

                    # Popup watcher sweep (0 LLM calls)
                    await self.session.sweep_popups()

                    ms = await self.session.read_media_state(cancel_token=self._cancel_token)
                    if not ms.get("has_video"):
                        await asyncio.sleep(self.monitor_interval_s)
                        continue

                    curr_t = float(ms.get("current_time", 0.0))
                    if ms.get("ended"):
                        lesson_done = True
                        break

                    if not ms.get("paused"):
                        if curr_t > last_media_time + 0.05:
                            last_media_time = curr_t
                            stall_since = None
                        else:
                            if stall_since is None:
                                stall_since = time.time()
                            elif (time.time() - stall_since) >= self.stall_seconds:
                                blockers_seen.append(f"Lesson {lesson.ordinal}: video_stalled at {curr_t:.1f}s")
                                # Deterministic stall recovery: nudge + play
                                await self.session.evaluate(
                                    "() => { const v = document.querySelector('video'); if (v) { v.currentTime = v.currentTime + 0.1; v.play().catch(()=>{}); } }"
                                )
                                stall_since = time.time()
                    await asyncio.sleep(self.monitor_interval_s)

                # Stop recorder + QA
                if rec_info is not None:
                    res = await self.recorder.stop(rec_info.get("recording_id"))
                    lesson.recording_path = str(res.path)
                    lesson.qa = res.qa

                if lesson.status != "skipped":
                    if lesson_done:
                        qa_ok = True if not lesson.qa else bool(lesson.qa.get("passed", True))
                        lesson.status = "verified" if qa_ok else "recorded"
                        verified_since_confirm += 1
                        yield SkillEvent("lesson_verified", f"Lesson {lesson.ordinal} verified: {lesson.title}", {"lesson": lesson.ordinal, "path": lesson.recording_path})
                    else:
                        lesson.status = "failed"
                        lesson.last_error = "interrupted before completion"

                if self.memory:
                    self.memory.save_lesson(
                        {
                            "id": lesson.id,
                            "course_id": course_id,
                            "ordinal": lesson.ordinal,
                            "title": lesson.title,
                            "url": lesson.url,
                            "status": lesson.status,
                            "recording_path": lesson.recording_path,
                            "qa": lesson.qa,
                            "last_error": lesson.last_error,
                        }
                    )

                if self._stop_after_current:
                    yield SkillEvent("completed", f"Stopped after lesson {lesson.ordinal} as requested.")
                    break

                # Confirmation policy check (every_n / each_lesson / until_end)
                need_confirm = (
                    (self.policy.confirm_mode == "each_lesson")
                    or (self.policy.confirm_mode == "every_n" and verified_since_confirm >= self.policy.n)
                )
                if need_confirm and lesson.ordinal < len(lessons):
                    verified_since_confirm = 0
                    self._confirm_event.clear()
                    msg = f"Verified up to lesson {lesson.ordinal}. Continue to next lesson?"
                    await self._emit_notify("action_needed", "Course checkpoint", msg, task_id)
                    yield SkillEvent("escalation", msg, {"lesson": lesson.ordinal})
                    # Wait briefly/until resume/continue or cancel
                    while not self._confirm_event.is_set() and not self._cancel_token.is_cancelled():
                        await asyncio.sleep(0.25)
                    if not self._confirm_choice or self._cancel_token.is_cancelled():
                        break

        report_path = self.write_run_report(course_title, course_slug, lessons, blockers_seen)
        yield SkillEvent("completed", f"Course run finished. Report: {report_path}", {"report_path": str(report_path)})
