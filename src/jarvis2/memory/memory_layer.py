import sqlite3
import os
import json
from datetime import datetime
from collections import deque

class MemoryLayer:
    """
    Step 3: Memory Layer for Jarvis 2.0.
    Handles Short-Term Memory (volatile) and Long-Term Patterns (SQLite).
    """
    def __init__(self, db_path="logs/jarvis_memory.db"):
        self.db_path = db_path
        self.stm = deque(maxlen=50) # Short-Term Memory: last 50 events/interactions
        
        # Ensure directory exists
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self._init_db()

    def _init_db(self):
        """Initialize SQLite database if it doesn't exist."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            # User Patterns & Preferences
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS user_patterns (
                    key TEXT PRIMARY KEY,
                    value TEXT,
                    last_updated TIMESTAMP
                )
            """)
            # Interaction Log (Long Term)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS interaction_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TIMESTAMP,
                    role TEXT,
                    content TEXT,
                    metadata TEXT
                )
            """)
            conn.commit()

    def add_to_stm(self, role: str, content: str, metadata: dict = None):
        """Add interaction to Short-Term Memory."""
        entry = {
            "timestamp": datetime.now().isoformat(),
            "role": role,
            "content": content,
            "metadata": metadata or {}
        }
        self.stm.append(entry)
        
        # Also persist to DB for long-term audit
        self._persist_interaction(role, content, metadata)

    def _persist_interaction(self, role: str, content: str, metadata: dict = None):
        """Save interaction to SQLite."""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO interaction_log (timestamp, role, content, metadata) VALUES (?, ?, ?, ?)",
                    (datetime.now().isoformat(), role, content, json.dumps(metadata or {}))
                )
                conn.commit()
        except Exception as e:
            print(f"ERROR [MemoryLayer]: Database persistence failed: {e}")

    def get_context(self, limit=10):
        """Retrieve recent context for LLM prompts."""
        return list(self.stm)[-limit:]

    def store_pattern(self, key: str, value: str):
        """Store a durable user pattern or preference."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT OR REPLACE INTO user_patterns (key, value, last_updated) VALUES (?, ?, ?)",
                (key, value, datetime.now().isoformat())
            )
            conn.commit()

    def get_pattern(self, key: str) -> str:
        """Retrieve a stored pattern."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT value FROM user_patterns WHERE key = ?", (key,))
            row = cursor.fetchone()
            return row[0] if row else None
