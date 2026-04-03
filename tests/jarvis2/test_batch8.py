import asyncio
import sys
import os
import requests

# Add src to path
sys.path.append(os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from jarvis2.core.event_bus import Event, EventBus
from jarvis2.cognition.commander import Commander
from jarvis2.cognition.planner import Planner
from jarvis2.services.llm_service import LLMService

async def test_batch8_real_llm():
    print("\n--- STARTING BATCH 8 VERIFICATION (REAL LLM) ---")
    
    # 1. Check if Ollama is running
    try:
        requests.get("http://localhost:11434/api/tags", timeout=2)
        print("SUCCESS: Ollama detected.")
    except Exception:
        print("FAILURE: Ollama not found at localhost:11434. Please start Ollama to run this test.")
        return

    bus = EventBus()
    llm = LLMService()
    commander = Commander(bus, llm)
    planner = Planner(bus, llm)
    
    await bus.start()
    await commander.start()
    await planner.start()

    # Track results
    results = {"goal": None, "plan": None}

    async def on_goal(event):
        print(f"DEBUG: Goal Extracted: {event.payload['goal']}")
        results["goal"] = event.payload

    async def on_plan(event):
        print(f"DEBUG: Plan Generated with {len(event.payload['steps'])} steps.")
        results["plan"] = event.payload

    bus.subscribe("GOAL_READY", on_goal)
    bus.subscribe("PLAN_READY", on_plan)

    # 2. Test Goal Extraction
    print("\n[TEST 1] Testing Real Goal Extraction...")
    test_speech = "Hey Jarvis, can you find some information about the latest SpaceX launch and save it in a report called spacex.md?"
    await bus.emit(Event(type="USER_SPEECH", priority=60, payload={"text": test_speech}))
    
    print("Waiting for cognition chain (this may take 40s due to 20s rate limit)...")
    
    # Wait for goal and plan (each step has 20s rate limit in LLMService if called sequentially)
    # Commander starts immediately (last_call_time = 0)
    # Planner will wait 20s.
    
    timeout = 60
    start_time = asyncio.get_event_loop().time()
    while (asyncio.get_event_loop().time() - start_time) < timeout:
        await asyncio.sleep(2)
        if results["goal"] and results["plan"]:
            break

    if results["goal"]:
        print("SUCCESS: Real goal extraction verified.")
    else:
        print("FAILURE: Goal extraction timed out or failed.")

    if results["plan"]:
        print("SUCCESS: Real plan generation verified.")
        for i, step in enumerate(results["plan"]["steps"]):
            print(f"  Step {i+1}: {step['worker']} -> {step['params']}")
    else:
        print("FAILURE: Plan generation timed out or failed.")

    await bus.stop()
    print("\n--- BATCH 8 VERIFICATION COMPLETE ---")

if __name__ == "__main__":
    asyncio.run(test_batch8_real_llm())
