-- 001: hierarchical task tree (Phase 3 / §3)
CREATE TABLE IF NOT EXISTS task_nodes (
  id TEXT PRIMARY KEY,
  root_task_id TEXT NOT NULL,
  parent_id TEXT,
  ordinal INTEGER NOT NULL DEFAULT 0,
  kind TEXT NOT NULL,
  title TEXT NOT NULL,
  success_criteria TEXT NOT NULL DEFAULT '[]',
  allowed_tools TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'pending',
  attempts INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL DEFAULT 3,
  step_budget INTEGER NOT NULL DEFAULT 20,
  checkpoint TEXT,
  blocker TEXT,
  result TEXT,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_nodes_root ON task_nodes(root_task_id, parent_id, ordinal);
