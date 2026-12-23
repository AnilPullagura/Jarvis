"""AgentLoop façade delegating to hierarchical TaskEngine (preserves full public API)."""

from jarvis2.cognition.task_engine.engine import AgentTaskState, TaskEngine


class AgentLoop(TaskEngine):
    """Backwards-compatible façade over TaskEngine."""
    pass


__all__ = ["AgentLoop", "AgentTaskState", "TaskEngine"]
