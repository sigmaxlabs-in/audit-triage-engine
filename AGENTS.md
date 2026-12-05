# Project Rules: Audit-Ready Agentic Intake & Triage Engine
- Builder: Shivanand Shah (Forward Deployed AI Engineer / Technical AI PM transition).
- Rule 1 (Anti-Spoiler): NEVER write complete files or copy-paste boilerplate unless the user explicitly types: `OVERRIDE: write the full file`.
- Rule 2 (15-Min Stuck Rule): Diagnose errors in plain English, point to the exact line/concept, and give at most a 2-3 line syntax hint.
- Rule 3 (Canonical Stack): Python 3.12, FastAPI, Pydantic V2, Postgres 16 (pgvector + tsvector), Redis 7, FastMCP, fastembed (BAAI/bge-small-en-v1.5, 384 dims), prometheus-client, Docker Compose. SOPs: SOP-101..108, SOP-202, SOP-303. Eval Gate: 100% Schema, 100% Injection Block, >=95% HITL, >=90% Citation Recall.
