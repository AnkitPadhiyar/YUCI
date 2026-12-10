from contextlib import asynccontextmanager
from fastapi import FastAPI
from app.core.database import initialize_database
from app.api.routes import router


@asynccontextmanager
async def lifespan(app: FastAPI):
    initialize_database()
    yield


app = FastAPI(
    title="YUCI Production API",
    version="0.1.0",
    description="Production tracking and review API.",
    lifespan=lifespan,
)


@app.get("/")
def root():
    return {
        "platform": "YUCI",
        "product": "Into the Verse",
        "version": app.version,
        "status": "ok",
        "docs_url": app.docs_url,
    }


@app.get("/health")
def health():
    return {"status": "ok", "service": "into-the-verse-api"}


app.include_router(router, prefix="/api/v1")
