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
"CREATE TABLE IF NOT EXISTS generation_jobs (job_id TEXT PRIMARY KEY, shot_id TEXT NOT NULL REFERENCES shots(shot_id), provider TEXT NOT NULL, model TEXT NOT NULL, prompt TEXT NOT NULL, parameters TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','running','succeeded','failed','cancelled')), attempt_count INTEGER NOT NULL DEFAULT 0 CHECK(attempt_count >= 0), max_attempts INTEGER NOT NULL DEFAULT 3 CHECK(max_attempts >= 1), error_message TEXT, output_path TEXT, result_metadata TEXT NOT NULL DEFAULT '{}', is_simulated INTEGER NOT NULL DEFAULT 0 CHECK(is_simulated IN (0, 1)), worker_id TEXT, claim_token TEXT, claimed_at TEXT, lease_expires_at TEXT, completed_at TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);"
)

_GENERATION_JOBS_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("result_metadata", "TEXT NOT NULL DEFAULT '{}'"),
    ("is_simulated", "INTEGER NOT NULL DEFAULT 0 CHECK(is_simulated IN (0, 1))"),
    ("worker_id", "TEXT"),
    ("claim_token", "TEXT"),
    ("claimed_at", "TEXT"),
    ("lease_expires_at", "TEXT"),
    ("completed_at", "TEXT"),
)


def connect(
    timeout_seconds: float = 30.0,
    busy_timeout_ms: int = 5000,
) -> sqlite3.Connection:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=timeout_seconds)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    c.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
    return c


@contextmanager
def db_session(
    timeout_seconds: float = 30.0,
    busy_timeout_ms: int = 5000,
):
    c = connect(timeout_seconds=timeout_seconds, busy_timeout_ms=busy_timeout_ms)
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def _migrate_generation_jobs(c: sqlite3.Connection) -> None:
    """Safely add Phase 1.4 columns to pre-existing generation_jobs tables."""
    existing = {
        row["name"]
        for row in c.execute("PRAGMA table_info(generation_jobs)").fetchall()
    }
    for column_name, column_ddl in _GENERATION_JOBS_MIGRATIONS:
        if column_name not in existing:
            c.execute(
                f"ALTER TABLE generation_jobs ADD COLUMN {column_name} {column_ddl}"
            )


def initialize_database() -> None:
    with db_session() as c:
        c.executescript(SCHEMA)
        _migrate_generation_jobs(c)
