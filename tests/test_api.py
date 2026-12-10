import os
from pathlib import Path
TEST_DB=Path(__file__).parent/"test_production.sqlite3"
os.environ["ITV_DB_PATH"]=str(TEST_DB)
from fastapi.testclient import TestClient
from app.init_db import seed
from app.main import app


def setup_module():
    if TEST_DB.exists(): TEST_DB.unlink()
    seed()


def test_root_endpoint():
    with TestClient(app) as c:
        r = c.get("/")
        assert r.status_code == 200
        assert r.json() == {
            "platform": "YUCI",
            "product": "Into the Verse",
            "version": "0.1.0",
            "status": "ok",
            "docs_url": "/docs",
        }


def test_health():
    with TestClient(app) as c:
        r=c.get("/health")
        assert r.status_code==200 and r.json()["status"]=="ok"


def test_project_episode_and_shot_response_schemas():
    with TestClient(app) as c:
        project = c.get("/api/v1/project")
        episodes = c.get("/api/v1/episodes")
        shots = c.get("/api/v1/shots")

        assert project.status_code == 200
        assert set(project.json()) == {"project_id", "title", "season", "description"}
        assert episodes.status_code == 200
        assert set(episodes.json()[0]) == {"episode_id", "title", "manifest"}
        assert shots.status_code == 200
        assert {
            "shot_id",
            "episode_id",
            "scene",
            "title",
            "duration_seconds",
            "status",
            "created_at",
            "updated_at",
        } == set(shots.json()[0])

        openapi = c.get("/openapi.json").json()
        project_schema = openapi["paths"]["/api/v1/project"]["get"]["responses"][
            "200"
        ]["content"]["application/json"]["schema"]
        episodes_schema = openapi["paths"]["/api/v1/episodes"]["get"]["responses"][
            "200"
        ]["content"]["application/json"]["schema"]
        shots_schema = openapi["paths"]["/api/v1/shots"]["get"]["responses"]["200"][
            "content"
        ]["application/json"]["schema"]
        assert project_schema["$ref"] == "#/components/schemas/Project"
        assert episodes_schema["type"] == "array"
        assert episodes_schema["items"]["$ref"] == "#/components/schemas/Episode"
        assert shots_schema["type"] == "array"
        assert shots_schema["items"]["$ref"] == "#/components/schemas/Shot"


def test_lifecycle_and_review():
    with TestClient(app) as c:
        sid="EP01-S001"
        for s in ["queued","generating","generated","in_review"]:
            r=c.patch(f"/api/v1/shots/{sid}/status",json={"status":s})
            assert r.status_code==200,r.text
        r=c.post(f"/api/v1/shots/{sid}/reviews",json={"decision":"approved","score":8.5,"notes":"Test"})
        assert r.status_code==201 and r.json()["status"]=="approved"
def test_invalid_transition():
    with TestClient(app) as c:
        r=c.patch("/api/v1/shots/EP01-S002/status",json={"status":"approved"})
        assert r.status_code==409
def teardown_module():
    if TEST_DB.exists(): TEST_DB.unlink()
