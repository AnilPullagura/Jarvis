"""Tool-calling observe->act->verify AgentLoop with pause, resume, correction, and confirmations."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set

from jarvis2.config import get_confirm_actions, load_config
from jarvis2.core.cancel_token import CancelToken, create_task_token
from jarvis2.core.diagnostics import log_diagnostic

ToolExecutorFn = Callable[[str, Dict[str, Any], CancelToken], Awaitable[Dict[str, Any]]]


@dataclass
class AgentTaskState:
    task_id: str
    goal: str
    status: str = "queued"  # queued, running, paused, waiting_confirmation, completed, failed, cancelled
    completed_actions: List[Dict[str, Any]] = field(default_factory=list)
    last_observation: str = ""
    failure_reason: Optional[str] = None
    pending_confirmation: Optional[Dict[str, Any]] = None
    cancel_token: CancelToken = field(default_factory=create_task_token)
    pause_event: asyncio.Event = field(default_factory=asyncio.Event)
    confirm_event: asyncio.Event = field(default_factory=asyncio.Event)
    confirm_decision: Optional[bool] = None

    def __post_init__(self):
        # pause_event is SET when running (not paused)
        self.pause_event.set()


class AgentLoop:
    """
    Runs one task at a time using local tool calling:
    observe -> select ONE validated tool -> execute -> verify/observe -> repeat.
    Supports live stop, pause, resume, correction, status answers, and confirmation gates.
    """

    def __init__(
        self,
        event_bus,
        llm_service,
        memory_layer,
        tool_executor: ToolExecutorFn,
        config: Optional[Dict[str, Any]] = None,
    ):
        self.bus = event_bus
        self.llm = llm_service
        self.memory = memory_layer
        self.tool_executor = tool_executor
        self.config = config if config is not None else load_config()

        agent_cfg = self.config.get("agent", {})
        self.max_steps = int(agent_cfg.get("max_steps_per_task", 25))
        self.max_transient_retries = int(agent_cfg.get("max_transient_retries", 2))
        self.max_repeat_failures = int(agent_cfg.get("max_repeat_failures", 3))
        self.confirm_actions: Set[str] = get_confirm_actions(self.config)

        self.active_task: Optional[AgentTaskState] = None
        self._executed_confirmed_keys: Set[str] = set()
        self._task_lock = asyncio.Lock()

    def is_busy(self) -> bool:
        return self.active_task is not None and self.active_task.status in (
            "queued",
            "running",
            "paused",
            "waiting_confirmation",
        )

    def get_status_summary(self) -> str:
        t = self.active_task
        if t is None:
            return "No active task is running right now."
        steps = len(t.completed_actions)
        return f"Task '{t.goal}' is currently {t.status} after {steps} action(s)."

    def cancel_active(self, reason: str = "Cancelled by user.") -> bool:
        t = self.active_task
        if not t:
            return False
        t.cancel_token.cancel(reason)
        t.pause_event.set()
        t.confirm_decision = False
        t.confirm_event.set()
        t.status = "cancelled"
        t.failure_reason = reason
        self._persist(t)
        return True

    def pause_active(self) -> bool:
        t = self.active_task
        if not t or t.status != "running":
            return False
        t.pause_event.clear()
        t.status = "paused"
        self._persist(t)
        return True

    def resume_active(self) -> bool:
        t = self.active_task
        if not t or t.status != "paused":
            return False
        t.status = "running"
        t.pause_event.set()
        self._persist(t)
        return True

    def apply_correction(self, new_goal: str) -> bool:
        t = self.active_task
        if not t or not self.is_busy():
            return False
        t.goal = new_goal.strip()
        t.last_observation = f"User corrected goal to: {t.goal}"
        if t.status == "paused":
            t.status = "running"
            t.pause_event.set()
        self._persist(t)
        return True

    def resolve_confirmation(self, approved: bool) -> bool:
        t = self.active_task
        if not t or t.status != "waiting_confirmation":
            return False
        t.confirm_decision = bool(approved)
        t.confirm_event.set()
        return True

    def _persist(self, task: AgentTaskState) -> None:
        if self.memory is not None:
            self.memory.save_task(
                task_id=task.task_id,
                goal=task.goal,
                status=task.status,
                completed_actions=task.completed_actions,
                last_observation=task.last_observation,
                failure_reason=task.failure_reason,
            )

    def _confirmation_key(self, tool_name: str, args: Dict[str, Any]) -> str:
        safe_args = {k: v for k, v in args.items() if k not in ("confirmed", "confirm_overwrite", "confirm_delete")}
        return f"{tool_name}:{json.dumps(safe_args, sort_keys=True)}"

    def _requires_confirmation(self, tool_name: str, args: Dict[str, Any]) -> Optional[str]:
        if tool_name == "file_delete" and "file_delete" in self.confirm_actions:
            if not args.get("confirm_delete"):
                return "file_delete"
        if tool_name == "github_create_pr" and "pull_request_create" in self.confirm_actions:
            if not args.get("confirmed"):
                return "pull_request_create"
        if tool_name == "file_write" and args.get("confirm_overwrite") is False:
            # FileWorker itself detects existing file and returns requires_confirmation
            return None
        return None

    async def _wait_if_paused(self, task: AgentTaskState) -> None:
        while not task.pause_event.is_set():
            if task.cancel_token.is_cancelled():
                return
            try:
                await asyncio.wait_for(task.pause_event.wait(), timeout=0.2)
            except asyncio.TimeoutError:
                continue

    async def _request_confirmation(
        self,
        task: AgentTaskState,
        confirm_action: str,
        tool_name: str,
        args: Dict[str, Any],
    ) -> bool:
        task.status = "waiting_confirmation"
        task.pending_confirmation = {
            "confirm_action": confirm_action,
            "tool": tool_name,
            "arguments": args,
        }
        task.confirm_event.clear()
        task.confirm_decision = None
        self._persist(task)

        if self.bus is not None:
            from jarvis2.core.event_bus import Event
            desc = f"Confirm {confirm_action}: {tool_name} {json.dumps(args)}"
            await self.bus.emit(
                Event(
                    type="CONFIRMATION_REQUIRED",
                    source="agent_loop",
                    priority=100,
                    payload={"task_id": task.task_id, "confirm_action": confirm_action, "description": desc},
                )
            )
            await self.bus.emit(
                Event(
                    type="SPEAK",
                    source="agent_loop",
                    priority=100,
                    payload={"message": f"Confirmation required for {confirm_action}. Say yes to proceed or no to cancel."},
                )
            )

        # Wait strictly for explicit yes/no (or cancellation). Never treat silence as approval.
        while not task.confirm_event.is_set():
            if task.cancel_token.is_cancelled():
                task.pending_confirmation = None
                return False
            try:
                await asyncio.wait_for(task.confirm_event.wait(), timeout=0.25)
            except asyncio.TimeoutError:
                continue

        approved = bool(task.confirm_decision)
        task.pending_confirmation = None
        task.status = "running" if approved else "running"
        self._persist(task)
        return approved

    async def run_task(
        self,
        goal: str,
        *,
        task_id: Optional[str] = None,
        allowed_tools: Optional[List[str]] = None,
        initial_observation: str = "",
        max_steps: Optional[int] = None,
    ) -> AgentTaskState:
        async with self._task_lock:
            task = AgentTaskState(
                task_id=task_id or str(uuid.uuid4()),
                goal=goal,
                status="running",
                last_observation=initial_observation,
            )
            self.active_task = task
            self._persist(task)

            step_limit = max_steps if max_steps is not None else self.max_steps
            repeat_fail_sig: Optional[str] = None
            repeat_fail_count = 0

            try:
                for step_num in range(step_limit):
                    await self._wait_if_paused(task)
                    if task.cancel_token.is_cancelled():
                        task.status = "cancelled"
                        task.failure_reason = task.cancel_token.reason or "Cancelled by user."
                        self._persist(task)
                        return task

                    # Pull compact relevant memories
                    mem_items = []
                    if self.memory is not None:
                        try:
                            mem_items = self.memory.semantic_search_with_meta(task.goal, n_results=3)
                        except Exception:
                            mem_items = []

                    recent_actions = task.completed_actions[-5:]
                    system_prompt = (
                        "You are Jarvis local agent loop. "
                        "Inspect the goal, recent actions, and latest observation, then select ONE validated tool call. "
                        "Call task_complete when the goal is verified complete."
                    )
                    user_prompt = json.dumps(
                        {
                            "goal": task.goal,
                            "step": step_num + 1,
                            "recent_actions": recent_actions,
                            "last_observation": task.last_observation[:3000],
                            "memories": [m["content"][:200] for m in mem_items],
                        },
                        ensure_ascii=False,
                    )

                    validated, err = await self.llm.select_tool(
                        system_prompt,
                        user_prompt,
                        allowed_tools=allowed_tools,
                    )

                    if task.cancel_token.is_cancelled():
                        task.status = "cancelled"
                        task.failure_reason = task.cancel_token.reason or "Cancelled by user."
                        self._persist(task)
                        return task

                    if validated is None:
                        task.status = "failed"
                        task.failure_reason = f"Invalid tool call: {err}"
                        self._persist(task)
                        return task

                    tool_name = validated.tool
                    args = dict(validated.arguments)

                    if tool_name == "task_complete":
                        task.last_observation = str(args.get("summary", "Completed."))
                        task.status = "completed"
                        self._persist(task)
                        return task

                    if tool_name == "ask_user":
                        task.last_observation = f"Asked user: {args.get('question', '')}"
                        task.status = "paused"
                        self._persist(task)
                        return task

                    # Pre-flight confirmation gate
                    confirm_action = self._requires_confirmation(tool_name, args)
                    if confirm_action:
                        approved = await self._request_confirmation(task, confirm_action, tool_name, args)
                        if not approved:
                            task.status = "cancelled"
                            task.failure_reason = f"User declined confirmation for {confirm_action}."
                            self._persist(task)
                            return task
                        if tool_name == "file_delete":
                            args["confirm_delete"] = True
                        elif tool_name == "github_create_pr":
                            args["confirmed"] = True

                        ckey = self._confirmation_key(tool_name, args)
                        if ckey in self._executed_confirmed_keys:
                            task.status = "failed"
                            task.failure_reason = f"Duplicate confirmed action blocked: {tool_name}"
                            self._persist(task)
                            return task
                        self._executed_confirmed_keys.add(ckey)

                    # Check pause right before action
                    await self._wait_if_paused(task)
                    if task.cancel_token.is_cancelled():
                        task.status = "cancelled"
                        task.failure_reason = task.cancel_token.reason or "Cancelled by user."
                        self._persist(task)
                        return task

                    # Execute with bounded transient retries (never retry validation/confirmation rejections)
                    result: Dict[str, Any] = {}
                    t0 = time.perf_counter()
                    for attempt in range(self.max_transient_retries + 1):
                        result = await self.tool_executor(tool_name, args, task.cancel_token)
                        if result.get("success"):
                            break
                        data = result.get("data") or {}
                        if data.get("requires_confirmation") or result.get("recoverable") is False:
                            break
                        if attempt < self.max_transient_retries and not task.cancel_token.is_cancelled():
                            await asyncio.sleep(0.5)

                    duration_ms = (time.perf_counter() - t0) * 1000.0

                    # Handle worker-reported confirmation requirement (e.g. file_overwrite, file_move_overwrite)
                    data = result.get("data") or {}
                    if not result.get("success") and data.get("requires_confirmation"):
                        ca = str(data.get("confirm_action", "external_action"))
                        approved = await self._request_confirmation(task, ca, tool_name, args)
                        if not approved:
                            task.status = "cancelled"
                            task.failure_reason = f"User declined confirmation for {ca}."
                            self._persist(task)
                            return task
                        args["confirm_overwrite"] = True
                        args["confirm_delete"] = True
                        args["confirmed"] = True
                        result = await self.tool_executor(tool_name, args, task.cancel_token)

                    outcome = "ok" if result.get("success") else "error"
                    err_msg = result.get("error")
                    log_diagnostic(
                        "agent_action",
                        action=tool_name,
                        duration_ms=duration_ms,
                        outcome=outcome,
                        error=err_msg,
                        payload={"task_id": task.task_id, "step": step_num + 1, "arguments": args},
                    )
                    if self.memory is not None:
                        self.memory.record_task_action(
                            task.task_id,
                            tool_name,
                            args,
                            outcome,
                            duration_ms=duration_ms,
                            error=err_msg,
                        )

                    action_record = {
                        "tool": tool_name,
                        "arguments": args,
                        "success": bool(result.get("success")),
                        "error": err_msg,
                    }
                    task.completed_actions.append(action_record)
                    task.last_observation = json.dumps(result.get("data") or {"error": err_msg}, ensure_ascii=False)[:3000]
                    self._persist(task)

                    if task.cancel_token.is_cancelled():
                        task.status = "cancelled"
                        task.failure_reason = task.cancel_token.reason or "Cancelled by user."
                        self._persist(task)
                        return task

                    # Repeat-failure guard (3 consecutive identical failed actions)
                    if not result.get("success"):
                        sig = f"{tool_name}:{json.dumps(args, sort_keys=True)}"
                        if sig == repeat_fail_sig:
                            repeat_fail_count += 1
                        else:
                            repeat_fail_sig = sig
                            repeat_fail_count = 1
                        if repeat_fail_count >= self.max_repeat_failures:
                            task.status = "failed"
                            task.failure_reason = (
                                f"Action '{tool_name}' failed {repeat_fail_count} consecutive times: {err_msg}"
                            )
                            self._persist(task)
                            return task
                    else:
                        repeat_fail_sig = None
                        repeat_fail_count = 0

                task.status = "failed"
                task.failure_reason = f"Reached max_agent_steps ({step_limit})."
                self._persist(task)
                return task
            finally:
                if self.active_task is task and task.status in ("completed", "failed", "cancelled"):
                    self.active_task = None
