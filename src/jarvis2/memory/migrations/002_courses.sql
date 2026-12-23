-- 002: course/lesson progress (plain SQL — never vector-search counters)
CREATE TABLE IF NOT EXISTS courses (
  id TEXT PRIMARY KEY,
  root_task_id TEXT,
  url TEXT,
  title TEXT,
  host TEXT,
  policy TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'active',
  created_at REAL,
  updated_at REAL
);
CREATE TABLE IF NOT EXISTS lessons (
  id TEXT PRIMARY KEY,
  course_id TEXT NOT NULL,
  ordinal INTEGER NOT NULL,
  title TEXT,
  url TEXT,
  expected_duration_s REAL,
  status TEXT NOT NULL DEFAULT 'pending',
  recording_path TEXT,
  recorded_duration_s REAL,
  size_bytes INTEGER,
  qa TEXT,
  attempts INTEGER DEFAULT 0,
  last_error TEXT,
  updated_at REAL,
  UNIQUE(course_id, ordinal)
);
