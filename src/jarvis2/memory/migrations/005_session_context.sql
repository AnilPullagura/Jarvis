-- 005: durable cross-task SessionContext (Plan v3 A1)
CREATE TABLE IF NOT EXISTS session_context (
  key TEXT PRIMARY KEY,
  value_json TEXT NOT NULL,
  updated_at REAL NOT NULL
);
