class WorkerError(Exception):
    """Base exception for worker execution pipeline errors."""


class JobClaimError(WorkerError):
    """Raised when a job cannot be atomically claimed for execution."""


class InvalidJobPayloadError(WorkerError):
    """Raised when persisted job fields or parameters fail validation."""


class JobExecutionError(WorkerError):
    """Raised when provider execution or result validation fails."""
