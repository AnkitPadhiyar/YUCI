# Into the Verse — Phase 1
A testable production-management backend. This phase tracks projects, episodes, shots, reviews and metrics; it does not yet generate media.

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

## Tests
`pytest -q`

## Endpoints
- GET /
- GET /health
- GET /api/v1/project
- GET /api/v1/episodes
- GET /api/v1/shots
- GET /api/v1/shots/{shot_id}
- PATCH /api/v1/shots/{shot_id}/status
- POST /api/v1/shots/{shot_id}/reviews
- GET /api/v1/metrics/summary

Lifecycle: planned → queued → generating → generated → in_review → approved/rejected. Rejected shots can be queued again. Invalid transitions return HTTP 409.

Engineering rules: keep provider integrations behind adapters; never auto-approve generated media; persist reviews; exclude secrets, local databases and generated media from Git.
