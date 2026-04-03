from harness import get_harness, run_stress_command

def test_system_operations():
    brain, executor = get_harness()
    
    print("--- STARTING SYSTEM OPERATIONS STRESS TEST ---")
    
    # Test 1: Open an app
    run_stress_command(brain, executor, "Jarvis, open Notepad.")
    
    # Test 2: Open a URL
    run_stress_command(brain, executor, "Open google.com.")
    
    # Test 3: Time
    run_stress_command(brain, executor, "What is the time?")
    
    print("\n--- TEST COMPLETE ---")
    print("Please verify visually if Notepad and Browser windows were opened.")

if __name__ == "__main__":
    test_system_operations()
