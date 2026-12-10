from typing import Any
from pydantic import BaseModel, Field
from app.providers.base import ProviderCapability


class HomepageResponse(BaseModel):
    """API root metadata and health status."""

    platform: str = Field(description="Platform name.")
    product: str = Field(description="Product name.")
    version: str = Field(description="API semantic version.")
    status: str = Field(description="Operational status of the API.")
    documentation: str = Field(description="Path to interactive API documentation.")


class ProjectResponse(BaseModel):
    """Project-level metadata response."""

    project_id: str = Field(description="Unique identifier for the project.")
    title: str = Field(description="Human-readable project title.")
    season: int = Field(description="Current production season number.")
    description: str = Field(description="Summary of the project.")


class EpisodeResponse(BaseModel):
    """Episode manifest summary response."""

    episode_id: str = Field(description="Unique identifier for the episode.")
    title: str = Field(description="Episode title.")
    manifest: str = Field(description="Filename of the episode shot manifest.")


class ShotResponse(BaseModel):
    """Individual shot record and lifecycle state."""

    shot_id: str = Field(description="Unique identifier for the shot.")
    episode_id: str = Field(description="Parent episode identifier.")
    scene: int = Field(description="Scene number within the episode.")
    title: str = Field(description="Shot title.")
    duration_seconds: int = Field(description="Planned shot duration in seconds.")
    status: str = Field(description="Current lifecycle status of the shot.")
    created_at: str = Field(description="UTC timestamp when the shot was created.")
    updated_at: str = Field(description="UTC timestamp of the last update.")


class JobCreate(BaseModel):
    """Request payload to create a persistent generation job."""

    shot_id: str = Field(min_length=1, description="Target shot identifier.")
    provider: str = Field(
        min_length=1, max_length=100, description="Target generation provider name."
    )
    model: str = Field(
        min_length=1, max_length=100, description="Model identifier for the provider."
    )
    prompt: str = Field(
        min_length=1, max_length=4000, description="Generation prompt text."
    )
    parameters: dict[str, Any] = Field(
        default_factory=dict,
        description="Structured provider/model parameters stored as JSON.",
    )
    max_attempts: int = Field(
        default=3, ge=1, le=10, description="Maximum allowed execution attempts."
    )


class JobStatusUpdate(BaseModel):
    """Request payload to transition a generation job's status."""

    status: str = Field(
        pattern="^(queued|running|succeeded|failed|cancelled)$",
        description="Target lifecycle status for the generation job.",
    )
    error_message: str | None = Field(
        default=None,
        max_length=2000,
        description="Failure details when transitioning to failed.",
    )
    output_path: str | None = Field(
        default=None,
        max_length=500,
        description="Generated artifact path when transitioning to succeeded.",
    )


class JobResponse(BaseModel):
    """Persistent generation job record."""

    job_id: str = Field(description="UUID identifier for the generation job.")
    shot_id: str = Field(description="Referenced shot identifier.")
    provider: str = Field(description="Target generation provider name.")
    model: str = Field(description="Model identifier for the provider.")
    prompt: str = Field(description="Generation prompt text.")
    parameters: dict[str, Any] = Field(
        description="Structured generation parameters."
    )
    status: str = Field(description="Current job lifecycle status.")
    attempt_count: int = Field(description="Number of execution attempts started.")
    max_attempts: int = Field(description="Maximum allowed execution attempts.")
    error_message: str | None = Field(
        default=None, description="Last preserved error message, if any."
    )
    output_path: str | None = Field(
        default=None, description="Output artifact path on success, if any."
    )
    result_metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Structured metadata returned by the provider.",
    )
    is_simulated: bool = Field(
        default=False,
        description="True when the job result was produced by a simulation provider.",
    )
    worker_id: str | None = Field(
        default=None, description="Identifier of the worker that claimed the job."
    )
    claimed_at: str | None = Field(
        default=None, description="UTC timestamp when the job was claimed."
    )
    completed_at: str | None = Field(
        default=None, description="UTC timestamp when the job finished execution."
    )
    created_at: str = Field(description="UTC timestamp when the job was created.")
    updated_at: str = Field(description="UTC timestamp of the last update.")


class ProviderResponse(BaseModel):
    """Read-only provider discovery and capability metadata."""

    provider_id: str = Field(description="Unique provider identifier.")
    display_name: str = Field(description="Human-readable provider name.")
    description: str = Field(description="Summary of the provider.")
    capabilities: list[ProviderCapability] = Field(
        description="Modalities supported by this provider."
    )
    available: bool = Field(description="Whether the provider is currently ready.")
    configured: bool = Field(description="Whether required configuration is present.")
    availability_reason: str | None = Field(
        default=None, description="Diagnostic explanation of availability state."
    )
