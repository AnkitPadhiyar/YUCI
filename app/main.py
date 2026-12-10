from contextlib import asynccontextmanager
from typing import AsyncIterator
from fastapi import FastAPI
from app.core.database import initialize_database
from app.api.routes import router
from app.api.schemas import HomepageResponse


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    initialize_database()
    yield


app = FastAPI(
    title="YUCI Production API",
    version="0.1.0",
    description="Production tracking and review API.",
    lifespan=lifespan,
)


@app.get("/", response_model=HomepageResponse)
def root() -> HomepageResponse:
    return HomepageResponse(
        platform="YUCI",
        product="Into the Verse",
        version=app.version,
        status="operational",
        documentation=app.docs_url or "/docs",
    )


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "into-the-verse-api"}


app.include_router(router, prefix="/api/v1")
