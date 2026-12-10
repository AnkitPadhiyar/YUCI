from pydantic import BaseModel, Field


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
