from harness import get_harness, run_stress_command
import os
import time

def test_research_integration():
    brain, executor = get_harness()
    
    print("--- STARTING RESEARCH INTEGRATION STRESS TEST ---")
    
    # Step 1: Start a session
    run_stress_command(brain, executor, "Jarvis, I am writing a tech news blog. Call it 'Tech_Brief.txt' and start with a headline about Quantum Computing.")
    
    # Step 2: Research a topic (Should append to the file)
    run_stress_command(brain, executor, "Now conduct research on the latest breakthroughs in fusion energy and save the findings to this blog.")
    
    # Step 3: Test 'Scrape this page' feature
    print("\n[VERIFICATION]: Testing 'Scrape this page' feature...")
    run_stress_command(brain, executor, "Jarvis, scrape this page and add the summary here.")
    
    # Step 4: Verify content and Close
    run_stress_command(brain, executor, "Close the session.")
    
    print("\n--- TEST COMPLETE ---")
    
    # Wait for the research to finish (it uses a busy lock)
    # The robust_research method handles the flow.
    # In a real scenario, it might open a browser and wait.
    # For this test, it will likely hit Wikipedia if it can't find a direct source.
    
    print("\n--- VERIFYING RESEARCH RESULTS ---")
    downloads_path = os.path.join(os.path.expanduser("~"), "Downloads")
    jarvis_dir = os.path.join(downloads_path, "Jarvis files")
    
    # Wait a bit longer as research involves LLM synthesis
    time.sleep(5) 
    
    files = os.listdir(jarvis_dir)
    matching_files = [f for f in files if "Research" in f or "Artemis" in f]
    
    if matching_files:
        latest_file = sorted(matching_files)[-1]
        file_path = os.path.join(jarvis_dir, latest_file)
        print(f"Found research file: {latest_file}")
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
            print(f"\nReport Snippet:\n{content[:500]}...")
            
            if "Artemis" in content or "NASA" in content:
                 print("\nSUCCESS: Research report contains relevant information.")
            else:
                 print("\nFAILURE: Report seems generic or unrelated.")
    else:
        print("\nFAILURE: No research report file was created.")

if __name__ == "__main__":
    test_research_integration()
