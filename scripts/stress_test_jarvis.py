import os
import time
import sys
import warnings

# Silence deprecation warnings
warnings.filterwarnings("ignore", category=FutureWarning)

# Add src to path exactly as main.py does
src_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if src_path not in sys.path:
    sys.path.insert(0, src_path)

from services.local_llm_service import LocalLLMService
from core.executor import Executor
from core.tts import TTS

def run_test():
    print("\n--- [START] POLISHED REAL-WORLD RESEARCH TEST ---")
    brain = LocalLLMService()
    executor = Executor(TTS(), gemini=brain)
    
    # Use a unique ID for this test run
    test_id = int(time.time())
    
    # Natural command matching the failing case
    command = "Research on MERN stack and save a report"
    print(f"LOG: Test Prompt: '{command}'")
    
    print("LOG: Triggering brain.parse_intent()...")
    intent_data = brain.parse_intent(command)
    print(f"LOG: Intent Parsed: {intent_data}")
    
    # Manually override the filename to include the test_id for verification
    if "params" in intent_data:
        intent_data["params"]["filename"] = f"Test_Report_{test_id}.txt"
    
    if intent_data.get("intent") == "RESEARCH_REPORT":
        print("LOG: Starting automated research flow (No mocks)...")
        print("LOG: Validating 'time' import and interactive fallback...")
        
        executor.execute(intent_data)
            
        # Verify the file was created in Jarvis files
        jarvis_dir = executor.base_dir
        expected_file = f"Test_Report_{test_id}.txt"
        file_path = os.path.join(jarvis_dir, expected_file)
        
        if os.path.exists(file_path):
            print(f"SUCCESS: Created {expected_file}")
            with open(file_path, "r") as f:
                content = f.read().lower()
                print(f"CONTENT PREVIEW (First 200 chars):\n{content[:200]}...")
                
                # Dynamic integrity check based on topic keywords
                topic_keywords = intent_data["params"].get("topic", "").lower().split()
                if any(kw in content for kw in topic_keywords if len(kw) > 3):
                    print("\nINTEGRITY CHECK: Passed (Content validated).")
                else:
                    print("\nINTEGRITY CHECK: Warning (Keywords not found in content).")
        else:
            print(f"FAILED: No report found at {file_path}")
            # Check for alternative naming if sanitization changed it
            print("LOG: Checking mirror files...")
            mirror_files = [f for f in os.listdir(jarvis_dir) if str(test_id) in f]
            print(f"Found related files: {mirror_files}")
    else:
        print(f"FAILED: Bad intent identified: {intent_data.get('intent')}")

if __name__ == "__main__":
    run_test()
