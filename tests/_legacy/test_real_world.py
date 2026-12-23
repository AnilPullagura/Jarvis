import asyncio
import time
import os
import json
import sys

# Ensure src is in python path
sys.path.append(os.path.abspath("src"))

from jarvis2.core.engine import JarvisEngine
from jarvis2.core.event_bus import Event

async def run_scenario(name, description, engine, speech=None, wait=60):
    print(f"\n>>> SCENARIO: {name}")
    print(f"    {description}")
    
    if speech:
        await engine.speech_listener.simulate_user_speech(speech)
    
    await asyncio.sleep(wait)

async def main():
    print("--- JARVIS 2.0 REAL-WORLD VALIDATION SUITE ---")
    engine = JarvisEngine()
    await engine.initialize()
    
    # Start engine in background
    runner = asyncio.create_task(engine.run_forever())
    
    try:
        # GROUP A: Wake & Session
        print("\n[GROUP A] Wake Lifecycle")
        await engine.bus.emit(Event(type="WAKE_WORD_DETECTED", source="test_harness", priority=100))
        await asyncio.sleep(2)
        print(f"Current State: {engine.state_machine.current_state}")
        
        # GROUP B: Active Page Summary
        await run_scenario("Summary", "Simulating page summary request", engine, "summarize this page and save it")
        
        # GROUP C: Research Fallback
        await run_scenario("Research", "Simulating research task with fallback", engine, "research quantum computing trends and save report", wait=20)
        
        # GROUP E: App Launch
        await run_scenario("App Launch", "Opening Calculator", engine, "open calculator")
        
        # GROUP G: Interrupt
        print("\n[GROUP G] Interrupt Test")
        await engine.speech_listener.simulate_user_speech("Research deep learning")
        await asyncio.sleep(2)
        print("Emitting STOP...")
        await engine.bus.emit(Event(type="USER_SPEECH", source="test_harness", payload={"text": "STOP"}, priority=100))
        await asyncio.sleep(5)
        
        # GROUP I: Error Handling (Diagnostic Test)
        await run_scenario("Error Handling", "Testing non-existent app launch", engine, "open impossible_app_xyz")
        
        # Verify Diagnostic Log
        if os.path.exists("logs/diagnostics.jsonl"):
            print("\n[DIAGNOSTICS] Verification:")
            with open("logs/diagnostics.jsonl", "r") as f:
                lines = f.readlines()
                print(f"Logged {len(lines)} diagnostic entries.")
                if lines:
                    print(f"Last Log: {lines[-1].strip()}")
        else:
            print("\n[WARNING] No diagnostic log found!")

    finally:
        print("\n--- VALIDATION COMPLETE ---")
        await engine.shutdown()
        runner.cancel()

if __name__ == "__main__":
    asyncio.run(main())
