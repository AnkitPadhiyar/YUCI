# Into the Verse — YUCI Phase 1
A testable production-management and job-execution backend for **Into the Verse**. Phases 1.0–1.4 cover project/shot tracking, typed OpenAPI contracts, persistent generation jobs, vendor-independent provider abstractions, and a fenced worker execution pipeline.

## Windows 11
```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
python -m app.init_db
uvicorn app.main:app --reload
```
If activation is blocked: `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`
Open http://127.0.0.1:8000/docs

## Worker Execution
Run the persistent generation worker from the terminal (uses `MockProvider` for deterministic simulation; `ComfyUIProvider` and `OllamaProvider` report availability via `YUCI_COMFYUI_ENDPOINT` / `YUCI_OLLAMA_ENDPOINT` and defer execution to Phase 2):
```powershell
python -m app.workers.worker --once
python -m app.workers.worker --batch 5
python -m app.workers.worker --poll-interval 2.0 --lease-timeout 300 --heartbeat-interval 60
```
Press `Ctrl+C` to stop continuous polling.

## Tests
```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

## Endpoints
- `GET /` (YUCI homepage metadata)
- `GET /health`
- `GET /api/v1/project`
- `GET /api/v1/episodes`
- `GET /api/v1/shots`
- `GET /api/v1/shots/{shot_id}`
- `PATCH /api/v1/shots/{shot_id}/status`
- `POST /api/v1/shots/{shot_id}/reviews`
- `GET /api/v1/metrics/summary`
- `POST /api/v1/jobs`
- `GET /api/v1/jobs`
- `GET /api/v1/jobs/{job_id}`
- `PATCH /api/v1/jobs/{job_id}/status` (client cancellation only; worker execution states are protected)
- `POST /api/v1/jobs/{job_id}/retry`
- `GET /api/v1/providers`
- `GET /api/v1/providers/{provider_id}`

Shot lifecycle: `planned -> queued -> generating -> generated -> in_review -> approved | rejected`. Rejected shots can be queued again. Invalid transitions return HTTP 409.

Job lifecycle: `queued -> running -> succeeded | failed | cancelled` (with `failed -> queued` via retry up to `max_attempts`, atomic SQLite claiming, per-claim fencing tokens, and lease-heartbeat renewal).

Engineering rules: keep provider integrations behind adapters; never auto-approve generated media; persist reviews; keep job execution fenced and separate from shot approval; exclude secrets, local databases and generated media from Git.
