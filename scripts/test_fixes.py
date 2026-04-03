import sys
import os

# Set up paths
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src')))

from core.executor import Executor

class MockTTS:
    def speak(self, text, wait=False):
        print(f"JARVIS Speaking: {text}")

def test_executor():
    executor = Executor(MockTTS())
    
    print("\n--- Testing OPEN_URL Robustness ---")
    executor.execute({"intent": "OPEN_URL", "params": {"url": "youtube.com"}})
    executor.execute({"intent": "OPEN_URL", "params": {"url": "https://google.com"}})
    
    print("\n--- Testing CREATE_FILE with Missing Filename ---")
    executor.execute({"intent": "CREATE_FILE", "params": {"content": "Test content for default file"}})

    print("\n--- Testing Session Persistence (APPEND_TO_FILE) ---")
    # Simulate an active file session
    executor.active_file = "Jarvis_Note.txt"
    executor.execute({"intent": "APPEND_TO_FILE", "params": {"content": "write about AI/ML"}})

    print("\n--- Verifying File Results ---")
    default_path = os.path.join(executor.base_dir, "Jarvis_Note.txt")
    if os.path.exists(default_path):
        print(f"SUCCESS: {default_path} exists.")
        with open(default_path, 'r') as f:
            content = f.read()
            print(f"Content Summary: {content[:50]}...")
            if "Appended content" in content:
                print("SUCCESS: Persistence test passed.")
            else:
                print("FAILED: Persistence test failed.")
    else:
        print("FAILED: Default file not found.")

if __name__ == "__main__":
    test_executor()
