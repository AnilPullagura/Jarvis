"""Recorder base interfaces and dataclasses (Phase 3.1)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class RecordSpec:
    output_path: Path
    course_slug: str = "capture"
    lesson_ordinal: int = 1
    lesson_title: str = "lesson"
    backend: str = "auto"
    expected_duration_s: Optional[float] = None
    segment_seconds: int = 300
    audio_device: str = ""
    expect_audio: bool = True


@dataclass
class RecordingResult:
    recording_id: str
    backend: str
    path: Path
    duration_s: float = 0.0
    size_bytes: int = 0
    segments: List[Path] = field(default_factory=list)
    qa: Optional[Dict[str, Any]] = None
    error: Optional[str] = None


class Recorder(ABC):
    name: str = "base"

    @abstractmethod
    async def start(self, spec: RecordSpec) -> str:
        pass

    @abstractmethod
    async def status(self) -> Dict[str, Any]:
        pass

    @abstractmethod
    async def stop(self, recording_id: Optional[str] = None) -> RecordingResult:
        pass
