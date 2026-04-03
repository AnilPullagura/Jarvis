import asyncio
import json

class LLMMock:
    """
    Mock LLM Service for Jarvis 2.0 Batch 5 verification.
    Simulates high-quality JSON responses for Goal extraction and Planning.
    """
    def __init__(self):
        self._last_call = 0
        self._rate_limit = 20

    async def generate(self, system_prompt, prompt_text):
        now = asyncio.get_event_loop().time()
        if now - self._last_call < self._rate_limit:
            wait_time = self._rate_limit - (now - self._last_call)
            print(f"DEBUG [LLMMock]: Rate limit hit. Waiting {wait_time:.1f}s...")
            await asyncio.sleep(wait_time)
            now = asyncio.get_event_loop().time()
        
        self._last_call = now
        print(f"DEBUG [LLMMock]: Generating for {prompt_text[:20]}...")
        await asyncio.sleep(1) # Processing overhead
        
        # Determine if we are commanding or planning
        if "Commander" in system_prompt:
            return json.dumps({
                "goal": "Collect information about renewable energy and summarize it in a report.",
                "constraints": {"topic": "renewable energy", "format": "summary"},
                "confidence": 0.98
            })
        
        elif "Planner" in system_prompt:
            return json.dumps([
                {"worker": "MockWorker", "params": {"sleep": 1}},
                {"worker": "MockWorker", "params": {"sleep": 2}}
            ])
            
        return "{}"
