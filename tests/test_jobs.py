import os
import sqlite3
import uuid
from pathlib import Path

TEST_DB = Path(__file__).parent / "test_production.sqlite3"
os.environ.setdefault("ITV_DB_PATH", str(TEST_DB))

import pytest
from fastapi.testclient import TestClient
from app.core.database import db_session
from app.init_db import seed
from app.main import app
from app.services import jobs


def setup_module() -> None:
    if TEST_DB.exists():
        TEST_DB.unlink()
    seed()


def teardown_module() -> None:
    if TEST_DB.exists():
        TEST_DB.unlink()


def _create_sample_job(
    client: TestClient,
    shot_id: str = "EP01-S001",
    max_attempts: int = 3,
) -> dict:
    payload = {
        "shot_id": shot_id,
        "provider": "comfyui-local",
        "model": "sdxl-base-1.0",
        "prompt": "Mumbai skyline at monsoon dusk, cinematic wide shot",
        "parameters": {"steps": 30, "cfg_scale": 7.5, "seed": 42},
        "max_attempts": max_attempts,
    }
    response = client.post("/api/v1/jobs", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_job_creation_and_shot_lifecycle_independence() -> None:
    with TestClient(app) as client:
        shot_before = client.get("/api/v1/shots/EP01-S001").json()
        job = _create_sample_job(client, shot_id="EP01-S001")

        parsed_uuid = uuid.UUID(job["job_id"])
        assert str(parsed_uuid) == job["job_id"]
        assert job["shot_id"] == "EP01-S001"
        assert job["provider"] == "comfyui-local"
        assert job["model"] == "sdxl-base-1.0"
        assert job["parameters"] == {"steps": 30, "cfg_scale": 7.5, "seed": 42}
        assert job["status"] == "queued"
        assert job["attempt_count"] == 0
        assert job["max_attempts"] == 3
        assert job["error_message"] is None
        assert job["output_path"] is None

        shot_after = client.get("/api/v1/shots/EP01-S001").json()
        assert shot_after["status"] == shot_before["status"]


def test_job_retrieval() -> None:
    with TestClient(app) as client:
        created = _create_sample_job(client, shot_id="EP01-S002")
        response = client.get(f"/api/v1/jobs/{created['job_id']}")
        assert response.status_code == 200
        assert response.json() == created


def test_list_jobs_and_filters() -> None:
    with TestClient(app) as client:
        job_a = _create_sample_job(client, shot_id="EP01-S001")
        job_b = _create_sample_job(client, shot_id="EP01-S002")

        all_jobs = client.get("/api/v1/jobs")
        assert all_jobs.status_code == 200
        ids = {j["job_id"] for j in all_jobs.json()}
        assert job_a["job_id"] in ids
        assert job_b["job_id"] in ids

        filtered = client.get("/api/v1/jobs", params={"shot_id": "EP01-S002", "status": "queued"})
        assert filtered.status_code == 200
        assert all(j["shot_id"] == "EP01-S002" and j["status"] == "queued" for j in filtered.json())


def test_invalid_shot_reference_rejected() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/jobs",
            json={
                "shot_id": "EP99-NONEXISTENT",
                "provider": "comfyui-local",
                "model": "sdxl-base-1.0",
                "prompt": "Test prompt",
            },
        )
        assert response.status_code == 404


def test_api_caller_cannot_forge_execution_states() -> None:
    with TestClient(app) as client:
        job = _create_sample_job(client, shot_id="EP01-S001")
        job_id = job["job_id"]

        for worker_status in ("running", "succeeded", "failed"):
            resp = client.patch(
                f"/api/v1/jobs/{job_id}/status",
                json={"status": worker_status},
            )
            assert resp.status_code == 403

        # Client-initiated cancellation is permitted
        cancelled = client.patch(
            f"/api/v1/jobs/{job_id}/status",
            json={"status": "cancelled"},
        )
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"

        # Cancelled is terminal: cannot transition back to queued or retry
        assert (
            client.patch(
                f"/api/v1/jobs/{job_id}/status",
                json={"status": "queued"},
            ).status_code
            == 409
        )
        assert client.post(f"/api/v1/jobs/{job_id}/retry").status_code == 409


def test_invalid_job_status_transitions() -> None:
    with TestClient(app) as client:
        job = _create_sample_job(client, shot_id="EP01-S001")
        job_id = job["job_id"]

        # Cannot skip directly from queued to succeeded even as trusted worker
        with pytest.raises(jobs.InvalidJobTransitionError):
            jobs.update_job_status(job_id, "succeeded", trusted_worker=True)

        # Cannot retry a queued job via API
        r2 = client.post(f"/api/v1/jobs/{job_id}/retry")
        assert r2.status_code == 409

        # Complete job via trusted worker service: queued -> running -> succeeded
        jobs.update_job_status(job_id, "running", trusted_worker=True)
        done = jobs.update_job_status(
            job_id,
            "succeeded",
            output_path="outputs/ep01_s001.png",
            trusted_worker=True,
        )
        assert done["output_path"] == "outputs/ep01_s001.png"

        # Terminal succeeded state cannot transition back to queued
        r3 = client.patch(f"/api/v1/jobs/{job_id}/status", json={"status": "queued"})
        assert r3.status_code == 409


def test_successful_retry_of_failed_job_preserves_error() -> None:
    with TestClient(app) as client:
        job = _create_sample_job(client, shot_id="EP01-S001", max_attempts=3)
        job_id = job["job_id"]

        running = jobs.update_job_status(job_id, "running", trusted_worker=True)
        assert running["attempt_count"] == 1

        failed = jobs.update_job_status(
            job_id,
            "failed",
            error_message="VRAM allocation failed",
            trusted_worker=True,
        )
        assert failed["status"] == "failed"
        assert failed["error_message"] == "VRAM allocation failed"

        retried = client.post(f"/api/v1/jobs/{job_id}/retry")
        assert retried.status_code == 200
        body = retried.json()
        assert body["status"] == "queued"
        assert body["attempt_count"] == 1
        assert body["error_message"] == "VRAM allocation failed"


def test_retry_limit_enforcement() -> None:
    with TestClient(app) as client:
        job = _create_sample_job(client, shot_id="EP01-S001", max_attempts=2)
        job_id = job["job_id"]

        # Attempt 1 fails -> retry succeeds
        jobs.update_job_status(job_id, "running", trusted_worker=True)
        jobs.update_job_status(
            job_id,
            "failed",
            error_message="Attempt 1 error",
            trusted_worker=True,
        )
        assert client.post(f"/api/v1/jobs/{job_id}/retry").status_code == 200

        # Attempt 2 fails -> attempt_count == max_attempts (2) -> retry rejected
        running2 = jobs.update_job_status(job_id, "running", trusted_worker=True)
        assert running2["attempt_count"] == 2
        jobs.update_job_status(
            job_id,
            "failed",
            error_message="Attempt 2 error",
            trusted_worker=True,
        )
        rejected = client.post(f"/api/v1/jobs/{job_id}/retry")
        assert rejected.status_code == 409


def test_sqlite_foreign_keys_enforced_at_database_level() -> None:
    with db_session() as conn:
        fk_enabled = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        assert fk_enabled == 1

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO generation_jobs (
                    job_id, shot_id, provider, model, prompt
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    "EP99-MISSING-SHOT",
                    "comfyui-local",
                    "sdxl-base-1.0",
                    "Should fail FK constraint",
                ),
            )


def test_job_persistence_across_reconnection() -> None:
    with TestClient(app) as client1:
        created = _create_sample_job(client1, shot_id="EP01-S001")
        job_id = created["job_id"]

    # Verify directly via a fresh SQLite connection
    with db_session() as conn:
        row = conn.execute(
            "SELECT job_id, status, parameters FROM generation_jobs WHERE job_id = ?",
            (job_id,),
        ).fetchone()
        assert row is not None
        assert row["status"] == "queued"

    # Verify via a brand-new TestClient lifecycle
    with TestClient(app) as client2:
        fetched = client2.get(f"/api/v1/jobs/{job_id}")
        assert fetched.status_code == 200
        assert fetched.json()["job_id"] == job_id
        assert fetched.json()["parameters"] == {"steps": 30, "cfg_scale": 7.5, "seed": 42}


def test_missing_job_handling() -> None:
    missing_id = str(uuid.uuid4())
    with TestClient(app) as client:
        assert client.get(f"/api/v1/jobs/{missing_id}").status_code == 404
        assert (
            client.patch(f"/api/v1/jobs/{missing_id}/status", json={"status": "cancelled"}).status_code
            == 404
        )
        assert client.post(f"/api/v1/jobs/{missing_id}/retry").status_code == 404
