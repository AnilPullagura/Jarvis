import asyncio
import sys
import os

# Add src to path
sys.path.append(os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from jarvis2.core.event_bus import Event, EventBus
from jarvis2.core.observation_engine import ObservationEngine
from jarvis2.workers.file_worker import FileWorker
from jarvis2.workers.browser_worker import BrowserWorker
from jarvis2.workers.research_worker import ResearchWorker

async def test_batch6_workers():
    print("\n--- STARTING BATCH 6 VERIFICATION ---")
    bus = EventBus()
    oe = ObservationEngine(bus)
    fw = FileWorker(bus)
    bw = BrowserWorker(bus)
    rw = ResearchWorker(bus)
    
    await bus.start()
    await oe.start()
    # Workers subscribe in __init__, no start() needed

    # Helpers
    confirmations = []
    async def track_confirmations(event):
        print(f"DEBUG: STEP_CONFIRMED for {event.source}: {event.payload['step_id']}")
        confirmations.append(event.payload['step_id'])

    bus.subscribe("STEP_CONFIRMED", track_confirmations)

    # 1. Test FileWorker
    print("\n[TEST 1] Testing FileWorker (Real-world verification)...")
    test_path = "tmp_jarvis_test.txt"
    if os.path.exists(test_path): os.remove(test_path)
    
    await bus.emit(Event(type="EXECUTE_STEP", priority=80, payload={
        "task_id": "task-1", "step_id": "step-file",
        "worker": "FileWorker", "params": {"path": test_path, "content": "Worker test.", "mode": "write"}
    }))
    
    await asyncio.sleep(1)
    if os.path.exists(test_path) and "step-file" in confirmations:
        print("SUCCESS: File created and verified by ObservationEngine.")
    else:
        print(f"FAILURE: File check failed. Exists: {os.path.exists(test_path)}, Confirmed: {'step-file' in confirmations}")

    # 2. Test BrowserWorker
    print("\n[TEST 2] Testing BrowserWorker (Mock scrape)...")
    await bus.emit(Event(type="EXECUTE_STEP", priority=80, payload={
        "task_id": "task-1", "step_id": "step-browser",
        "worker": "BrowserWorker", "params": {"action": "scrape"}
    }))
    await asyncio.sleep(1)
    if "step-browser" in confirmations:
        print("SUCCESS: BrowserWorker result confirmed.")
    
    # 3. Test ResearchWorker
    print("\n[TEST 3] Testing ResearchWorker...")
    await bus.emit(Event(type="EXECUTE_STEP", priority=80, payload={
        "task_id": "task-1", "step_id": "step-research",
        "worker": "ResearchWorker", "params": {"topic": "Quantum Computing"}
    }))
    await asyncio.sleep(3) # Research takes 2s
    if "step-research" in confirmations:
        print("SUCCESS: ResearchWorker result confirmed.")

    await bus.stop()
    if os.path.exists(test_path): os.remove(test_path)
    print("\n--- BATCH 6 VERIFICATION COMPLETE ---")

if __name__ == "__main__":
    asyncio.run(test_batch6_workers())
