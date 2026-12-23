-- 004: write-ahead action journal (G20)
CREATE TABLE IF NOT EXISTS action_journal (
  id TEXT PRIMARY KEY,
  node_id TEXT NOT NULL,
  root_task_id TEXT,
  tool TEXT NOT NULL,
  args_json TEXT NOT NULL DEFAULT '{}',
  idempotency_key TEXT,
  state TEXT NOT NULL,
  result_json TEXT,
  ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_journal_node ON action_journal(node_id, state);
