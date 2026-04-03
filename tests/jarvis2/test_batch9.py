import asyncio
import sys
import os

# Add src to path
sys.path.append(os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from jarvis2.core.engine import JarvisEngine
from jarvis2.core.event_bus import Event

async def test_batch9_research_and_save():
    print("\n--- STARTING BATCH 9 VERIFICATION (RESEARCH & SAVE) ---")
    engine = JarvisEngine()
    await engine.initialize()
    
    bus = engine.bus

    # Track results
    confirmed_steps = []
    def on_confirm(event):
        print(f"CONFIRMED: {event.payload['step_id']} ({event.payload.get('worker', 'unknown')})")
        confirmed_steps.append(event.payload['step_id'])

    bus.subscribe("STEP_CONFIRMED", on_confirm)

    # Simulate Speech
    print("\n[TEST 1] Testing 'Research Quantum Computing'...")
    await bus.emit(Event(type="WAKE_WORD_DETECTED", priority=100))
    await asyncio.sleep(1)
    
    await bus.emit(Event(type="USER_SPEECH", priority=60, payload={"text": "Research Quantum Computing and save it"}))
    
    # Wait for completion (Expect ~40s due to rate limit and scraping)
    timeout = 80
    start_time = asyncio.get_event_loop().time()
    
    while (asyncio.get_event_loop().time() - start_time) < timeout:
        await asyncio.sleep(5)
        # Check if we have at least 2 confirmed steps (Research and File)
        if len(confirmed_steps) >= 2:
            print("\nSUCCESS: Research and Save chain completed!")
            break
    
    if len(confirmed_steps) < 2:
        print(f"\nFAILURE: Chain incomplete. Confirmed: {confirmed_steps}")

    # Verify file existence in Downloads/Jarvis 2.0
    base_dir = os.path.join(os.path.expanduser("~"), "Downloads", "Jarvis 2.0")
    files = os.listdir(base_dir)
    research_files = [f for f in files if f.startswith("research_")]
    if research_files:
        print(f"SUCCESS: Found {len(research_files)} research files. Latest: {research_files[-1]}")
    else:
        print("FAILURE: No research files found in Downloads/Jarvis 2.0")

    await engine.shutdown()
    print("\n--- BATCH 9 VERIFICATION COMPLETE ---")

if __name__ == "__main__":
    asyncio.run(test_batch9_research_and_save())
