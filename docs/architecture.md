# YUCI Phase 1 Architecture

## Current scope
Phase 1 is a production-control backend for the first Into the Verse season. It tracks project metadata, episodes, shots, reviews and summary metrics. It does not generate images, audio or video yet.

## Request flow
Client (Swagger / future React UI)
  -> FastAPI route (`app/api/routes.py`)
  -> production service (`app/services/production.py`)
  -> SQLite connection/session (`app/core/database.py`)

## Data model
- `project`: project-level metadata
- `episodes`: episode records
- `shots`: individual production units and lifecycle status
- `reviews`: human approval/rejection decisions and quality scores
- `generation_attempts`: reserved persistence for future provider execution records

## State machine
`planned -> queued -> generating -> generated -> in_review -> approved | rejected`

A rejected shot may be queued again. Invalid transitions return HTTP 409. The review endpoint only accepts a shot in `in_review`.

## Architectural boundaries
- FastAPI handles transport and input validation.
- Services enforce business rules.
- Database module owns connection lifecycle and schema initialization.
- JSON manifests seed initial project data.
- Future image/video providers must be implemented behind adapters; route handlers must not call vendor SDKs directly.

## Planned evolution
1. Add job and generation-attempt services.
2. Add provider adapter interface.
3. Add orchestration and bounded agent tools.
4. Add ComfyUI workflow submission and result polling.
5. Add visual quality and continuity evaluation.
6. Add React production dashboard.
