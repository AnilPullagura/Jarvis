import asyncio
import sys
import os

# Add src to path
sys.path.append(os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from jarvis2.core.event_bus import Event, EventBus
from jarvis2.core.state_machine import State, StateMachine
from jarvis2.perception.wake_listener import WakeListener
from jarvis2.perception.speech_listener import SpeechListener
from jarvis2.perception.system_watcher import SystemWatcher

async def test_batch4_perception():
    print("\n--- STARTING BATCH 4 VERIFICATION ---")
    bus = EventBus()
    sm = StateMachine(bus)
    wl = WakeListener(bus)
    sl = SpeechListener(bus)
    sw = SystemWatcher(bus)
    
    await bus.start()
    await sm.start()
    await wl.start()
    await sl.start()
    await sw.start()

    # 1. Start in DORMANT
    print("\n[TEST 1] Testing Hardware focus in DORMANT...")
    # Give it a moment to stabilize state signals
    await asyncio.sleep(0.5)
    print(f"Current State: {sm.current_state}")
    print(f"WakeListener Active: {wl.active}")
    print(f"SpeechListener Active: {sl.active}")
    
    # 2. Transition to SESSION via wake-word
    print("\n[TEST 2] Testing Hardware handoff to SESSION...")
    await wl.simulate_wake_word()
    await asyncio.sleep(0.5)
    print(f"Current State: {sm.current_state}")
    print(f"WakeListener Active: {wl.active}")
    print(f"SpeechListener Active: {sl.active}")
    
    # 3. Simulate speech in SESSION
    print("\n[TEST 3] Testing Transcription in SESSION...")
    speech_received = []
    
    async def track_speech(event):
        speech_received.append(event.payload["text"])
        print(f"EVENT RECEIVED: USER_SPEECH -> {event.payload['text']}")

    bus.subscribe("USER_SPEECH", track_speech)
    await sl.simulate_user_speech("Hello Jarvis!")
    await asyncio.sleep(0.5)
    
    if "Hello Jarvis!" in speech_received:
        print("SUCCESS: User speech successfully captured in session.")
    else:
        print("FAILURE: User speech not captured or listener was paused incorrectly.")

    # 4. Transition to PASSIVE_COGNITION
    print("\n[TEST 4] Testing PASSIVE_COGNITION (No Microphone)...")
    await sm.transition(State.PASSIVE_COGNITION)
    await asyncio.sleep(0.5)
    print(f"Current State: {sm.current_state}")
    print(f"WakeListener Active: {wl.active}")
    print(f"SpeechListener Active: {sl.active}")
    
    await sl.simulate_user_speech("Listen while in passive?")
    # No speech event should be emitted

    await bus.stop()
    print("\n--- BATCH 4 VERIFICATION COMPLETE ---")

if __name__ == "__main__":
    asyncio.run(test_batch4_perception())
