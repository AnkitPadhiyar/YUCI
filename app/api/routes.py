import json
from typing import Any
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from app.core.config import PROJECT_FILE, SEASON_FILE
from app.providers.base import ProviderNotFoundError
from app.services import jobs, production, providers as provider_service
from app.api.schemas import (
    EpisodeResponse,
    JobCreate,
    JobResponse,
    JobStatusUpdate,
    ProjectResponse,
    ProviderResponse,
    ShotResponse,
)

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


@router.post("/jobs", response_model=JobResponse, status_code=201)
def create_job(payload: JobCreate) -> dict[str, Any]:
    try:
        return jobs.create_job(
            shot_id=payload.shot_id,
            provider=payload.provider,
            model=payload.model,
            prompt=payload.prompt,
            parameters=payload.parameters,
            max_attempts=payload.max_attempts,
        )
    except jobs.ShotNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/jobs", response_model=list[JobResponse])
def list_jobs(
    shot_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> list[dict[str, Any]]:
    return jobs.list_jobs(shot_id=shot_id, status=status)


@router.get("/jobs/{job_id}", response_model=JobResponse)
def get_job(job_id: str) -> dict[str, Any]:
    job = jobs.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")
    return job


@router.patch("/jobs/{job_id}/status", response_model=JobResponse)
def update_job_status(job_id: str, payload: JobStatusUpdate) -> dict[str, Any]:
    try:
        return jobs.update_job_status(
            job_id=job_id,
            target_status=payload.status,
            error_message=payload.error_message,
            output_path=payload.output_path,
            trusted_worker=False,
        )
    except jobs.JobNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except jobs.WorkerStateForbiddenError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except (jobs.InvalidJobTransitionError, jobs.RetryLimitExceededError) as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/jobs/{job_id}/retry", response_model=JobResponse)
def retry_job(job_id: str) -> dict[str, Any]:
    try:
        return jobs.retry_job(job_id)
    except jobs.JobNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except (jobs.InvalidJobTransitionError, jobs.RetryLimitExceededError) as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.get("/providers", response_model=list[ProviderResponse])
def list_providers() -> list[dict[str, Any]]:
    return provider_service.list_providers()


@router.get("/providers/{provider_id}", response_model=ProviderResponse)
def get_provider(provider_id: str) -> dict[str, Any]:
    try:
        return provider_service.get_provider(provider_id)
    except ProviderNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
