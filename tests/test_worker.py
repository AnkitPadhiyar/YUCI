import os
import sqlite3
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TEST_DB = Path(__file__).parent / "test_production.sqlite3"
os.environ.setdefault("ITV_DB_PATH", str(TEST_DB))

import pytest
from fastapi.testclient import TestClient
from app.core.database import _migrate_generation_jobs, db_session
from app.init_db import seed
from app.main import app
from app.providers import (
    GenerationProvider,
    GenerationRequest,
    GenerationResult,
    MockProvider,
    OllamaProvider,
    ProviderAvailability,
    ProviderCapability,
    ProviderExecutionError,
    ProviderInfo,
    ProviderRegistry,
)
from app.services import jobs
from app.services.jobs import StaleClaimError
from app.workers import GenerationWorker, JobClaimError
from app.workers.executor import _LeaseHeartbeat, execute_claimed_job


class _LocalArtifactTestProvider(GenerationProvider):
    """Test-only provider returning a non-simulated artifact path."""

    @property
    def provider_id(self) -> str:
        return "local-test"

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            provider_id=self.provider_id,
            display_name="Local Test Provider",
            capabilities=[ProviderCapability.IMAGE],
            description="Deterministic test provider with artifact output.",
        )

    def check_availability(self) -> ProviderAvailability:
        return ProviderAvailability(available=True, configured=True, reason="Ready")

    def generate(self, request: GenerationRequest) -> GenerationResult:
        return GenerationResult(
            provider_id=self.provider_id,
            model=request.model,
            capability=request.capability,
            status="succeeded",
            output_path=f"outputs/{request.shot_id}.png",
            metadata={"frames": 1, "simulated": False},
            simulated=False,
        )


def setup_module() -> None:
    if TEST_DB.exists():
        TEST_DB.unlink()
    seed()


def teardown_module() -> None:
    if TEST_DB.exists():
        TEST_DB.unlink()


def _build_test_registry() -> ProviderRegistry:
    registry = ProviderRegistry()
    registry.register(MockProvider())
    registry.register(OllamaProvider())
    registry.register(_LocalArtifactTestProvider())
    return registry


def test_worker_executes_mock_job_and_marks_simulated() -> None:
    created = jobs.create_job(
        shot_id="EP01-S001",
        provider="mock",
        model="mock-sdxl",
        prompt="Mumbai skyline at monsoon dusk",
        parameters={"capability": "image", "steps": 20},
    )
    worker = GenerationWorker(worker_id="worker-mock-1", registry=_build_test_registry())
    result = worker.run_job(created["job_id"])

    assert result["status"] == "succeeded"
    assert result["attempt_count"] == 1
    assert result["worker_id"] == "worker-mock-1"
    assert result["claimed_at"] is not None
    assert result["completed_at"] is not None
    assert result["is_simulated"] is True
    assert result["output_path"] is None
    assert result["result_metadata"]["simulated"] is True


def test_worker_persists_non_simulated_output_path() -> None:
    created = jobs.create_job(
        shot_id="EP01-S001",
        provider="local-test",
        model="test-v1",
        prompt="Render frame",
        parameters={"capability": "image"},
    )
    worker = GenerationWorker(worker_id="worker-local", registry=_build_test_registry())
    result = worker.run_job(created["job_id"])

    assert result["status"] == "succeeded"
    assert result["is_simulated"] is False
    assert result["output_path"] == "outputs/EP01-S001.png"
    assert result["result_metadata"]["frames"] == 1


def test_claim_atomicity_and_non_queued_rejection() -> None:
    created = jobs.create_job(
        shot_id="EP01-S002",
        provider="mock",
        model="mock-sdxl",
        prompt="Test claim atomicity",
    )
    job_id = created["job_id"]

    first_claim = jobs.claim_job(job_id, "worker-a")
    assert first_claim is not None
    assert first_claim["status"] == "running"
    assert first_claim["attempt_count"] == 1
    assert first_claim["worker_id"] == "worker-a"

    # Second claim on running job must fail without modifying job state
    second_claim = jobs.claim_job(job_id, "worker-b")
    assert second_claim is None

    current = jobs.get_job(job_id)
    assert current is not None
    assert current["status"] == "running"
    assert current["attempt_count"] == 1
    assert current["worker_id"] == "worker-a"

    # Complete job and verify it cannot be claimed again
    jobs.complete_job(
        job_id,
        claim_token=first_claim["claim_token"],
        output_path=None,
        result_metadata={"simulated": True},
        is_simulated=True,
    )
    assert jobs.claim_job(job_id, "worker-c") is None
    with pytest.raises(JobClaimError):
        GenerationWorker(registry=_build_test_registry()).run_job(job_id)


def test_concurrent_claim_attempts_allow_only_one_winner() -> None:
    created = jobs.create_job(
        shot_id="EP01-S001",
        provider="mock",
        model="mock-sdxl",
        prompt="Concurrent claim race",
    )
    job_id = created["job_id"]
    num_workers = 6
    barrier = threading.Barrier(num_workers)

    def attempt_claim(idx: int) -> dict | None:
        barrier.wait(timeout=5.0)
        return jobs.claim_job(job_id, f"concurrent-worker-{idx}")

    with ThreadPoolExecutor(max_workers=num_workers) as pool:
        outcomes = list(pool.map(attempt_claim, range(num_workers)))

    winners = [o for o in outcomes if o is not None]
    assert len(winners) == 1
    assert winners[0]["attempt_count"] == 1
    assert winners[0]["status"] == "running"


def test_worker_handles_invalid_provider() -> None:
    created = jobs.create_job(
        shot_id="EP01-S001",
        provider="nonexistent-provider",
        model="unknown",
        prompt="Test invalid provider",
    )
    worker = GenerationWorker(registry=_build_test_registry())
    failed = worker.run_job(created["job_id"])

    assert failed["status"] == "failed"
    assert failed["attempt_count"] == 1
    assert failed["completed_at"] is not None
    assert "not registered" in (failed["error_message"] or "").lower()


def test_worker_handles_unsupported_capability_and_malformed_capability() -> None:
    unsupported = jobs.create_job(
        shot_id="EP01-S001",
        provider="ollama",
        model="llama3.1",
        prompt="Cannot generate video",
        parameters={"capability": "video"},
    )
    malformed = jobs.create_job(
        shot_id="EP01-S001",
        provider="mock",
        model="mock-v1",
        prompt="Unknown capability",
        parameters={"capability": "hologram"},
    )
    worker = GenerationWorker(registry=_build_test_registry())

    r1 = worker.run_job(unsupported["job_id"])
    assert r1["status"] == "failed"
    assert "does not support capability" in (r1["error_message"] or "").lower()

    r2 = worker.run_job(malformed["job_id"])
    assert r2["status"] == "failed"
    assert "hologram" in (r2["error_message"] or "").lower()


def test_worker_execution_failure_retry_and_max_attempts() -> None:
    created = jobs.create_job(
        shot_id="EP01-S001",
        provider="mock",
        model="mock-v1",
        prompt="Simulated failure",
        parameters={"capability": "text", "simulate_failure": True, "failure_message": "GPU OOM"},
        max_attempts=2,
    )
    job_id = created["job_id"]
    worker = GenerationWorker(registry=_build_test_registry())

    # Attempt 1 fails
    attempt1 = worker.run_job(job_id)
    assert attempt1["status"] == "failed"
    assert attempt1["attempt_count"] == 1
    assert attempt1["error_message"] == "GPU OOM"

    # Retry via API succeeds and preserves historical error_message
    with TestClient(app) as client:
        retried = client.post(f"/api/v1/jobs/{job_id}/retry")
        assert retried.status_code == 200
        assert retried.json()["status"] == "queued"
        assert retried.json()["error_message"] == "GPU OOM"

        # Attempt 2 fails -> max_attempts (2) reached
        attempt2 = worker.run_job(job_id)
        assert attempt2["status"] == "failed"
        assert attempt2["attempt_count"] == 2

        # Further retry rejected with 409
        rejected = client.post(f"/api/v1/jobs/{job_id}/retry")
        assert rejected.status_code == 409


def test_interrupted_running_job_lease_recovery() -> None:
    stale_job = jobs.create_job(
        shot_id="EP01-S001",
        provider="mock",
        model="mock-v1",
        prompt="Interrupted job",
    )
    fresh_job = jobs.create_job(
        shot_id="EP01-S002",
        provider="mock",
        model="mock-v1",
        prompt="Active job",
    )

    jobs.claim_job(stale_job["job_id"], "crashed-worker")
    jobs.claim_job(fresh_job["job_id"], "healthy-worker")

    # Backdate lease_expires_at on stale_job to simulate a crashed worker beyond lease timeout
    with db_session() as conn:
        conn.execute(
            "UPDATE generation_jobs SET lease_expires_at = datetime('now', '-60 seconds') WHERE job_id = ?",
            (stale_job["job_id"],),
        )

    worker = GenerationWorker(
        registry=_build_test_registry(), lease_timeout_seconds=300
    )
    recovered = worker.recover_stale_jobs()

    assert [j["job_id"] for j in recovered] == [stale_job["job_id"]]
    stale_after = jobs.get_job(stale_job["job_id"])
    fresh_after = jobs.get_job(fresh_job["job_id"])
    assert stale_after is not None and stale_after["status"] == "failed"
    assert "lease expired" in (stale_after["error_message"] or "").lower()
    assert fresh_after is not None and fresh_after["status"] == "running"


def test_worker_run_batch_limits_processed_jobs() -> None:
    # Ensure queue is drained first
    worker = GenerationWorker(registry=_build_test_registry())
    while worker.run_once() is not None:
        pass

    j1 = jobs.create_job("EP01-S001", "mock", "mock-v1", "Batch 1")
    j2 = jobs.create_job("EP01-S001", "mock", "mock-v1", "Batch 2")
    j3 = jobs.create_job("EP01-S001", "mock", "mock-v1", "Batch 3")

    batch = worker.run_batch(limit=2, recover_stale=False)
    assert len(batch) == 2
    assert {j["job_id"] for j in batch} == {j1["job_id"], j2["job_id"]}

    remaining = jobs.get_job(j3["job_id"])
    assert remaining is not None and remaining["status"] == "queued"

    # Drain remaining
    last = worker.run_once()
    assert last is not None and last["job_id"] == j3["job_id"]


def test_public_api_cannot_bypass_worker_only_states() -> None:
    created = jobs.create_job("EP01-S001", "mock", "mock-v1", "Security boundary")
    job_id = created["job_id"]

    with TestClient(app) as client:
        for forbidden_status in ("running", "succeeded", "failed"):
            resp = client.patch(
                f"/api/v1/jobs/{job_id}/status",
                json={"status": forbidden_status, "trusted_worker": True},
            )
            assert resp.status_code == 403


def test_safe_migration_upgrades_legacy_generation_jobs_table() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE generation_jobs (
            job_id TEXT PRIMARY KEY,
            shot_id TEXT NOT NULL,
            provider TEXT NOT NULL,
            model TEXT NOT NULL,
            prompt TEXT NOT NULL,
            parameters TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'queued',
            attempt_count INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 3,
            error_message TEXT,
            output_path TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        "INSERT INTO generation_jobs (job_id, shot_id, provider, model, prompt) VALUES (?, ?, ?, ?, ?)",
        (str(uuid.uuid4()), "EP01-S001", "mock", "mock-v1", "Legacy row"),
    )

    _migrate_generation_jobs(conn)
    columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(generation_jobs)").fetchall()
    }
    assert {
        "result_metadata",
        "is_simulated",
        "worker_id",
        "claim_token",
        "claimed_at",
        "lease_expires_at",
        "completed_at",
    }.issubset(columns)
    row = conn.execute("SELECT prompt, is_simulated FROM generation_jobs").fetchone()
    assert row["prompt"] == "Legacy row"
    assert row["is_simulated"] == 0
    conn.close()


def test_worker_heartbeat_configuration_validation() -> None:
    with pytest.raises(ValueError, match="lease_timeout_seconds"):
        GenerationWorker(lease_timeout_seconds=0, heartbeat_interval_seconds=0.5)
    with pytest.raises(ValueError, match="heartbeat_interval_seconds"):
        GenerationWorker(lease_timeout_seconds=5, heartbeat_interval_seconds=5)
    with pytest.raises(ValueError, match="heartbeat_interval_seconds"):
        GenerationWorker(lease_timeout_seconds=5, heartbeat_interval_seconds=0)


def test_active_long_running_job_survives_stale_recovery_via_heartbeat() -> None:
    started = threading.Event()
    release = threading.Event()

    class _ControlledSlowProvider(GenerationProvider):
        @property
        def provider_id(self) -> str:
            return "slow-test"

        def info(self) -> ProviderInfo:
            return ProviderInfo(
                provider_id=self.provider_id,
                display_name="Slow Test",
                capabilities=[ProviderCapability.IMAGE],
            )

        def check_availability(self) -> ProviderAvailability:
            return ProviderAvailability(available=True, configured=True)

        def generate(self, request: GenerationRequest) -> GenerationResult:
            started.set()
            assert release.wait(timeout=5.0)
            return GenerationResult(
                provider_id=self.provider_id,
                model=request.model,
                capability=request.capability,
                status="succeeded",
                output_path="outputs/slow.png",
                simulated=False,
            )

    registry = ProviderRegistry()
    registry.register(_ControlledSlowProvider())

    created = jobs.create_job("EP01-S001", "slow-test", "slow-v1", "Long job")
    job_id = created["job_id"]

    # Claim with a 10s lease and fast 0.05s heartbeat
    worker = GenerationWorker(
        worker_id="active-worker",
        registry=registry,
        lease_timeout_seconds=10,
        heartbeat_interval_seconds=0.05,
    )
    outcome_holder: list[dict] = []

    def run_worker() -> None:
        outcome_holder.append(worker.run_job(job_id))

    t = threading.Thread(target=run_worker)
    t.start()
    try:
        assert started.wait(timeout=2.0)

        # Shorten lease_expires_at to +2s, then wait for heartbeat to renew it back to +10s
        with db_session() as conn:
            conn.execute(
                "UPDATE generation_jobs SET lease_expires_at = datetime('now', '+2 seconds') WHERE job_id = ?",
                (job_id,),
            )
        shortened = jobs.get_job(job_id)
        assert shortened is not None

        threading.Event().wait(0.2)

        other_worker = GenerationWorker(
            worker_id="recovery-worker",
            registry=registry,
            lease_timeout_seconds=10,
            heartbeat_interval_seconds=0.05,
        )
        recovered = other_worker.recover_stale_jobs()
        assert job_id not in {j["job_id"] for j in recovered}

        current = jobs.get_job(job_id)
        assert current is not None and current["status"] == "running"
        assert current["lease_expires_at"] > shortened["lease_expires_at"]
    finally:
        release.set()
        t.join(timeout=5.0)

    assert len(outcome_holder) == 1
    assert outcome_holder[0]["status"] == "succeeded"
    assert outcome_holder[0]["output_path"] == "outputs/slow.png"


def test_heartbeat_renewal_and_stale_token_rejection() -> None:
    created = jobs.create_job("EP01-S001", "mock", "mock-v1", "Lease test")
    job_id = created["job_id"]

    claim1 = jobs.claim_job(job_id, "worker-1", lease_timeout_seconds=10)
    assert claim1 is not None
    token1 = claim1["claim_token"]
    assert token1 is not None

    # Set lease_expires_at to a near-future time (unexpired) and renew with valid token1
    with db_session() as conn:
        conn.execute(
            "UPDATE generation_jobs SET lease_expires_at = datetime('now', '+5 seconds') WHERE job_id = ?",
            (job_id,),
        )
    before_renew = jobs.get_job(job_id)
    assert before_renew is not None

    assert jobs.renew_job_lease(job_id, claim_token=token1, lease_timeout_seconds=120) is True
    renewed = jobs.get_job(job_id)
    assert renewed is not None
    assert renewed["lease_expires_at"] > before_renew["lease_expires_at"]

    # Wrong token is rejected
    assert jobs.renew_job_lease(job_id, claim_token="wrong-token", lease_timeout_seconds=120) is False


def test_expired_claim_cannot_renew_complete_or_fail_before_recovery() -> None:
    created = jobs.create_job("EP01-S001", "mock", "mock-v1", "Strict expiry test")
    job_id = created["job_id"]
    claim = jobs.claim_job(job_id, "worker-1", lease_timeout_seconds=10)
    assert claim is not None
    token = claim["claim_token"]

    # Expire lease without running recover_stale_running_jobs()
    with db_session() as conn:
        conn.execute(
            "UPDATE generation_jobs SET lease_expires_at = datetime('now', '-5 seconds') WHERE job_id = ?",
            (job_id,),
        )

    assert jobs.renew_job_lease(job_id, claim_token=token, lease_timeout_seconds=60) is False
    with pytest.raises(StaleClaimError):
        jobs.complete_job(
            job_id,
            claim_token=token,
            output_path="outputs/late.png",
            result_metadata={},
            is_simulated=False,
        )
    with pytest.raises(StaleClaimError):
        jobs.fail_job(job_id, claim_token=token, error_message="Late failure")

    # Job remains running until explicit stale recovery runs
    still_running = jobs.get_job(job_id)
    assert still_running is not None and still_running["status"] == "running"


def test_recovery_and_renewal_race_cannot_resurrect_expired_claim() -> None:
    created = jobs.create_job("EP01-S001", "mock", "mock-v1", "Recovery vs renewal race")
    job_id = created["job_id"]
    claim = jobs.claim_job(job_id, "worker-1", lease_timeout_seconds=10)
    assert claim is not None
    token = claim["claim_token"]

    with db_session() as conn:
        conn.execute(
            "UPDATE generation_jobs SET lease_expires_at = datetime('now', '-5 seconds') WHERE job_id = ?",
            (job_id,),
        )

    barrier = threading.Barrier(2)

    def run_recovery() -> list[dict]:
        barrier.wait(timeout=5.0)
        return jobs.recover_stale_running_jobs(lease_timeout_seconds=10)

    def run_renew() -> bool:
        barrier.wait(timeout=5.0)
        return jobs.renew_job_lease(job_id, claim_token=token, lease_timeout_seconds=120)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_rec = pool.submit(run_recovery)
        f_ren = pool.submit(run_renew)
        recovered = f_rec.result(timeout=5.0)
        renewed = f_ren.result(timeout=5.0)

    assert renewed is False
    assert job_id in {j["job_id"] for j in recovered}
    final = jobs.get_job(job_id)
    assert final is not None and final["status"] == "failed"


def test_fencing_prevents_old_worker_from_completing_failing_or_renewing_new_attempt() -> None:
    created = jobs.create_job("EP01-S001", "mock", "mock-v1", "Fencing test", max_attempts=3)
    job_id = created["job_id"]

    # Attempt 1 claimed by worker-1, then lease expires and is recovered
    claim1 = jobs.claim_job(job_id, "worker-1", lease_timeout_seconds=10)
    assert claim1 is not None
    old_token = claim1["claim_token"]

    with db_session() as conn:
        conn.execute(
            "UPDATE generation_jobs SET lease_expires_at = datetime('now', '-30 seconds') WHERE job_id = ?",
            (job_id,),
        )
    recovered = jobs.recover_stale_running_jobs(lease_timeout_seconds=10)
    assert [j["job_id"] for j in recovered] == [job_id]

    # Retry and reclaim as attempt 2 (even with same worker_id, token must differ)
    jobs.retry_job(job_id)
    claim2 = jobs.claim_job(job_id, "worker-1", lease_timeout_seconds=60)
    assert claim2 is not None
    new_token = claim2["claim_token"]
    assert new_token != old_token
    assert claim2["attempt_count"] == 2

    # Old worker cannot renew, complete, or fail attempt 2
    assert jobs.renew_job_lease(job_id, claim_token=old_token, lease_timeout_seconds=120) is False
    with pytest.raises(StaleClaimError):
        jobs.complete_job(
            job_id,
            claim_token=old_token,
            output_path="outputs/stale.png",
            result_metadata={},
            is_simulated=False,
        )
    with pytest.raises(StaleClaimError):
        jobs.fail_job(job_id, claim_token=old_token, error_message="Stale worker error")

    # Attempt 2 remains running and can be completed with new_token
    after = jobs.get_job(job_id)
    assert after is not None and after["status"] == "running" and after["attempt_count"] == 2
    completed = jobs.complete_job(
        job_id,
        claim_token=new_token,
        output_path=None,
        result_metadata={"simulated": True},
        is_simulated=True,
    )
    assert completed["status"] == "succeeded"


def test_heartbeat_thread_stops_after_completion_and_failure() -> None:
    def active_heartbeat_threads() -> list[threading.Thread]:
        return [t for t in threading.enumerate() if t.name.startswith("heartbeat-") and t.is_alive()]

    worker = GenerationWorker(
        registry=_build_test_registry(),
        lease_timeout_seconds=10,
        heartbeat_interval_seconds=0.05,
    )

    ok_job = jobs.create_job("EP01-S001", "mock", "mock-v1", "Success heartbeat cleanup")
    assert worker.run_job(ok_job["job_id"])["status"] == "succeeded"
    assert active_heartbeat_threads() == []

    fail_job = jobs.create_job(
        "EP01-S001",
        "mock",
        "mock-v1",
        "Fail heartbeat cleanup",
        parameters={"simulate_failure": True},
    )
    assert worker.run_job(fail_job["job_id"])["status"] == "failed"
    assert active_heartbeat_threads() == []


def test_provider_errors_are_sanitized_before_persistence() -> None:
    class _LeakySecretProvider(GenerationProvider):
        @property
        def provider_id(self) -> str:
            return "leaky-test"

        def info(self) -> ProviderInfo:
            return ProviderInfo(
                provider_id=self.provider_id,
                display_name="Leaky Test",
                capabilities=[ProviderCapability.IMAGE],
            )

        def check_availability(self) -> ProviderAvailability:
            return ProviderAvailability(available=True, configured=True)

        def generate(self, request: GenerationRequest) -> GenerationResult:
            raise ProviderExecutionError(
                "Call to https://user:supersecret@api.example.com/v1 failed; "
                "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.secret; "
                "api_key=sk-1234567890abcdef token='my-secret-token'"
            )

    registry = ProviderRegistry()
    registry.register(_LeakySecretProvider())
    created = jobs.create_job("EP01-S001", "leaky-test", "v1", "Test secret redaction")
    failed = GenerationWorker(registry=registry).run_job(created["job_id"])

    assert failed["status"] == "failed"
    msg = failed["error_message"] or ""
    assert "supersecret" not in msg
    assert "eyJhbGciOiJIUzI1NiJ9" not in msg
    assert "sk-1234567890abcdef" not in msg
    assert "my-secret-token" not in msg
    assert "https://***:***@" in msg
    assert "[REDACTED]" in msg


def test_result_validation_rejects_invalid_simulated_and_real_outputs() -> None:
    class _BadSimulatedPathProvider(GenerationProvider):
        @property
        def provider_id(self) -> str:
            return "bad-sim"

        def info(self) -> ProviderInfo:
            return ProviderInfo(
                provider_id=self.provider_id,
                display_name="Bad Sim",
                capabilities=[ProviderCapability.IMAGE],
            )

        def check_availability(self) -> ProviderAvailability:
            return ProviderAvailability(available=True, configured=True)

        def generate(self, request: GenerationRequest) -> GenerationResult:
            return GenerationResult(
                provider_id=self.provider_id,
                model=request.model,
                capability=request.capability,
                status="simulated",
                output_path="outputs/fabricated.png",
                simulated=True,
            )

    class _MissingRealPathProvider(GenerationProvider):
        @property
        def provider_id(self) -> str:
            return "missing-path"

        def info(self) -> ProviderInfo:
            return ProviderInfo(
                provider_id=self.provider_id,
                display_name="Missing Path",
                capabilities=[ProviderCapability.IMAGE],
            )

        def check_availability(self) -> ProviderAvailability:
            return ProviderAvailability(available=True, configured=True)

        def generate(self, request: GenerationRequest) -> GenerationResult:
            return GenerationResult(
                provider_id=self.provider_id,
                model=request.model,
                capability=request.capability,
                status="succeeded",
                output_path=None,
                simulated=False,
            )

    registry = ProviderRegistry()
    registry.register(_BadSimulatedPathProvider())
    registry.register(_MissingRealPathProvider())
    worker = GenerationWorker(registry=registry)

    j1 = jobs.create_job("EP01-S001", "bad-sim", "v1", "Bad sim path")
    r1 = worker.run_job(j1["job_id"])
    assert r1["status"] == "failed"
    assert r1["output_path"] is None

    j2 = jobs.create_job("EP01-S001", "missing-path", "v1", "Missing real path")
    r2 = worker.run_job(j2["job_id"])
    assert r2["status"] == "failed"


def test_heartbeat_database_failure_is_observable(monkeypatch: pytest.MonkeyPatch) -> None:
    created = jobs.create_job("EP01-S001", "mock", "mock-v1", "Heartbeat DB failure")
    claim = jobs.claim_job(created["job_id"], "worker-db-fail", lease_timeout_seconds=10)
    assert claim is not None

    def broken_renew(*args, **kwargs) -> bool:
        raise sqlite3.OperationalError("simulated database I/O error")

    monkeypatch.setattr(jobs, "renew_job_lease", broken_renew)

    with _LeaseHeartbeat(
        created["job_id"],
        claim["claim_token"],
        lease_timeout_seconds=10,
        heartbeat_interval_seconds=0.05,
    ) as hb:
        threading.Event().wait(0.15)
        assert hb.is_healthy is False
        assert isinstance(hb.error, sqlite3.OperationalError)
        with pytest.raises(Exception, match="Heartbeat renewal failed"):
            hb.check_health()
    assert hb.is_alive is False


def test_provider_output_not_persisted_when_heartbeat_ownership_lost() -> None:
    class _SlowValidProvider(GenerationProvider):
        @property
        def provider_id(self) -> str:
            return "slow-valid"

        def info(self) -> ProviderInfo:
            return ProviderInfo(
                provider_id=self.provider_id,
                display_name="Slow Valid",
                capabilities=[ProviderCapability.IMAGE],
            )

        def check_availability(self) -> ProviderAvailability:
            return ProviderAvailability(available=True, configured=True)

        def generate(self, request: GenerationRequest) -> GenerationResult:
            # While provider runs, simulate lease expiry + recovery by another worker
            with db_session() as conn:
                conn.execute(
                    "UPDATE generation_jobs SET lease_expires_at = datetime('now', '-5 seconds') WHERE shot_id = ?",
                    (request.shot_id,),
                )
            jobs.recover_stale_running_jobs(lease_timeout_seconds=1)
            threading.Event().wait(0.15)
            return GenerationResult(
                provider_id=self.provider_id,
                model=request.model,
                capability=request.capability,
                status="succeeded",
                output_path="outputs/should_not_persist.png",
                simulated=False,
            )

    registry = ProviderRegistry()
    registry.register(_SlowValidProvider())
    created = jobs.create_job("EP01-S001", "slow-valid", "v1", "Ownership lost")
    claim = jobs.claim_job(created["job_id"], "worker-old", lease_timeout_seconds=10)
    assert claim is not None

    with pytest.raises(StaleClaimError):
        execute_claimed_job(
            claim,
            registry,
            lease_timeout_seconds=10,
            heartbeat_interval_seconds=0.05,
        )

    persisted = jobs.get_job(created["job_id"])
    assert persisted is not None
    assert persisted["status"] == "failed"
    assert persisted["output_path"] is None


def test_heartbeat_remains_active_during_result_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.workers.executor as executor_mod

    observed_alive_during_validation: list[bool] = []
    original_validate = executor_mod._validate_result

    def spy_validate(result: GenerationResult) -> None:
        hb_threads = [
            t for t in threading.enumerate() if t.name.startswith("heartbeat-") and t.is_alive()
        ]
        observed_alive_during_validation.append(len(hb_threads) == 1)
        original_validate(result)

    monkeypatch.setattr(executor_mod, "_validate_result", spy_validate)

    created = jobs.create_job("EP01-S001", "mock", "mock-v1", "Active during validation")
    worker = GenerationWorker(
        registry=_build_test_registry(),
        lease_timeout_seconds=10,
        heartbeat_interval_seconds=0.05,
    )
    result = worker.run_job(created["job_id"])
    assert result["status"] == "succeeded"
    assert observed_alive_during_validation == [True]
    assert [
        t for t in threading.enumerate() if t.name.startswith("heartbeat-") and t.is_alive()
    ] == []


def test_heartbeat_terminates_after_unexpected_exception() -> None:
    class _CrashingProvider(GenerationProvider):
        @property
        def provider_id(self) -> str:
            return "crashing"

        def info(self) -> ProviderInfo:
            return ProviderInfo(
                provider_id=self.provider_id,
                display_name="Crashing",
                capabilities=[ProviderCapability.IMAGE],
            )

        def check_availability(self) -> ProviderAvailability:
            return ProviderAvailability(available=True, configured=True)

        def generate(self, request: GenerationRequest) -> GenerationResult:
            raise RuntimeError("Unexpected provider crash")

    registry = ProviderRegistry()
    registry.register(_CrashingProvider())
    created = jobs.create_job("EP01-S001", "crashing", "v1", "Unexpected exception")
    worker = GenerationWorker(
        registry=registry,
        lease_timeout_seconds=10,
        heartbeat_interval_seconds=0.05,
    )
    failed = worker.run_job(created["job_id"])

    assert failed["status"] == "failed"
    assert "Unexpected provider crash" in (failed["error_message"] or "")
    assert [
        t for t in threading.enumerate() if t.name.startswith("heartbeat-") and t.is_alive()
    ] == []
