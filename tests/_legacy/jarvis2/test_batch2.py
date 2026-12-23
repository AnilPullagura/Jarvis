import asyncio
import sys
import os

# Add src to path
sys.path.append(os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from jarvis2.core.event_bus import Event, EventBus
from jarvis2.core.task_queue import TaskQueue
from jarvis2.core.observation_engine import ObservationEngine
from jarvis2.workers.mock_worker import MockWorker

async def test_batch2_execution_loop():
    print("\n--- STARTING BATCH 2 VERIFICATION ---")
    bus = EventBus()
    tq = TaskQueue(bus)
    oe = ObservationEngine(bus)
    worker = MockWorker(bus)
    
    await bus.start()
    await tq.start()
    await oe.start()

    # 1. Simulate a Plan with 2 steps
    print("\n[TEST 1] Testing Execution Loop (2 steps)...")
    plan_event = Event(
        type="PLAN_READY",
        priority=80,
        payload={
            "goal": "Test execution loop",
            "steps": [
                {"worker": "MockWorker", "params": {"sleep": 1}},
                {"worker": "MockWorker", "params": {"sleep": 1}}
            ]
        }
    )
    
    await bus.emit(plan_event)
    
    # Wait for completion (2 steps * 1s each + overhead)
    print("Waiting for task completion...")
    await asyncio.sleep(5)
    
    # Check if a task was processed (we'd need to expose task status for better test)
    # Since we don't have a database yet, we look at logs.
    print("Execution loop test complete.")

    # 2. Test Execution Lock
    print("\n[TEST 2] Testing Execution Lock...")
    # Send two tasks. They should run sequentially.
    await bus.emit(Event(type="PLAN_READY", priority=80, payload={"goal": "Task A", "steps": [{"worker": "MockWorker", "params": {"sleep": 2}}] }))
    await bus.emit(Event(type="PLAN_READY", priority=80, payload={"goal": "Task B", "steps": [{"worker": "MockWorker", "params": {"sleep": 1}}] }))
    
    await asyncio.sleep(1)
    # Task A should be running, Task B should be in queue.
    # We can't easily assert on internal state without exposing it, 
    # but the logs will show the order.

    await asyncio.sleep(5)
    
    await bus.stop()
    print("\n--- BATCH 2 VERIFICATION COMPLETE ---")

if __name__ == "__main__":
    asyncio.run(test_batch2_execution_loop())
