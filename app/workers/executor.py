import json
import threading
from typing import Any
from app.providers.base import (
    GenerationRequest,
    GenerationResult,
    ProviderCapability,
    ProviderError,
    UnsupportedCapabilityError,
)
from app.providers.registry import ProviderRegistry
from app.services import jobs
from app.services.jobs import StaleClaimError
from app.workers.exceptions import InvalidJobPayloadError, JobExecutionError


def _parse_capability(parameters: Any) -> ProviderCapability:
    if not isinstance(parameters, dict):
        raise InvalidJobPayloadError("Persisted job parameters must be a JSON object.")

    raw_capability = parameters.get("capability", ProviderCapability.IMAGE.value)
    if not isinstance(raw_capability, str):
        raise InvalidJobPayloadError("Job parameter 'capability' must be a string.")

    try:
        return ProviderCapability(raw_capability)
    except ValueError as exc:
        raise InvalidJobPayloadError(
            f"Unsupported or unknown capability '{raw_capability}'."
        ) from exc


def _validate_job_fields(job: dict[str, Any]) -> tuple[ProviderCapability, dict[str, Any]]:
    for field_name in ("shot_id", "provider", "model", "prompt"):
        value = job.get(field_name)
        if not isinstance(value, str) or not value.strip():
            raise InvalidJobPayloadError(
                f"Persisted job field '{field_name}' must be a non-empty string."
            )

    parameters = job.get("parameters", {})
    capability = _parse_capability(parameters)
    return capability, parameters


def _validate_result(result: GenerationResult) -> None:
    if not isinstance(result, GenerationResult):
        raise JobExecutionError("Provider returned an invalid result object.")

    try:
        json.dumps(result.metadata)
    except (TypeError, ValueError) as exc:
        raise JobExecutionError(
            "Provider returned non-JSON-serializable result metadata."
        ) from exc

    if result.simulated:
        if result.status != "simulated":
            raise JobExecutionError(
                f"Simulated provider result returned unexpected status '{result.status}'."
            )
        if result.output_path is not None:
            raise JobExecutionError(
                "Simulated provider result must not specify an output_path."
            )
        return

    if result.status != "succeeded":
        raise JobExecutionError(
            f"Provider result status '{result.status}' is not a valid success state."
        )
    if not isinstance(result.output_path, str) or not result.output_path.strip():
        raise JobExecutionError(
            "Non-simulated successful result must include a valid output_path."
        )


class _LeaseHeartbeat:
    """Background daemon thread that renews a claimed job's lease during execution."""

    _JOIN_TIMEOUT_SECONDS = 5.0

    def __init__(
        self,
        job_id: str,
        claim_token: str,
        *,
        lease_timeout_seconds: int,
        heartbeat_interval_seconds: float,
    ) -> None:
        self._job_id = job_id
        self._claim_token = claim_token
        self._lease_timeout_seconds = lease_timeout_seconds
        self._heartbeat_interval_seconds = heartbeat_interval_seconds
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._lease_lost = False
        self._error: BaseException | None = None
        self._thread = threading.Thread(
            target=self._run,
            name=f"heartbeat-{job_id[:8]}",
            daemon=True,
        )

    def _run(self) -> None:
        while not self._stop_event.wait(timeout=self._heartbeat_interval_seconds):
            try:
                renewed = jobs.renew_job_lease(
                    self._job_id,
                    claim_token=self._claim_token,
                    lease_timeout_seconds=self._lease_timeout_seconds,
                )
            except Exception as exc:
                with self._lock:
                    self._error = exc
                self._stop_event.set()
                return
            if not renewed:
                with self._lock:
                    self._lease_lost = True
                self._stop_event.set()
                return

    @property
    def lease_lost(self) -> bool:
        with self._lock:
            return self._lease_lost

    @property
    def error(self) -> BaseException | None:
        with self._lock:
            return self._error

    @property
    def is_healthy(self) -> bool:
        with self._lock:
            return not self._lease_lost and self._error is None

    def check_health(self) -> None:
        with self._lock:
            if self._lease_lost:
                raise StaleClaimError(
                    f"Heartbeat lost lease ownership for job '{self._job_id}'."
                )
            if self._error is not None:
                raise JobExecutionError(
                    f"Heartbeat renewal failed ({self._error.__class__.__name__}): {self._error}"
                )

    def __enter__(self) -> "_LeaseHeartbeat":
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self._stop_event.set()
        self._thread.join(timeout=self._JOIN_TIMEOUT_SECONDS)
        if self._thread.is_alive():
            raise RuntimeError(
                f"Heartbeat thread for job '{self._job_id}' failed to terminate within {self._JOIN_TIMEOUT_SECONDS}s."
            )

    @property
    def is_alive(self) -> bool:
        return self._thread.is_alive()


def execute_claimed_job(
    job: dict[str, Any],
    registry: ProviderRegistry,
    *,
    lease_timeout_seconds: int = 300,
    heartbeat_interval_seconds: float = 60.0,
) -> dict[str, Any]:
    """Execute an already-claimed running job through the provider registry."""
    if lease_timeout_seconds <= 0:
        raise ValueError("lease_timeout_seconds must be positive.")
    if heartbeat_interval_seconds <= 0 or heartbeat_interval_seconds >= lease_timeout_seconds:
        raise ValueError(
            "heartbeat_interval_seconds must be > 0 and strictly less than lease_timeout_seconds."
        )

    job_id = job["job_id"]
    claim_token = job.get("claim_token")
    if not isinstance(claim_token, str) or not claim_token:
        raise InvalidJobPayloadError("Claimed job is missing a valid claim_token.")

    with _LeaseHeartbeat(
        job_id,
        claim_token,
        lease_timeout_seconds=lease_timeout_seconds,
        heartbeat_interval_seconds=heartbeat_interval_seconds,
    ) as heartbeat:
        try:
            capability, parameters = _validate_job_fields(job)
            provider = registry.get(job["provider"])
            if not provider.supports(capability):
                raise UnsupportedCapabilityError(
                    f"Provider '{provider.provider_id}' does not support capability '{capability.value}'."
                )

            request = GenerationRequest(
                shot_id=job["shot_id"],
                model=job["model"],
                prompt=job["prompt"],
                capability=capability,
                parameters=parameters,
            )
            result = provider.generate(request)
            heartbeat.check_health()
            _validate_result(result)
            heartbeat.check_health()

            return jobs.complete_job(
                job_id,
                claim_token=claim_token,
                output_path=result.output_path,
                result_metadata=result.metadata,
                is_simulated=result.simulated,
            )
        except StaleClaimError:
            raise
        except (ProviderError, InvalidJobPayloadError, JobExecutionError) as exc:
            return jobs.fail_job(
                job_id,
                claim_token=claim_token,
                error_message=str(exc),
            )
        except Exception as exc:
            return jobs.fail_job(
                job_id,
                claim_token=claim_token,
                error_message=f"Unexpected worker error ({exc.__class__.__name__}): {exc}",
            )
