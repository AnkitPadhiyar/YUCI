import sqlite3
from contextlib import contextmanager
from app.core.config import DB_PATH, STATE_DIR

SCHEMA = (
"PRAGMA foreign_keys = ON;"
"CREATE TABLE IF NOT EXISTS project (project_id TEXT PRIMARY KEY, title TEXT NOT NULL, season INTEGER NOT NULL, description TEXT NOT NULL DEFAULT '');"
"CREATE TABLE IF NOT EXISTS episodes (episode_id TEXT PRIMARY KEY, title TEXT NOT NULL, season_id TEXT NOT NULL DEFAULT 'S01');"
"CREATE TABLE IF NOT EXISTS shots (shot_id TEXT PRIMARY KEY, episode_id TEXT NOT NULL REFERENCES episodes(episode_id), scene INTEGER NOT NULL, title TEXT NOT NULL, duration_seconds INTEGER NOT NULL CHECK(duration_seconds > 0), status TEXT NOT NULL DEFAULT 'planned', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);"
"CREATE TABLE IF NOT EXISTS reviews (review_id INTEGER PRIMARY KEY AUTOINCREMENT, shot_id TEXT NOT NULL REFERENCES shots(shot_id), decision TEXT NOT NULL CHECK(decision IN ('approved','rejected')), score REAL NOT NULL CHECK(score >= 0 AND score <= 10), notes TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);"
"CREATE TABLE IF NOT EXISTS generation_attempts (attempt_id INTEGER PRIMARY KEY AUTOINCREMENT, shot_id TEXT NOT NULL REFERENCES shots(shot_id), provider TEXT NOT NULL, status TEXT NOT NULL, output_path TEXT, latency_seconds REAL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);"
"CREATE TABLE IF NOT EXISTS generation_jobs (job_id TEXT PRIMARY KEY, shot_id TEXT NOT NULL REFERENCES shots(shot_id), provider TEXT NOT NULL, model TEXT NOT NULL, prompt TEXT NOT NULL, parameters TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','running','succeeded','failed','cancelled')), attempt_count INTEGER NOT NULL DEFAULT 0 CHECK(attempt_count >= 0), max_attempts INTEGER NOT NULL DEFAULT 3 CHECK(max_attempts >= 1), error_message TEXT, output_path TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);"
)
def connect():
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    return c
@contextmanager
def db_session():
    c = connect()
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()
def initialize_database():
    with db_session() as c:
        c.executescript(SCHEMA)
