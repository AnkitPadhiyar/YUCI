import json
import re
import sqlite3
import uuid
from typing import Any
from app.core.database import db_session

ALLOWED_JOB_TRANSITIONS: dict[str, set[str]] = {
    "queued": {"running", "cancelled"},
    "running": {"succeeded", "failed", "cancelled"},
    "failed": {"queued"},
    "succeeded": set(),
    "cancelled": set(),
}
WORKER_ONLY_STATUSES: frozenset[str] = frozenset({"running", "succeeded", "failed"})


class JobNotFoundError(Exception):
    """Raised when a requested generation job does not exist."""


class ShotNotFoundError(Exception):
    """Raised when a job references a nonexistent shot."""


class InvalidJobTransitionError(Exception):
    """Raised when a job status transition is not permitted."""


class RetryLimitExceededError(Exception):
    """Raised when a failed job has reached its maximum retry attempts."""


class WorkerStateForbiddenError(Exception):
    """Raised when an untrusted caller attempts to set a worker-only execution state."""


class StaleClaimError(InvalidJobTransitionError):
    """Raised when a worker attempts to mutate a job using an invalid or expired claim token."""


_CREDENTIAL_URL_RE = re.compile(r"(https?://)([^/\s:@]+):([^/\s@]+)@", re.IGNORECASE)
_BEARER_OR_BASIC_RE = re.compile(r"\b(Bearer|Basic)\s+[A-Za-z0-9._\-+/=]+", re.IGNORECASE)
_KEY_VALUE_SECRET_RE = re.compile(
    r"\b(api[_-]?key|token|secret|password|passwd|auth(?:orization)?)\s*([:=])\s*(['\"]?)[^\s'\",;]+\3",
    re.IGNORECASE,
)
_PREFIXED_TOKEN_RE = re.compile(r"\b(?:sk|pk|rk|AIza|ghp|gho|xoxb)-[A-Za-z0-9_\-]{8,}\b")


def sanitize_error_message(message: str, max_length: int = 1000) -> str:
    """Redact credentials, tokens, and secret-bearing URLs before persisting errors."""
    cleaned = _CREDENTIAL_URL_RE.sub(r"\1***:***@", message)
    cleaned = _BEARER_OR_BASIC_RE.sub(r"\1 [REDACTED]", cleaned)
    cleaned = _KEY_VALUE_SECRET_RE.sub(r"\1\2[REDACTED]", cleaned)
    cleaned = _PREFIXED_TOKEN_RE.sub("[REDACTED]", cleaned)
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > max_length:
        return cleaned[: max_length - 3] + "..."
    return cleaned


def _row_to_job(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data["parameters"] = json.loads(data["parameters"]) if data["parameters"] else {}
    raw_meta = data.get("result_metadata")
    data["result_metadata"] = json.loads(raw_meta) if raw_meta else {}
    data["is_simulated"] = bool(data.get("is_simulated", 0))
    return data


def create_job(
    shot_id: str,
    provider: str,
    model: str,
    prompt: str,
    parameters: dict[str, Any] | None = None,
    max_attempts: int = 3,
) -> dict[str, Any]:
    """Create and persist a new queued generation job for an existing shot."""
    job_id = str(uuid.uuid4())
    serialized_params = json.dumps(parameters or {})

    with db_session() as conn:
        shot = conn.execute(
            "SELECT shot_id FROM shots WHERE shot_id = ?", (shot_id,)
        ).fetchone()
        if not shot:
            raise ShotNotFoundError(f"Shot '{shot_id}' not found.")

        conn.execute(
            """
            INSERT INTO generation_jobs (
                job_id, shot_id, provider, model, prompt, parameters, status, attempt_count, max_attempts
            ) VALUES (?, ?, ?, ?, ?, ?, 'queued', 0, ?)
            """,
            (job_id, shot_id, provider, model, prompt, serialized_params, max_attempts),
        )

    created = get_job(job_id)
    assert created is not None
    return created


def list_jobs(
    shot_id: str | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    """List persisted generation jobs, optionally filtered by shot_id and status."""
    clauses: list[str] = []
    params: list[Any] = []
    if shot_id is not None:
        clauses.append("shot_id = ?")
        params.append(shot_id)
    if status is not None:
        clauses.append("status = ?")
        params.append(status)

    where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    query = f"SELECT * FROM generation_jobs{where_sql} ORDER BY created_at ASC, rowid ASC"

    with db_session() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
        return [_row_to_job(r) for r in rows]


def get_job(job_id: str) -> dict[str, Any] | None:
    """Retrieve a single generation job by UUID."""
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM generation_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
        return _row_to_job(row) if row else None


def update_job_status(
    job_id: str,
    target_status: str,
    error_message: str | None = None,
    output_path: str | None = None,
    *,
    trusted_worker: bool = False,
) -> dict[str, Any]:
    """Validate and apply a lifecycle status transition to a generation job.

    Execution states (running, succeeded, failed) require trusted_worker=True so
    ordinary API callers cannot forge execution progress or completion.
    """
    if not trusted_worker and target_status in WORKER_ONLY_STATUSES:
        raise WorkerStateForbiddenError(
            f"Status '{target_status}' can only be set by a trusted execution worker."
        )

    with db_session() as conn:
        row = conn.execute(
            "SELECT status, attempt_count, max_attempts, error_message, output_path FROM generation_jobs WHERE job_id = ?",
            (job_id,),
        ).fetchone()
        if not row:
            raise JobNotFoundError(f"Job '{job_id}' not found.")

        current_status = row["status"]
        if target_status not in ALLOWED_JOB_TRANSITIONS.get(current_status, set()):
            raise InvalidJobTransitionError(
                f"Cannot transition job from '{current_status}' to '{target_status}'."
            )

        if current_status == "failed" and target_status == "queued":
            if row["attempt_count"] >= row["max_attempts"]:
                raise RetryLimitExceededError(
                    f"Job '{job_id}' has reached maximum attempts ({row['max_attempts']})."
                )

        new_attempt_count = (
            row["attempt_count"] + 1
            if target_status == "running"
            else row["attempt_count"]
        )
        new_error_message = (
            error_message if error_message is not None else row["error_message"]
        )
        new_output_path = (
            output_path if output_path is not None else row["output_path"]
        )

        conn.execute(
            """
            UPDATE generation_jobs
            SET status = ?,
                attempt_count = ?,
                error_message = ?,
                output_path = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE job_id = ?
            """,
            (
                target_status,
                new_attempt_count,
                new_error_message,
                new_output_path,
                job_id,
            ),
        )

    updated = get_job(job_id)
    assert updated is not None
    return updated


def retry_job(job_id: str) -> dict[str, Any]:
    """Re-queue an eligible failed generation job without exceeding max_attempts."""
    job = get_job(job_id)
    if not job:
        raise JobNotFoundError(f"Job '{job_id}' not found.")
    if job["status"] != "failed":
        raise InvalidJobTransitionError(
            f"Cannot retry job in '{job['status']}' status; job must be 'failed'."
        )
    return update_job_status(job_id, "queued", trusted_worker=False)


def _claim_job_in_tx(
    conn: sqlite3.Connection,
    job_id: str,
    worker_id: str,
    lease_timeout_seconds: int,
) -> dict[str, Any] | None:
    claim_token = str(uuid.uuid4())
    lease_modifier = f"+{lease_timeout_seconds} seconds"
    cursor = conn.execute(
        """
        UPDATE generation_jobs
        SET status = 'running',
            attempt_count = attempt_count + 1,
            worker_id = ?,
            claim_token = ?,
            claimed_at = CURRENT_TIMESTAMP,
            lease_expires_at = datetime('now', ?),
            updated_at = CURRENT_TIMESTAMP
        WHERE job_id = ?
          AND status = 'queued'
          AND attempt_count < max_attempts
        """,
        (worker_id, claim_token, lease_modifier, job_id),
    )
    if cursor.rowcount != 1:
        return None
    row = conn.execute(
        "SELECT * FROM generation_jobs WHERE job_id = ?", (job_id,)
    ).fetchone()
    return _row_to_job(row) if row else None


def claim_job(
    job_id: str,
    worker_id: str,
    *,
    lease_timeout_seconds: int = 300,
) -> dict[str, Any] | None:
    """Atomically claim a specific queued job for execution by worker_id."""
    if lease_timeout_seconds <= 0:
        raise ValueError("lease_timeout_seconds must be positive.")
    with db_session() as conn:
        # Acquire SQLite's write lock up front so competing claims cannot both succeed.
        conn.execute("BEGIN IMMEDIATE")
        return _claim_job_in_tx(conn, job_id, worker_id, lease_timeout_seconds)


def claim_next_queued_job(
    worker_id: str,
    *,
    lease_timeout_seconds: int = 300,
) -> dict[str, Any] | None:
    """Atomically claim the oldest eligible queued job for execution."""
    if lease_timeout_seconds <= 0:
        raise ValueError("lease_timeout_seconds must be positive.")
    with db_session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """
            SELECT job_id
            FROM generation_jobs
            WHERE status = 'queued'
              AND attempt_count < max_attempts
            ORDER BY created_at ASC, rowid ASC
            LIMIT 1
            """
        ).fetchone()
        if not row:
            return None
        return _claim_job_in_tx(conn, row["job_id"], worker_id, lease_timeout_seconds)


def renew_job_lease(
    job_id: str,
    *,
    claim_token: str,
    lease_timeout_seconds: int = 300,
) -> bool:
    """Extend lease_expires_at only if running, claim_token matches, and lease is unexpired."""
    if not claim_token:
        raise ValueError("claim_token must be non-empty.")
    if lease_timeout_seconds <= 0:
        raise ValueError("lease_timeout_seconds must be positive.")

    lease_modifier = f"+{lease_timeout_seconds} seconds"
    with db_session(timeout_seconds=1.0, busy_timeout_ms=500) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.execute(
            """
            UPDATE generation_jobs
            SET lease_expires_at = datetime('now', ?),
                updated_at = CURRENT_TIMESTAMP
            WHERE job_id = ?
              AND status = 'running'
              AND claim_token = ?
              AND lease_expires_at IS NOT NULL
              AND datetime(lease_expires_at) > datetime('now')
            """,
            (lease_modifier, job_id, claim_token),
        )
        return cursor.rowcount == 1


def _raise_fenced_mutation_error(
    conn: sqlite3.Connection, job_id: str, action: str
) -> None:
    existing = conn.execute(
        "SELECT status, lease_expires_at FROM generation_jobs WHERE job_id = ?",
        (job_id,),
    ).fetchone()
    if not existing:
        raise JobNotFoundError(f"Job '{job_id}' not found.")
    if existing["status"] == "running":
        raise StaleClaimError(
            f"Cannot {action} job '{job_id}': lease has expired or claim token is stale."
        )
    raise StaleClaimError(
        f"Cannot {action} job '{job_id}' in '{existing['status']}' status; must be 'running' with an unexpired claim token."
    )


def complete_job(
    job_id: str,
    *,
    claim_token: str,
    output_path: str | None,
    result_metadata: dict[str, Any],
    is_simulated: bool,
) -> dict[str, Any]:
    """Persist a validated provider result for an unexpired running job matching claim_token."""
    if not claim_token:
        raise ValueError("claim_token must be non-empty.")
    serialized_meta = json.dumps(result_metadata)
    persisted_output = None if is_simulated else output_path
    with db_session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.execute(
            """
            UPDATE generation_jobs
            SET status = 'succeeded',
                output_path = ?,
                result_metadata = ?,
                is_simulated = ?,
                claim_token = NULL,
                lease_expires_at = NULL,
                completed_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE job_id = ?
              AND status = 'running'
              AND claim_token = ?
              AND lease_expires_at IS NOT NULL
              AND datetime(lease_expires_at) > datetime('now')
            """,
            (persisted_output, serialized_meta, int(is_simulated), job_id, claim_token),
        )
        if cursor.rowcount != 1:
            _raise_fenced_mutation_error(conn, job_id, "complete")
    updated = get_job(job_id)
    assert updated is not None
    return updated


def fail_job(
    job_id: str,
    *,
    claim_token: str,
    error_message: str,
) -> dict[str, Any]:
    """Transition an unexpired running job matching claim_token to failed."""
    if not claim_token:
        raise ValueError("claim_token must be non-empty.")
    safe_error = sanitize_error_message(error_message)
    with db_session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.execute(
            """
            UPDATE generation_jobs
            SET status = 'failed',
                error_message = ?,
                claim_token = NULL,
                lease_expires_at = NULL,
                completed_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE job_id = ?
              AND status = 'running'
              AND claim_token = ?
              AND lease_expires_at IS NOT NULL
              AND datetime(lease_expires_at) > datetime('now')
            """,
            (safe_error, job_id, claim_token),
        )
        if cursor.rowcount != 1:
            _raise_fenced_mutation_error(conn, job_id, "fail")
    updated = get_job(job_id)
    assert updated is not None
    return updated


def recover_stale_running_jobs(
    lease_timeout_seconds: int = 300,
) -> list[dict[str, Any]]:
    """Mark running jobs whose worker lease has expired as failed (never auto-requeued)."""
    if lease_timeout_seconds < 0:
        raise ValueError("lease_timeout_seconds must be non-negative.")

    modifier = f"-{lease_timeout_seconds} seconds"
    reason = (
        f"Worker lease expired after {lease_timeout_seconds}s; "
        "job marked failed for explicit retry review."
    )
    recovered_ids: list[str] = []
    with db_session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            """
            SELECT job_id
            FROM generation_jobs
            WHERE status = 'running'
              AND (
                (lease_expires_at IS NOT NULL AND datetime(lease_expires_at) <= datetime('now'))
                OR (lease_expires_at IS NULL AND claimed_at IS NOT NULL AND datetime(claimed_at) <= datetime('now', ?))
              )
            """,
            (modifier,),
        ).fetchall()
        recovered_ids = [r["job_id"] for r in rows]
        if recovered_ids:
            placeholders = ",".join("?" for _ in recovered_ids)
            conn.execute(
                f"""
                UPDATE generation_jobs
                SET status = 'failed',
                    error_message = ?,
                    claim_token = NULL,
                    lease_expires_at = NULL,
                    completed_at = CURRENT_TIMESTAMP,
                    updated_at = CURRENT_TIMESTAMP
                WHERE job_id IN ({placeholders}) AND status = 'running'
                """,
                (reason, *recovered_ids),
            )

    return [job for jid in recovered_ids if (job := get_job(jid)) is not None]
