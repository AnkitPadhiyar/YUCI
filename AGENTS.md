# YUCI / Into the Verse — Agent Engineering Rules

You are contributing to a real software project. Follow these rules.

## Before editing
1. Read `README.md` and `docs/architecture.md`.
2. Inspect the existing implementation and tests.
3. State the files you intend to change and why.
4. Do not replace working architecture wholesale.

## Implementation rules
- Use Python type hints for public functions.
- Keep HTTP routes thin; business rules belong in `app/services/`.
- Keep database access in `app/core/` or repository modules.
- Validate external input with Pydantic.
- Do not silently swallow exceptions.
- Do not hardcode credentials, machine-specific paths, or provider secrets.
- Do not add paid APIs or dependencies without explicit approval.
- Do not claim an integration works unless it has been executed and verified.
- Preserve the shot state machine and human approval gate.
- Do not mark generated media approved automatically.

## Change protocol
1. Work only on the assigned task.
2. Add or update tests.
3. Run `pytest -q`.
4. Report files changed, design decisions, test output, and known limitations.
5. Do not commit or push unless the project owner explicitly requests it.
