import os
import sys
import json
from dotenv import load_dotenv

# Add src to path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

from services.gemini_service import GeminiService
from services.local_llm_service import LocalLLMService
from core.offline_parser import OfflineParser
from core.executor import Executor

class MockTTS:
    def speak(self, text, wait=False):
        print(f"[JARVIS SPEAKS]: {text}")

def get_harness():
    load_dotenv()
    tts = MockTTS()
    from services.local_llm_service import LocalLLMService
    brain = LocalLLMService()
    executor = Executor(tts, gemini=brain)
    return brain, executor

def run_stress_command(brain, executor, command):
    print(f"\n[USER COMMAND]: {command}")
    
    # 1. Clean input like main.py does
    words = command.lower().split()
    noise = ["the", "please", "can", "you", "jarvis", "actual", "actually"]
    while words and words[0] in noise:
        words.pop(0)
    cleaned_command = " ".join(words)
    
    # 2. Check Offline Parser for system commands
    from core.offline_parser import OfflineParser
    offline = OfflineParser()
    intent_data = offline.parse(cleaned_command)
    
    if intent_data.get("intent") == "TELL_TIME":
        print(f"DEBUG: Handled by Offline Parser")
    else:
        # 3. Use Local Brain
        print(f"DEBUG: Parsing intent via Local Brain for: {cleaned_command}")
        intent_data = brain.parse_intent(cleaned_command, active_file=executor.active_file)

    print(f"DEBUG: Final Intent Data: {json.dumps(intent_data, indent=2)}")
    
    # Execute
    executor.execute(intent_data)
    
    return intent_data
