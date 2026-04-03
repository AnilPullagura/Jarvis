from typing import Dict, Any, List

def validate_goal(data: Any) -> bool:
    """Validate goal structure from Commander."""
    if not isinstance(data, dict): return False
    return "goal" in data

def validate_plan(data: Any) -> bool:
    """Validate plan structure from Planner."""
    if not isinstance(data, list): return False
    for step in data:
        if not validate_step(step): return False
    return True

def validate_step(data: Any) -> bool:
    """Validate atomic step structure."""
    if not isinstance(data, dict): return False
    return "worker" in data and "params" in data
