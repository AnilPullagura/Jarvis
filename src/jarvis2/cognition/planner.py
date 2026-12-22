import asyncio
import time
import json
import re
from typing import Dict, Any, List, Optional
from jarvis2.core.event_bus import Event

class Planner:
    """
    Intelligence Module: Task Decomposer for Jarvis 2.0.
    Converts a structured GOAL + CONSTRAINTS into atomic executable steps.
    """
    def __init__(self, event_bus, llm_service):
        self.bus = event_bus
        self.llm = llm_service

    async def start(self):
        self.bus.subscribe("GOAL_READY", self._on_goal_ready)
        print("DEBUG [Planner]: Initialized.")

    async def _on_goal_ready(self, event):
        goal = event.payload.get("goal")
        constraints = event.payload.get("constraints", {})
        
        if not goal:
            return

        # Section 5.2: Spoken feedback for planning start
        if goal == "chat":
             await self.bus.emit(Event(priority=90, type="SPEAK", source="planner", payload={"message": "Sure."}))
        else:
             await self.bus.emit(Event(priority=90, type="SPEAK", source="planner", payload={"message": "Now I scan and choose an approach, then let you know."}))
        
        steps = await self._decompose_goal(goal, constraints)
        
        if steps:
            # Section 5.1: Spoken feedback for command accepted / start
            await self.bus.emit(Event(priority=90, type="TASK_STARTED", source="planner", payload={"action": "I'll take care of that."}))
            
            await self.bus.emit(Event(priority=80, type="PLAN_READY", payload={
                "goal": goal,
                "steps": steps
            }, correlation_id=event.correlation_id))
        else:
            await self.bus.emit(Event(type="TASK_FAILED", source="planner", payload={
                "reason": "I'm sorry, I cannot perform that action as it's outside my current capabilities.",
                "goal": goal
            }, priority=100, correlation_id=event.correlation_id))

    async def _decompose_goal(self, goal: str, constraints: Dict[str, Any]) -> List[Dict[str, Any]]:
        system_prompt = """
        You are the Planner for Jarvis 2.0.
        Decompose the GOAL into atomic executable steps.
        
        AVAILABLE WORKERS:
        - MockWorker: {"sleep": int}
        - FileWorker: {"path": str, "content": str, "mode": "write"|"append"}
        - ResearchWorker: {"topic": str}
        - BrowserWorker: {"action": "open"|"search"|"scrape", "url": str, "query": str}
        - SystemWorker: {"action": "open_app"|"find_file", "target": str}
        - MediaWorker: {"action": "play"|"search_play", "query": str, "platform": "youtube"|"spotify"}
        - VisionWorker: {"action": "analyze_screen"|"find_error", "query": str}
        - ChatWorker: {"user_query": str}
        
        Format: [{"worker": "WorkerName", "params": {...}}]
        """
        user_prompt = f"Goal: {goal}\nConstraints: {json.dumps(constraints)}"
        
        try:
            data = await self.llm.generate_json(system_prompt, user_prompt)
            if isinstance(data, list):
                return data
            return []
        except Exception as e:
            print(f"ERROR [Planner]: Decomposition failed: {e}")
            return []
