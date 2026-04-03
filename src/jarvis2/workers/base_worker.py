from abc import ABC, abstractmethod
from typing import Dict, Any, Optional
from dataclasses import dataclass

@dataclass
class WorkerResult:
    success: bool
    data: Any = None
    error: Optional[str] = None
    recoverable: bool = True

class BaseWorker(ABC):
    """
    Template for all Jarvis 2.0 Workers.
    Workers are deterministic and MUST NOT contain LLM reasoning.
    """
    def __init__(self, event_bus):
        self.bus = event_bus

    @abstractmethod
    async def validate(self, params: Dict[str, Any]) -> bool:
        """Verify pre-conditions before execution."""
        pass

    @abstractmethod
    async def execute(self, params: Dict[str, Any]) -> WorkerResult:
        """Perform the actual system action."""
        pass

    async def start(self):
        """Optional start hook for workers."""
        pass

    def _create_event(self, event_type: str, payload: Dict[str, Any], priority: int = 80, correlation_id: str = ""):
        from jarvis2.core.event_bus import Event
        return Event(type=event_type, source=self.__class__.__name__, payload=payload, priority=priority, correlation_id=correlation_id)
