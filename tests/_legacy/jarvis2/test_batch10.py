import asyncio
import sys
import os

# Add src to path
sys.path.append(os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from jarvis2.core.engine import JarvisEngine
from jarvis2.core.event_bus import Event

async def test_batch10_system_and_media():
    print("\n--- STARTING BATCH 10 VERIFICATION (SYSTEM & MEDIA) ---")
    engine = JarvisEngine()
    await engine.initialize()
    
    bus = engine.bus

    # Track results
    confirmed_steps = []
    def on_confirm(event):
        print(f"CONFIRMED: {event.payload['step_id']} ({event.source})")
        confirmed_steps.append(event.payload['step_id'])

    bus.subscribe("STEP_CONFIRMED", on_confirm)

    # 1. Test App Opener
    print("\n[TEST 1] Testing 'Open Notepad'...")
    await bus.emit(Event(type="USER_SPEECH", priority=60, payload={"text": "Open notepad"}))
    
    # Wait for completion
    await asyncio.sleep(60) # LLM Reasoning delay + execution

    # 2. Test Media Playback
    print("\n[TEST 2] Testing 'Play Queen on YouTube'...")
    await bus.emit(Event(type="USER_SPEECH", priority=60, payload={"text": "Play Queen on Youtube"}))
    
    await asyncio.sleep(60) # LLM Reasoning delay + execution

    print(f"\nVerification Results: {len(confirmed_steps)} steps confirmed.")
    if len(confirmed_steps) >= 2:
        print("SUCCESS: System and Media workers verified.")
    else:
        print("FAILURE: Verification incomplete.")

    await engine.shutdown()
    print("\n--- BATCH 10 VERIFICATION COMPLETE ---")

if __name__ == "__main__":
    asyncio.run(test_batch10_system_and_media())
