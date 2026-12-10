import json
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


def _row_to_job(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data["parameters"] = json.loads(data["parameters"]) if data["parameters"] else {}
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
