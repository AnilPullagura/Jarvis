-- 003: episodes, playbooks, and FTS5 hybrid search
CREATE TABLE IF NOT EXISTS episodes (
  id TEXT PRIMARY KEY,
  root_task_id TEXT,
  host TEXT,
  goal TEXT,
  outcome TEXT,
  summary TEXT,
  lessons_learned TEXT,
  created_at REAL
);
CREATE TABLE IF NOT EXISTS playbooks (
  id TEXT PRIMARY KEY,
  host TEXT NOT NULL,
  situation TEXT NOT NULL,
  steps TEXT NOT NULL,
  success_count INTEGER DEFAULT 0,
  fail_count INTEGER DEFAULT 0,
  last_used REAL,
  created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_playbooks_host ON playbooks(host, situation);
CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
  item_id UNINDEXED,
  content,
  source,
  item_type,
  host,
  tokenize='porter unicode61'
);
