from pydantic import BaseModel


class Project(BaseModel):
    project_id: str
    title: str
    season: int
    description: str


class Episode(BaseModel):
    episode_id: str
    title: str
    manifest: str


class Shot(BaseModel):
    shot_id: str
    episode_id: str
    scene: int
    title: str
    duration_seconds: int
    status: str
    created_at: str
    updated_at: str
