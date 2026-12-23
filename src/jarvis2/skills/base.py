"""Skill contract for deterministic state machines supervised by TaskEngine (Phase 4.1)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict


@dataclass
class SkillEvent:
    kind: str  # progress | lesson_verified | blocker | escalation | completed | failed
    message: str
    data: Dict[str, Any] = field(default_factory=dict)


class Skill(ABC):
    name: str = "base_skill"

    @abstractmethod
    async def run(self, ctx: Dict[str, Any]) -> AsyncIterator[SkillEvent]:
        yield SkillEvent(kind="completed", message="done")
