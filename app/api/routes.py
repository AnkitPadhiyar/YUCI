import json
from typing import Any
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from app.core.config import PROJECT_FILE, SEASON_FILE
from app.services import production
from app.api.schemas import EpisodeResponse, ProjectResponse, ShotResponse

router = APIRouter()


class StatusUpdate(BaseModel):
    status: str = Field(
        pattern="^(planned|queued|generating|generated|in_review|approved|rejected)$"
    )


class ReviewCreate(BaseModel):
    decision: str = Field(pattern="^(approved|rejected)$")
    score: float = Field(ge=0, le=10)
    notes: str = Field(default="", max_length=2000)


@router.get("/project", response_model=ProjectResponse)
def project() -> dict[str, Any]:
    return json.loads(PROJECT_FILE.read_text(encoding="utf-8"))


@router.get("/episodes", response_model=list[EpisodeResponse])
def episodes() -> list[dict[str, Any]]:
    return json.loads(SEASON_FILE.read_text(encoding="utf-8"))["episodes"]


@router.get("/shots", response_model=list[ShotResponse])
def shots(status: str | None = Query(default=None)) -> list[dict[str, Any]]:
    return production.list_shots(status)


@router.get("/shots/{shot_id}")
def shot(shot_id: str):
    r = production.get_shot(shot_id)
    if not r:
        raise HTTPException(404, "Shot not found")
    return r


@router.patch("/shots/{shot_id}/status")
def change_status(shot_id: str, payload: StatusUpdate):
    try:
        return production.update_status(shot_id, payload.status)
    except production.NotFoundError:
        raise HTTPException(404, "Shot not found")
    except production.InvalidTransitionError as e:
        raise HTTPException(409, str(e))


@router.post("/shots/{shot_id}/reviews", status_code=201)
def create_review(shot_id: str, payload: ReviewCreate):
    try:
        return production.add_review(
            shot_id, payload.decision, payload.score, payload.notes
        )
    except production.NotFoundError:
        raise HTTPException(404, "Shot not found")
    except production.InvalidTransitionError as e:
        raise HTTPException(409, str(e))


@router.get("/metrics/summary")
def metrics():
    return production.summary_metrics()
