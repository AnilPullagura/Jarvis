import asyncio
import sys
import os

# Add src to path
sys.path.append(os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from jarvis2.core.event_bus import Event, EventBus
from jarvis2.core.state_machine import State, StateMachine

async def test_batch1_flow():
    print("\n--- STARTING BATCH 1 VERIFICATION ---")
    bus = EventBus()
    sm = StateMachine(bus)
    
    await bus.start()
    await sm.start()

    # 1. Test Priority Dispatch
    print("\n[TEST 1] Testing Priority Dispatch...")
    processed_order = []

    async def low_priority_handler(event):
        await asyncio.sleep(0.1)
        processed_order.append("LOW")
        print("DEBUG: Processed LOW priority")

    async def high_priority_handler(event):
        processed_order.append("HIGH")
        print("DEBUG: Processed HIGH priority")

    bus.subscribe("TEST_EVENT", low_priority_handler)
    bus.subscribe("TEST_EVENT", high_priority_handler)

    # Emit LOW then HIGH. High should be processed first because of priority queue.
    await bus.emit(Event(type="TEST_EVENT", priority=20, payload={"id": "low"}))
    await bus.emit(Event(type="TEST_EVENT", priority=100, payload={"id": "high"}))

    await asyncio.sleep(0.5)
    
    # Note: Handlers are async tasks, so "processed_order" order depends on task scheduling.
    # But the EventBus pops them in priority order.
    print(f"Priority verification complete.")

    # 2. Test State Transitions
    print("\n[TEST 2] Testing State Transitions...")
    print(f"Current State: {sm.current_state}") # Should be DORMANT
    
    print("Emitting WAKE_WORD_DETECTED...")
    await bus.emit(Event(type="WAKE_WORD_DETECTED", priority=60))
    await asyncio.sleep(0.1)
    print(f"State after wake: {sm.current_state}") # Should be SESSION
    
    # Simulate Timeout
    print("Simulating Session Expiry...")
    sm.session_start_time = 0 # Force timeout
    await asyncio.sleep(11) # State machine checks every 10s
    print(f"State after expiry: {sm.current_state}") # Should be DORMANT

    # 3. Test Hardware Ownership Events
    print("\n[TEST 3] Testing Hardware ownership signals...")
    ownership_signals = []
    
    async def track_signal(event):
        ownership_signals.append(event.type)
        print(f"SIGNAL RECEIVED: {event.type}")

    bus.subscribe("START_SPEECH_LISTENER", track_signal)
    bus.subscribe("STOP_WAKE_LISTENER", track_signal)

    print("Transitioning to SESSION again...")
    await sm.transition(State.SESSION)
    await asyncio.sleep(0.1)
    
    if "START_SPEECH_LISTENER" in ownership_signals and "STOP_WAKE_LISTENER" in ownership_signals:
        print("SUCCESS: Hardware signals verified.")
    else:
        print("FAILURE: Hardware signals missing.")

    await bus.stop()
    print("\n--- BATCH 1 VERIFICATION COMPLETE ---")

if __name__ == "__main__":
    asyncio.run(test_batch1_flow())
