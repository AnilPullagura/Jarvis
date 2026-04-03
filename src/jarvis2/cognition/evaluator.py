import asyncio
import json
import time

class Evaluator:
    """
    Cognition Module: Proactive Analyst for Jarvis 2.0.
    Analyzes system history and state to suggest autonomous improvements.
    Rate limited to >= 20s between LLM calls.
    """
    def __init__(self, event_bus, llm_service, self_model):
        self.bus = event_bus
        self.llm = llm_service
        self.model = self_model

    async def start(self):
        # Triggered by timer or state change
        self.bus.subscribe("PASSIVE_COGNITION_TICK", self._on_tick)
        self.bus.subscribe("STEP_FAILED", self._on_step_failed)
        print("DEBUG [Evaluator]: Initialized.")

    async def _on_step_failed(self, event):
        """Section 13: Detect failures and run diagnostics."""
        print(f"DEBUG [Evaluator]: Failure detected in {event.source}. Running diagnostics...")
        report = await self._diagnose_failure(event.payload)
        if report:
            await self.bus.emit(self._create_event("DIAGNOSTIC_REPORT", payload=report, priority=100))
            # Also speak the diagnosis (Section 13.4)
            await self.bus.emit(self._create_event("SPEAK", payload={
                "message": report.get("spoken_explanation", "I encountered an error while processing that request.")
            }, priority=100))

    async def _on_tick(self, event):
        """Perform a proactive analysis sweep."""
        snapshot = self.model.get_snapshot()
        print(f"DEBUG [Evaluator]: Starting proactive sweep (State: {snapshot['state']})")
        
        suggestion = await self._analyze_state(snapshot)
        if suggestion:
            await self.bus.emit(self._create_event("PROACTIVE_SUGGESTION", payload=suggestion, priority=40))

    async def _diagnose_failure(self, failure_payload):
        """Perform root-cause analysis for failures (Section 13)."""
        system_prompt = """
        You are the Diagnostic Engine for Jarvis 2.0.
        Analyze the failure payload and provide a human-centric explanation and technical diagnostic.
        
        RULES:
        1. Output ONLY RAW JSON.
        2. No stack traces in spoken explanation.
        3. suggested_fix should be a technical hint for future refinement.
        4. spoken_explanation must be empathetic and helpful (Section 13.4).
        
        Example Output:
        {
          "failed_step": "research_ai",
          "worker": "ResearchWorker",
          "reason": "403 Forbidden",
          "likely_cause": "The website blocks automated scraping tools.",
          "suggested_fix": "Consider adding a browser-render fallback or rotating user-agents.",
          "spoken_explanation": "I'm sorry, I couldn't research that site as they appear to be blocking my access. I've logged this for technical review.",
          "recoverable": true
        }
        """
        prompt = f"System: {system_prompt}\nFailure: {json.dumps(failure_payload)}"
        
        try:
            raw_json = await self.llm.generate(system_prompt, f"Failure to analyze: {failure_payload}")
            import re
            clean = re.sub(r'```json\s*|\s*```', '', raw_json, flags=re.IGNORECASE).strip()
            match = re.search(r"(\{.*\}|\[.*\])", clean, re.DOTALL)
            if match:
                return json.loads(match.group(0))
            return None
        except Exception as e:
            print(f"ERROR [Evaluator]: Diagnostic reasoning failed: {e}")
            return None

    async def _analyze_state(self, snapshot):
        system_prompt = """
        You are the Evaluator for Jarvis 2.0.
        Analyze the system snapshot and suggest ONE proactive improvement or action.
        
        RULES:
        1. Output ONLY valid JSON.
        2. Suggestion must be relevant to the recent actions and system state.
        3. If CPU > 80%, suggest closing heavy apps or pausing intensive tasks.
        4. If Battery < 20% and not charging, suggest saving work or entering power-save mode.
        5. Action must be something a worker can do (Browser, File, Research, System).
        
        Example Input:
        State: PASSIVE_COGNITION
        Health: {"cpu_load": 95, "battery": 15, "is_charging": false}
        
        Example Output:
        {
          "reasoning": "CPU is extremely high and battery is critical. It might be safe to save all current progress.",
          "suggested_goal": "Save current work reports and suggest power-down.",
          "priority": 100
        }
        """
        prompt = f"System: {system_prompt}\nSnapshot: {json.dumps(snapshot)}"

        try:
            raw_json = await self.llm.generate(system_prompt, f"System snapshot: {snapshot}")
            import re
            clean = re.sub(r'```json\s*|\s*```', '', raw_json, flags=re.IGNORECASE).strip()
            match = re.search(r"(\{.*\}|\[.*\])", clean, re.DOTALL)
            if match:
                return json.loads(match.group(0))
            return None
        except Exception as e:
            print(f"ERROR [Evaluator]: Reasoning failed: {e}")
            return None

    def _create_event(self, event_type, payload=None, priority=40):
        from jarvis2.core.event_bus import Event
        return Event(type=event_type, source="evaluator", payload=payload or {}, priority=priority)
