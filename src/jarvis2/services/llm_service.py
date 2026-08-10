import asyncio
import json
import time
import requests
import re
from typing import Optional, Dict, Callable

class LLMService:
    """
    Asynchronous service for interacting with local Ollama LLM.
    Enforces a strict 20-second rate limit between generation calls.
    """
    def __init__(self, event_bus=None, model: str = "llama3.2", host: str = "http://127.0.0.1:11434"):
        self.bus = event_bus
        self.model = model
        self.url = f"{host}/api/generate"
        self.last_call_time = 0.0
        self.rate_limit = 20.0 # seconds
        self.timeout = 60.0 # Section 3.3

    async def generate(self, system_prompt: str, user_prompt: str, retries: int = 2) -> str:
        """
        Generates a response from the LLM with retry logic.
        Enforces 20s rate limit before proceeding.
        """
        # 1. Rate Limit Enforcement
        now = time.time()
        elapsed = now - self.last_call_time
        if elapsed < self.rate_limit:
            wait_time = self.rate_limit - elapsed
            await asyncio.sleep(wait_time)
            now = time.time()

        # 2. Prepare Payload
        full_prompt = f"System: {system_prompt}\n\nUser: {user_prompt}\n\nAssistant:"
        payload = {
            "model": self.model,
            "prompt": full_prompt,
            "stream": False,
            "options": {
                "temperature": 0.1,
                "num_predict": 500
            }
        }

        # 3. Call Ollama (Blocking call wrapped in thread for async) with Retries
        loop = asyncio.get_event_loop()
        last_error = None
        
        for attempt in range(retries):
            try:
                response = await loop.run_in_executor(None, lambda: requests.post(self.url, json=payload, timeout=self.timeout))
                response.raise_for_status()
                
                self.last_call_time = time.time()
                return response.json().get("response", "").strip()
            except Exception as e:
                print(f"WARNING [LLMService]: Generation attempt {attempt + 1} failed: {e}")
                last_error = e
                await asyncio.sleep(2) # Backoff
                
        print(f"ERROR [LLMService]: All generation attempts failed. Last error: {last_error}")
        if self.bus:
            from jarvis2.core.event_bus import Event
            asyncio.create_task(self.bus.emit(Event(type="LLM_TIMEOUT", source="llm_service", payload={"error": str(last_error)}, priority=100)))
        return f"Error: {str(last_error)}"

    async def generate_json(self, system_prompt: str, user_prompt: str, validator: Optional[Callable] = None) -> dict:
        """Robustly Extract JSON from LLM response and validate."""
        system_prompt += "\nOutput ONLY raw JSON. No conversational text. No markdown codes."
        raw = await self.generate(system_prompt, user_prompt)
        
        try:
            # 1. Clean markdown blocks
            clean = re.sub(r'```json\s*|\s*```', '', raw, flags=re.IGNORECASE).strip()
            
            # 2. Extract first matching JSON block
            match = re.search(r"(\{.*\}|\[.*\])", clean, re.DOTALL)
            
            def auto_repair_json(text: str) -> str:
                # Count and append missing braces
                open_braces = text.count('{')
                closed_braces = text.count('}')
                open_brackets = text.count('[')
                closed_brackets = text.count(']')
                
                if open_braces > closed_braces:
                    text += '}' * (open_braces - closed_braces)
                if open_brackets > closed_brackets:
                    text += ']' * (open_brackets - closed_brackets)
                return text

            if match:
                json_str = match.group(0)
                json_str = re.sub(r',\s*([\}\]])', r'\1', json_str) # Trailing comma fix
                json_str = auto_repair_json(json_str)
                data = json.loads(json_str)
            else:
                clean = auto_repair_json(clean)
                data = json.loads(clean)

            # 3. Validation (Section 3)
            if validator and not validator(data):
                print(f"ERROR [LLMService]: Schema validation failed for {raw[:100]}", flush=True)
                # We should emit an event here, but LLMService doesn't have the bus usually.
                # However, for this contract, we'll just return {} and the caller (Commander/Planner) will handle it.
                return {}
            
            return data
        except Exception as e:
            print(f"DEBUG [LLMService]: JSON hard-parse failed: {e}. Raw: {raw[:200]}", flush=True)
            return {}
