# Project Rules: Audit-Ready Agentic Intake & Triage Engine

## Canonical stack and standards
- Python 3.12, FastAPI, Pydantic V2, PostgreSQL 16 (pgvector + tsvector), Redis 7, MCP Python SDK (`MCPServer`), fastembed (`BAAI/bge-small-en-v1.5`, 384 dims), prometheus-client, Docker Compose.
- SOPs: `SOP-101`..`SOP-108`, `SOP-202`, `SOP-303`.
- Eval gate: 100% schema pass, 100% injection block, >=95% HITL routing accuracy, >=90% citation recall.

## Working agreements
- Keep the stack and eval gate above canonical unless a spec changes them.
- Run offline checks before committing: `docker compose run --rm --no-deps -T api python scripts/check_triage.py`.
- Never commit `.env` or real API keys.
- Preserve failed and earlier eval reports in `evals/`; do not overwrite historical evidence.
- Update `README.md` and the relevant spec when behavior changes.
