import argparse
import threading
import uuid
from typing import Any
from app.core.database import initialize_database
from app.providers.registry import ProviderRegistry, build_default_registry
from app.services import jobs
from app.workers.exceptions import JobClaimError
from app.workers.executor import execute_claimed_job


class GenerationWorker:
    """Controlled worker that claims queued jobs and executes them via providers."""

    def __init__(
        self,
        *,
        worker_id: str | None = None,
        registry: ProviderRegistry | None = None,
        lease_timeout_seconds: int = 300,
        heartbeat_interval_seconds: float = 60.0,
    ) -> None:
        if lease_timeout_seconds <= 0:
            raise ValueError("lease_timeout_seconds must be positive.")
        if (
            heartbeat_interval_seconds <= 0
            or heartbeat_interval_seconds >= lease_timeout_seconds
        ):
            raise ValueError(
                "heartbeat_interval_seconds must be > 0 and strictly less than lease_timeout_seconds."
            )
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        self.registry = registry or build_default_registry()
        self.lease_timeout_seconds = lease_timeout_seconds
        self.heartbeat_interval_seconds = heartbeat_interval_seconds

    def recover_stale_jobs(self) -> list[dict[str, Any]]:
        """Mark interrupted running jobs whose lease expired as failed."""
        return jobs.recover_stale_running_jobs(
            lease_timeout_seconds=self.lease_timeout_seconds
        )

    def run_once(self, *, recover_stale: bool = False) -> dict[str, Any] | None:
        """Claim and execute at most one eligible queued job."""
        if recover_stale:
            self.recover_stale_jobs()

        claimed = jobs.claim_next_queued_job(
            self.worker_id, lease_timeout_seconds=self.lease_timeout_seconds
        )
        if claimed is None:
            return None
        return execute_claimed_job(
            claimed,
            self.registry,
            lease_timeout_seconds=self.lease_timeout_seconds,
            heartbeat_interval_seconds=self.heartbeat_interval_seconds,
        )

    def run_job(self, job_id: str) -> dict[str, Any]:
        """Atomically claim and execute a specific queued job."""
        claimed = jobs.claim_job(
            job_id, self.worker_id, lease_timeout_seconds=self.lease_timeout_seconds
        )
        if claimed is None:
            raise JobClaimError(
                f"Job '{job_id}' could not be claimed (missing, not queued, or retry limit reached)."
            )
        return execute_claimed_job(
            claimed,
            self.registry,
            lease_timeout_seconds=self.lease_timeout_seconds,
            heartbeat_interval_seconds=self.heartbeat_interval_seconds,
        )

    def run_batch(
        self, limit: int = 10, *, recover_stale: bool = True
    ) -> list[dict[str, Any]]:
        """Execute up to `limit` eligible queued jobs."""
        if limit < 1:
            raise ValueError("limit must be at least 1.")

        if recover_stale:
            self.recover_stale_jobs()

        results: list[dict[str, Any]] = []
        for _ in range(limit):
            outcome = self.run_once(recover_stale=False)
            if outcome is None:
                break
            results.append(outcome)
        return results

    def run_forever(
        self,
        *,
        poll_interval_seconds: float = 2.0,
        stop_event: threading.Event | None = None,
        max_iterations: int | None = None,
    ) -> None:
        """Poll for queued jobs at a fixed interval until stopped."""
        if poll_interval_seconds <= 0:
            raise ValueError("poll_interval_seconds must be greater than 0.")

        signal = stop_event or threading.Event()
        iterations = 0
        while not signal.is_set():
            self.recover_stale_jobs()
            while not signal.is_set():
                outcome = self.run_once(recover_stale=False)
                if outcome is None:
                    break

            iterations += 1
            if max_iterations is not None and iterations >= max_iterations:
                break
            signal.wait(timeout=poll_interval_seconds)


def main() -> None:
    parser = argparse.ArgumentParser(description="YUCI persistent generation worker.")
    parser.add_argument("--worker-id", default=None, help="Optional worker identifier.")
    parser.add_argument(
        "--once", action="store_true", help="Execute at most one queued job and exit."
    )
    parser.add_argument(
        "--batch",
        type=int,
        default=None,
        help="Execute up to N queued jobs and exit.",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=2.0,
        help="Polling interval in seconds for continuous mode.",
    )
    parser.add_argument(
        "--lease-timeout",
        type=int,
        default=300,
        help="Seconds before a running job lease is considered expired.",
    )
    parser.add_argument(
        "--heartbeat-interval",
        type=float,
        default=60.0,
        help="Seconds between lease heartbeat renewals during execution.",
    )
    args = parser.parse_args()

    initialize_database()
    worker = GenerationWorker(
        worker_id=args.worker_id,
        lease_timeout_seconds=args.lease_timeout,
        heartbeat_interval_seconds=args.heartbeat_interval,
    )

    if args.once:
        result = worker.run_once(recover_stale=True)
        print(f"Processed 1 job: {result['job_id']} ({result['status']})" if result else "No queued jobs.")
        return

    if args.batch is not None:
        results = worker.run_batch(limit=args.batch, recover_stale=True)
        print(f"Processed {len(results)} job(s).")
        return

    print(f"Starting YUCI worker '{worker.worker_id}' (poll={args.poll_interval}s). Press Ctrl+C to stop.")
    try:
        worker.run_forever(poll_interval_seconds=args.poll_interval)
    except KeyboardInterrupt:
        print("Worker stopped.")


if __name__ == "__main__":
    main()
