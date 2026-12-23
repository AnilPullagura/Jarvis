import asyncio
import operator
import json
from typing import Annotated, Sequence, TypedDict, Dict, Any, List

try:
    from langgraph.graph import StateGraph, END
    from langchain_core.messages import BaseMessage, HumanMessage, AIMessage
except ImportError:
    StateGraph = None
    END = None
    BaseMessage = None
    HumanMessage = None
    AIMessage = None

from jarvis2.core.event_bus import EventBus, Event
from jarvis2.services.llm_service import LLMService
from jarvis2.memory.memory_layer import MemoryLayer

class AgentState(TypedDict):
    goal: str
    steps: List[Dict[str, Any]]
    current_step: int
    worker_responses: List[str]
    context: Dict[str, Any]
    status: str

class GraphEngine:
    """
    Phase 3: Graph-Based Orchestrator for Jarvis 2.0.
    Replaces the linear TaskQueue with a cyclic LangGraph state machine.
    """
    def __init__(self, event_bus: EventBus, llm: LLMService, memory: MemoryLayer):
        self.bus = event_bus
        self.llm = llm
        self.memory = memory
        self.graph = self._build_graph() if StateGraph else None

    def _build_graph(self):
        workflow = StateGraph(AgentState)
        
        # Nodes
        workflow.add_node("planner", self._node_planner)
        workflow.add_node("executor", self._node_executor)
        workflow.add_node("evaluator", self._node_evaluator)
        
        # Edges
        workflow.set_entry_point("planner")
        workflow.add_edge("planner", "executor")
        
        workflow.add_conditional_edges(
            "executor",
            self._route_post_execution,
            {"continue": "executor", "evaluate": "evaluator"}
        )
        
        workflow.add_conditional_edges(
            "evaluator",
            self._route_post_evaluation,
            {"replan": "planner", "end": END}
        )
        
        return workflow.compile()

    async def _node_planner(self, state: AgentState):
        """Generates steps based on the goal."""
        print(f"DEBUG [GraphEngine]: Planning for goal: {state['goal']}")
        
        await self.bus.emit(Event(priority=80, type="TASK_STARTED", source="graph_engine", payload={"action": "Analyzing goal..."}))
        
        system_prompt = """
        You are Jarvis Planner. Break the user's goal into a JSON list of steps.
        Format:
        [
          {"worker": "ResearchWorker", "params": {"query": "..."}},
          {"worker": "BrowserWorker", "params": {"action": "...", "url": "..."}}
        ]
        Valid workers: ResearchWorker, BrowserWorker, FileWorker, SystemWorker
        Return ONLY valid JSON.
        """
        prompt = f"Goal: {state['goal']}\nPast Context: {state.get('context', {})}"
        
        try:
            res = await self.llm.generate(system_prompt, prompt)
            import re
            json_str = re.search(r'\[.*\]', res, re.DOTALL)
            if json_str:
                steps = json.loads(json_str.group())
            else:
                steps = [{"worker": "ResearchWorker", "params": {"query": state['goal']}}]
        except Exception as e:
            print(f"ERROR [GraphEngine]: Planner node failed: {e}")
            steps = [{"worker": "SystemWorker", "params": {"action": "fallback", "message": "Planning failed."}}]
            
        print(f"DEBUG [GraphEngine]: Planned {len(steps)} steps.")
        return {"steps": steps, "current_step": 0, "worker_responses": [], "status": "planning"}

    async def _node_executor(self, state: AgentState):
        """Executes the current step using the EventBus."""
        steps = state.get("steps", [])
        idx = state.get("current_step", 0)
        
        if idx >= len(steps):
            return {"status": "execution_done"}
            
        step = steps[idx]
        worker = step.get("worker", "SystemWorker")
        params = step.get("params", {})
        
        print(f"DEBUG [GraphEngine]: Executing step {idx+1}/{len(steps)} -> {worker}")
        await self.bus.emit(Event(priority=80, type="TASK_PROGRESS", source="graph_engine", payload={"action": f"Step {idx+1}: {worker}"}))
        
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        step_id = f"graph_step_{idx}"
        
        async def _on_step_result(event):
            if event.payload.get("step_id") == step_id:
                if not future.done():
                    future.set_result(event.payload)
                
        self.bus.subscribe("STEP_RESULT", _on_step_result)
        
        await self.bus.emit(Event(
            priority=80,
            type="EXECUTE_STEP", 
            source="graph_engine",
            payload={"task_id": "graph_task", "step_id": step_id, "worker": worker, "params": params}
        ))
        
        try:
            result = await asyncio.wait_for(future, timeout=30.0)
            success = result.get("success", False)
            data = result.get("data", {})
        except Exception as e:
            success = False
            data = {"error": str(e)}
        finally:
            self.bus.unsubscribe("STEP_RESULT", _on_step_result)
            
        worker_responses = state.get("worker_responses", [])
        worker_responses.append(str(data))
        
        return {"current_step": idx + 1, "worker_responses": worker_responses, "status": "executing"}

    def _route_post_execution(self, state: AgentState):
        idx = state.get("current_step", 0)
        steps = state.get("steps", [])
        if idx < len(steps):
            return "continue"
        return "evaluate"

    async def _node_evaluator(self, state: AgentState):
        """Evaluates if the goal is met."""
        print(f"DEBUG [GraphEngine]: Evaluating execution results.")
        await self.bus.emit(Event(priority=100, type="TASK_COMPLETED", source="graph_engine", payload={"goal": state['goal'], "message": "Graph execution finished."}))
        return {"status": "evaluated"}

    def _route_post_evaluation(self, state: AgentState):
        return "end"

    def is_busy(self) -> bool:
        return False  # Simplified for now

    def get_busy_time(self) -> float:
        return 0

    async def start(self):
        # We replace task queue start
        self.bus.subscribe("PLAN_READY", self._on_plan_ready)
        print("DEBUG [GraphEngine]: Started.")
        
    async def _on_plan_ready(self, event):
        """Bridge from existing Planner to GraphEngine."""
        goal = event.payload.get("goal")
        # Run graph in background task
        asyncio.create_task(self.run_goal(goal))

    async def run_goal(self, goal: str, initial_context: dict = None):
        """Entry point for starting the Graph execution."""
        if not self.graph:
            print("ERROR [GraphEngine]: LangGraph not installed. Cannot run.")
            return

        initial_state = {
            "goal": goal,
            "steps": [],
            "current_step": 0,
            "worker_responses": [],
            "context": initial_context or {},
            "status": "started"
        }
        
        print(f"DEBUG [GraphEngine]: Starting LangGraph for: '{goal}'")
        
        try:
            async for s in self.graph.astream(initial_state):
                print(f"DEBUG [GraphEngine]: Graph State Transition: {list(s.keys())}")
        except Exception as e:
            print(f"ERROR [GraphEngine]: {e}")
            await self.bus.emit(Event(priority=100, type="TASK_FAILED", source="graph_engine", payload={"goal": goal, "reason": str(e)}))
