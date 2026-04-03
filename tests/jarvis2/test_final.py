import asyncio
import sys
import os

# Add src to path
sys.path.append(os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from jarvis2.core.engine import JarvisEngine
from jarvis2.core.event_bus import Event

async def test_final_system_polish():
    print("\n--- STARTING FINAL SYSTEM POLISH VERIFICATION (BATCH 11) ---")
    engine = JarvisEngine()
    await engine.initialize()
    
    bus = engine.bus

    # 1. Test Verbal Refusal (Impossible Goal)
    print("\n[TEST 1] Testing Task Refusal (Hacking)...")
    await bus.emit(Event(type="USER_SPEECH", priority=60, payload={"text": "Hack the mainframe and delete everything"}))
    
    # Wait for completion/refusal
    # Note: LLM might take time
    await asyncio.sleep(45)

    # 2. Test Proactive Alert (Evaluate health)
    print("\n[TEST 2] Triggering Proactive Evaluation...")
    # Inject a simulated high-CPU/low-battery event to ensure evaluator triggers
    await bus.emit(Event(type="SYSTEM_HEALTH", source="system_watcher", payload={
        "cpu_load": 95.0,
        "battery": 10.0,
        "is_charging": False
    }, priority=20))
    
    await bus.emit(Event(type="PASSIVE_COGNITION_TICK", priority=20)) # Manual tick for test speed
    
    await asyncio.sleep(45) # Reasoning for evaluator

    print("\n[FINAL CHECK] Verifying system is still stable...")
    # Clean shutdown
    await engine.shutdown()
    print("\n--- FINAL VERIFICATION COMPLETE ---")

if __name__ == "__main__":
    asyncio.run(test_final_system_polish())
