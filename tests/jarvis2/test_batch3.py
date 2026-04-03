import asyncio
import sys
import os

# Add src to path
sys.path.append(os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from jarvis2.core.event_bus import Event, EventBus
from jarvis2.core.task_queue import TaskQueue
from jarvis2.core.observation_engine import ObservationEngine
from jarvis2.core.interrupt_controller import InterruptController
from jarvis2.workers.mock_worker import MockWorker

async def test_batch3_interrupts():
    print("\n--- STARTING BATCH 3 VERIFICATION ---")
    bus = EventBus()
    tq = TaskQueue(bus)
    oe = ObservationEngine(bus)
    ic = InterruptController(bus)
    worker = MockWorker(bus)
    
    await bus.start()
    await tq.start()
    await oe.start()
    await ic.start()

    # 1. Test Pause/Resume
    print("\n[TEST 1] Testing Pause and Resume Flow...")
    plan_event = Event(
        type="PLAN_READY",
        priority=80,
        payload={
            "goal": "Long Task",
            "steps": [{"worker": "MockWorker", "params": {"sleep": 5}}]
        }
    )
    await bus.emit(plan_event)
    await asyncio.sleep(1) # Let task start
    
    print("Emitting USER_INTERRUPT (wait)...")
    await bus.emit(Event(type="USER_INTERRUPT", priority=100, payload={"command": "wait"}))
    await asyncio.sleep(1)
    
    # Verify task is paused (would need status check, but we look at logs)
    print("Task should be paused. Resuming with CONFIRMATION(yes)...")
    await bus.emit(Event(type="CONFIRMATION_RECEIVED", priority=100, payload={"choice": "yes"}))
    await asyncio.sleep(6) # Should finish
    print("Pause/Resume test complete.")

    # 2. Test Cancel
    print("\n[TEST 2] Testing Stop/Cancel Flow...")
    await bus.emit(Event(type="PLAN_READY", priority=80, payload={
        "goal": "Another Task",
        "steps": [{"worker": "MockWorker", "params": {"sleep": 10}}]
    }))
    await asyncio.sleep(1)
    
    print("Emitting USER_INTERRUPT (stop)...")
    await bus.emit(Event(type="USER_INTERRUPT", priority=100, payload={"command": "stop"}))
    await asyncio.sleep(1)
    
    # Task should be gone.
    print("Stop test complete.")

    await bus.stop()
    print("\n--- BATCH 3 VERIFICATION COMPLETE ---")

if __name__ == "__main__":
    asyncio.run(test_batch3_interrupts())
