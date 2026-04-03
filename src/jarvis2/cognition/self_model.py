import time
from typing import List, Dict, Any

class SelfModel:
    """
    Cognition Module: System State & History Tracker for Jarvis 2.0.
    Maintains a record of recent events, tasks, and system health.
    """
    def __init__(self, event_bus):
        self.bus = event_bus
        self.history: List[Dict[str, Any]] = []
        self.active_tasks: Dict[str, Any] = {}
        self.last_observation: Dict[str, Any] = {}
        self.max_history = 100

    async def start(self):
        # Subscribe to everything relevant for self-modeling
        self.bus.subscribe("*", self._on_any_event)
        self.bus.subscribe("TASK_EVENTS", self._on_task_event) # In case we use categories
        self.bus.subscribe("SYSTEM_HEALTH", self._on_health_update)
        print("DEBUG [SelfModel]: Initialized.")

    async def _on_any_event(self, event):
        # Log event to history
        self.history.append({
            "type": event.type,
            "source": event.source,
            "timestamp": event.timestamp,
            "correlation_id": event.correlation_id
        })
        if len(self.history) > self.max_history:
            self.history.pop(0)

    async def _on_state_change(self, event):
        self.last_observation["system_state"] = event.payload.get("new_state")

    async def _on_task_event(self, event):
        # Specific tracking for tasks
        pass

    async def _on_health_update(self, event):
        self.last_observation["health"] = event.payload

    def get_snapshot(self) -> Dict[str, Any]:
        """Provides a summarized state for the Evaluator."""
        return {
            "state": self.last_observation.get("system_state", "UNKNOWN"),
            "health": self.last_observation.get("health", {}),
            "recent_actions": self.history[-10:],
            "uptime": time.time() # Simplified
        }
