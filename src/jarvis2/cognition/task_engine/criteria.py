"""Pydantic schemas for TaskEngine plans, criteria, and live plan patches (Phase 2.1)."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class Criterion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal[
        "url_matches",
        "text_present",
        "selector_visible",
        "media_state",
        "file_exists",
        "file_min_size",
        "recorder_state",
        "llm_judge",
    ]
    args: Dict[str, Any] = Field(default_factory=dict)


class PlanNode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(..., min_length=1)
    kind: Literal["subtask", "skill_step", "recovery"] = "subtask"
    skill: Optional[str] = None
    success_criteria: List[Criterion] = Field(default_factory=list)
    allowed_tools: List[str] = Field(default_factory=list)
    step_budget: int = Field(default=20, ge=1, le=200)
    max_attempts: int = Field(default=3, ge=1, le=10)


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nodes: List[PlanNode] = Field(..., min_length=1, max_length=12)


class PlanPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["add_after", "remove", "reorder", "update_criteria", "replace_goal", "note"]
    target_title: Optional[str] = None
    new_goal: Optional[str] = None
    new_node: Optional[PlanNode] = None
    new_criteria: Optional[List[Criterion]] = None
    reason: str = ""


class JudgeVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    passed: bool
    reason: str


class BlockerDiagnosis(BaseModel):
    model_config = ConfigDict(extra="forbid")
    blocker_type: str
    summary: str
    suggested_steps: List[str] = Field(default_factory=list)
