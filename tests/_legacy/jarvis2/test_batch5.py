import asyncio
import sys
import os
import time

# Add src to path
sys.path.append(os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from jarvis2.core.event_bus import Event, EventBus
from jarvis2.cognition.commander import Commander
from jarvis2.cognition.planner import Planner
from jarvis2.cognition.llm_mock import LLMMock

async def test_batch5_cognition():
    print("\n--- STARTING BATCH 5 VERIFICATION ---")
    bus = EventBus()
    llm = LLMMock()
    commander = Commander(bus, llm)
    planner = Planner(bus, llm)
    
    await bus.start()
    await commander.start()
    await planner.start()

    # 1. Test Full Cognitive Loop (Speech -> Goal -> Plan)
    print("\n[TEST 1] Testing Speech-to-Plan Flow...")
    goal_captured = asyncio.Future()
    plan_captured = asyncio.Future()

    async def on_goal(event):
        print(f"DEBUG: GOAL CAPTURED: {event.payload['goal']}")
        if not goal_captured.done():
            goal_captured.set_result(event.payload)

    async def on_plan(event):
        print(f"DEBUG: PLAN CAPTURED with {len(event.payload['steps'])} steps.")
        if not plan_captured.done():
            plan_captured.set_result(event.payload)

    bus.subscribe("GOAL_READY", on_goal)
    bus.subscribe("PLAN_READY", on_plan)

    # Emit speech
    await bus.emit(Event(type="USER_SPEECH", priority=60, payload={"text": "Summarize solar energy and save it."}))
    
    # Wait for the chain to complete (Note: 2 LLM calls = ~40s if rate limited)
    # But wait! Commander calls LLM, THEN Planner calls LLM. 
    # Since they share the same LLM mock, the 20s limit should apply between them.
    print("Waiting for cognition chain (expecting ~20s delay)...")
    start_time = time.time()
    
    try:
        goal = await asyncio.wait_for(goal_captured, timeout=10)
        print("Progress: Goal Extracted.")
        plan = await asyncio.wait_for(plan_captured, timeout=30)
        end_time = time.time()
        
        print(f"Cognitive Loop successful in {end_time - start_time:.1f}s.")
        if end_time - start_time >= 20:
             print("SUCCESS: Rate limit enforcement verified.")
        else:
             print("WARNING: Rate limit was not enforced (Check timing).")
             
    except asyncio.TimeoutError:
        print("FAILURE: Cognition chain timed out.")

    await bus.stop()
    print("\n--- BATCH 5 VERIFICATION COMPLETE ---")

if __name__ == "__main__":
    asyncio.run(test_batch5_cognition())
