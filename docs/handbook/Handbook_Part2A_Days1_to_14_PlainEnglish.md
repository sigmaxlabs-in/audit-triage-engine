# Audit-Ready Agentic Intake & Triage Engine
## Part 2A: Plain-English Beginner Build & Learn Guide (Days 1–14)

**Prepared for:** Shivanand Shah · **Environment:** Ubuntu / Linux (`$0` Cost Local Stack)  
**Daily Rhythm (60 Minutes/Day):**
1. **15-Min Plain-English Mini-Lesson:** Read the self-contained explanation and syntax blocks right here—no hunting through external sites required.
2. **40-Min Self-Build Micro-Steps:** Type the code yourself using the exact function names, inputs, and logic spelled out below (no copy-paste boilerplate so you build real interview confidence).
3. **5-Min Done Check:** Run the exact terminal test to verify your work before moving to the next day.

> **15-Minute Stuck Rule:** If you hit an error or bug for more than 15 minutes, stop guessing—paste your exact terminal error message in chat and ask *"Why is this failing and what concept am I missing?"*

---

## Week 1: Containers, Audit Database, REST API & Async Queue (Days 1–7)

---

### Day 1: Setting Up Your Isolated Containers (`Docker Compose`)

#### 1. Plain-English Mini-Lesson (15 Min)
* **Everyday Analogy:** Imagine you are opening a restaurant with three stations: a kitchen (`api`), a walk-in freezer (`db`), and a ticket rail (`redis`). Instead of cramming all three into one messy room where ingredients spill onto equipment, **Docker** puts each station in its own clean, self-contained shipping container. **Docker Compose** is the floor manager that starts all three containers together and connects them with an internal intercom.
* **Key Rules You Need Today:**
  1. **Container DNS Names:** Inside Docker's private network, containers do **not** call each other `localhost`. Your Python API reaches Postgres using the service name `db` (`postgresql://postgres:postgres@db:5432/triage`) and Redis using `redis` (`redis://redis:6379/0`).
  2. **Volumes (`volumes:`):** Containers forget everything when restarted unless you attach a "volume" (a permanent hard-drive folder) to Postgres so your saved tickets survive restarts.
  3. **Ports (`"8000:8000"`):** Maps port `8000` on your Ubuntu laptop to port `8000` inside the `api` container so your browser can reach it.
* **Syntax Building Blocks:**
  * `Dockerfile` instructions: `FROM python:3.12-slim`, `WORKDIR /app`, `COPY requirements.txt .`, `RUN pip install --no-cache-dir -r requirements.txt`, `COPY . .`, `CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]`.
  * `docker-compose.yml` top-level keys: `services:` (`db`, `redis`, `api`) and `volumes:` (`pgdata:`).

#### 2. Build It Yourself — Micro-Steps (40 Min)
1. Open your Ubuntu terminal and navigate to `~/projects/audit-triage-engine` (created in Part 1).
2. Open `requirements.txt` and list these exact 10 libraries (one per line):
   `fastapi`, `uvicorn[standard]`, `pydantic`, `psycopg[binary]`, `pgvector`, `redis`, `mcp`, `prometheus-client`, `httpx`, `fastembed`.
3. Write `Dockerfile` using `python:3.12-slim` that installs `requirements.txt` and starts `uvicorn` on port `8000`.
4. Write `docker-compose.yml` defining:
   * `db`: image `pgvector/pgvector:pg16`, environment variables `POSTGRES_USER=postgres`, `POSTGRES_PASSWORD=postgres`, `POSTGRES_DB=triage`, volume `pgdata:/var/lib/postgresql/data`.
   * `redis`: image `redis:7-alpine`.
   * `api`: `build: .`, `ports: ["8000:8000"]`, `env_file: [".env"]`, `volumes: [".:/app"]` (so code edits reload live), and `depends_on: [db, redis]`.
5. Create a tiny placeholder `app/main.py` containing `from fastapi import FastAPI` and `app = FastAPI()` so Uvicorn can boot cleanly.

#### 3. Done Check (5 Min)
Run these two commands in your terminal:
```bash
docker compose up -d --build
docker compose ps
```
* **Pass Criteria:** All 3 containers (`api`, `db`, `redis`) show `Up` or `running`. Commit your work: `git add . && git commit -m "chore: day 1 docker compose workspace"`.

---

### Day 2: Building Your Relational Tables & Append-Only Audit Log (`PostgreSQL`)

#### 1. Plain-English Mini-Lesson (15 Min)
* **Everyday Analogy:** Think of `tickets` as a **whiteboard** showing the *current* status of every order, while `audit_events` is a **bank passbook**—you can only print new lines at the bottom (`INSERT`), never erase or overwrite old lines (`UPDATE` or `DELETE`). In GxP/regulated enterprises, auditors inspect the passbook to verify *who* changed a status, *when*, and *why*.
* **Key Data Types You Need Today:**
  * `UUID`: A 128-bit random unique ID (e.g., `550e8400-e29b-...`)—safer than `1, 2, 3` because outsiders cannot guess how many tickets you have.
  * `JSONB`: Binary JSON stored inside Postgres—lets you save flexible structured data (like AI triage outputs or tool call logs) inside a single column.
  * `TIMESTAMPTZ`: Timestamp with timezone (`DEFAULT NOW()`) so every audit entry has an exact UTC record.
* **Python `psycopg` Building Blocks:**
  * Opening a connection: `with psycopg.connect(os.getenv("DATABASE_URL")) as conn:`
  * Running SQL: `with conn.cursor() as cur: cur.execute("SQL HERE", (param1, param2))`
  * Saving changes: `conn.commit()`

#### 2. Build It Yourself — Micro-Steps (40 Min)
1. Open `app/db.py` and write a helper function `get_conn()` that reads `DATABASE_URL` from `os.getenv` and returns a `psycopg.connect(...)` connection.
2. Write `init_db()` in `app/db.py` that runs three SQL statements inside a transaction:
   * `CREATE EXTENSION IF NOT EXISTS vector;` (enables vector math for Week 2).
   * `CREATE TABLE IF NOT EXISTS tickets (...)` with columns: `id UUID PRIMARY KEY`, `idempotency_key TEXT UNIQUE NOT NULL`, `service_name TEXT NOT NULL`, `description TEXT NOT NULL`, `status TEXT NOT NULL`, `triage_result JSONB`, `created_at TIMESTAMPTZ DEFAULT NOW()`.
   * `CREATE TABLE IF NOT EXISTS audit_events (...)` with columns: `event_id UUID PRIMARY KEY`, `ticket_id UUID REFERENCES tickets(id)`, `from_state TEXT`, `to_state TEXT NOT NULL`, `actor TEXT NOT NULL`, `details JSONB`, `created_at TIMESTAMPTZ DEFAULT NOW()`.
3. Write `log_audit_event(conn, ticket_id, from_state, to_state, actor, details=None)` that generates `uuid.uuid4()`, converts `details` using `json.dumps(details or {})`, and runs an `INSERT INTO audit_events` query.

#### 3. Done Check (5 Min)
Run `init_db()` inside your running `api` container and inspect Postgres tables:
```bash
docker compose exec api python -c "from app.db import init_db; init_db(); print('DB Initialized!')"
docker compose exec db psql -U postgres -d triage -c "\dt"
```
* **Pass Criteria:** Postgres prints `DB Initialized!` and lists both `tickets` and `audit_events`.

---

### Day 3: Creating Your First REST API Endpoints (`FastAPI` + `Pydantic`)

#### 1. Plain-English Mini-Lesson (15 Min)
* **Everyday Analogy:** A **REST API** is a restaurant menu with strict ordering rules. `POST /v1/tickets` is placing a new order (`201 Created`); `GET /v1/tickets/{id}` is checking your order status (`200 OK`, or `404 Not Found` if the receipt number doesn't exist). **Pydantic** is the waiter checking your order slip before walking to the kitchen—if you forgot to write what dish you want, Pydantic immediately hands it back (`422 Unprocessable Entity`).
* **FastAPI Building Blocks:**
  * Request validation model:
    `class TicketCreate(BaseModel): service_name: str = Field(min_length=2); description: str = Field(min_length=10)`
  * Route decorators: `@app.get("/health")`, `@app.post("/v1/tickets", status_code=201)`, `@app.get("/v1/tickets/{ticket_id}")`.
  * Returning errors: `raise HTTPException(status_code=404, detail="Ticket not found")`.

#### 2. Build It Yourself — Micro-Steps (40 Min)
1. Open `app/main.py`, initialize `app = FastAPI(title="Audit-Ready Agentic Triage Engine")`, and call `init_db()` on startup (`@app.on_event("startup")`).
2. Define the `TicketCreate` Pydantic model (`service_name` and `description`).
3. Create `GET /health`: open a Postgres connection (`SELECT 1`), ping Redis (`redis.Redis.from_url(os.getenv("REDIS_URL")).ping()`), and return `{"status": "ok", "db": "connected", "redis": "connected"}`.
4. Create `POST /v1/tickets`:
   * Generate `ticket_id = uuid.uuid4()` and a temporary random `idempotency_key = str(uuid.uuid4())` (we will make this a required header on Day 5).
   * Insert the ticket into `tickets` with `status="RECEIVED"`.
   * Call `log_audit_event(conn, ticket_id, None, "RECEIVED", "api_gateway", {"service": payload.service_name})`.
   * Commit and return `{"ticket_id": str(ticket_id), "status": "RECEIVED"}`.
5. Create `GET /v1/tickets/{ticket_id}`: query `tickets` by `id` (return `404` if missing), query all matching rows from `audit_events` ordered by `created_at ASC, event_id ASC`, and return both together.

   **Audit ordering note:** PostgreSQL `NOW()` returns the transaction start time, so events inserted in one transaction can share the same `created_at`. `event_id` makes tied rows return in a stable order, but UUID order is not insertion order. For a true append sequence, add a monotonic `BIGSERIAL` event number in the later audit-log schema migration and order by it.

#### 3. Done Check (5 Min)
1. Open `http://localhost:8000/docs` in your Ubuntu browser.
2. Click `POST /v1/tickets` -> **Try it out** -> submit a sample JSON body -> copy the returned `ticket_id`.
3. Paste that `ticket_id` into `GET /v1/tickets/{ticket_id}` and confirm you see the ticket plus its `RECEIVED` audit event.

---

### Day 4: Adding API-Key Authentication & Role Separation (`RBAC`)

#### 1. Plain-English Mini-Lesson (15 Min)
* **Everyday Analogy:** **Authentication** (`401 Unauthorized`) is the security guard at the building lobby checking if you have a valid employee badge (`X-API-Key`). **Authorization / RBAC** (`403 Forbidden`) is the keycard reader on the vault door—even with a valid badge, a regular clerk (`submitter`) cannot unlock the manager's approval door (`approver`).
* **FastAPI Dependency Injection (`Depends`):**
  * Instead of copy-pasting key-checking code into every endpoint, FastAPI lets you write one security function `get_current_role(x_api_key: str | None = Header(None, alias="X-API-Key"))` and attach it to any route using `role: str = Depends(get_current_role)`.

#### 2. Build It Yourself — Micro-Steps (40 Min)
1. Open `app/auth.py` and import `Header`, `HTTPException`, and `Depends` from `fastapi`, plus `os` and `secrets`. Do not import from `app.main`.
2. Write `get_current_role(x_api_key: str | None = Header(None, alias="X-API-Key")) -> str`:
   * Return `401` with `WWW-Authenticate: X-API-Key` when the header is missing or invalid.
   * Compare the supplied key with each configured role key using `secrets.compare_digest`; never include the key in an error or log.
   * Return `"submitter"` or `"approver"` for a valid key.
3. Write `require_approver(role: str = Depends(get_current_role)) -> str`:
   * If `role != "approver"`, raise `HTTPException(status_code=403, detail="Approver role required")`. Return `role`.
4. Validate at startup that `SUBMITTER_API_KEY` and `APPROVER_API_KEY` are both set and distinct. Add `role: str = Depends(get_current_role)` to both `POST /v1/tickets` and `GET /v1/tickets/{ticket_id}`, and pass `actor=role` into `log_audit_event(...)`.

   **Authentication decision:** A missing key is a valid request with missing credentials, not malformed input, so it returns `401` (not FastAPI's default `422`) and advertises the expected auth scheme with `WWW-Authenticate`.

#### 3. Done Check (5 Min)
Test both rejection and acceptance in your terminal:
```bash
# Should return 401 with WWW-Authenticate: X-API-Key
curl -i -X POST http://localhost:8000/v1/tickets -H "Content-Type: application/json" -d '{"service_name":"billing","description":"Database connection pool exhausted"}'

# Should return 401
curl -i -X POST http://localhost:8000/v1/tickets -H "Content-Type: application/json" -H "X-API-Key: nope" -d '{"service_name":"billing","description":"Database connection pool exhausted"}'

# Should return 201 Created and write "submitter" as the audit actor
curl -i -X POST http://localhost:8000/v1/tickets -H "Content-Type: application/json" -H "X-API-Key: replace-with-local-submitter-key" -d '{"service_name":"billing","description":"Database connection pool exhausted"}'
```

---

### Day 5: Preventing Duplicate Tickets with Idempotency Keys

#### 1. Plain-English Mini-Lesson (15 Min)
* **Everyday Analogy:** Suppose you click "Pay ₹500" on UPI, your internet drops for 2 seconds, and the app automatically retries the request. Without an **Idempotency Key** (a unique transaction receipt ID sent by the caller), your bank charges you twice. With idempotency, the server checks: *"Have I already processed `Idempotency-Key: req-101`?"* If yes, it safely hands back the original receipt (`200 OK`) instead of creating a duplicate.
* **Database Safety Net:** Always put a `UNIQUE` constraint on `idempotency_key` in Postgres (which you did on Day 2!) so even two requests arriving at the exact same millisecond cannot create duplicate rows.

#### 2. Build It Yourself — Micro-Steps (40 Min)
1. Update `POST /v1/tickets` in `app/main.py` to require `idempotency_key: str = Header(..., alias="Idempotency-Key")` and inject `response: Response` (from `fastapi`).
2. Before inserting a new ticket, run `SELECT id, status FROM tickets WHERE idempotency_key = %s`.
3. If a matching row is found:
   * Set `response.status_code = 200`.
   * Return `{"ticket_id": str(row[0]), "status": row[1], "duplicate": True}`.
4. If no row is found:
   * Insert the new ticket with that `idempotency_key`, log the `RECEIVED` audit event, keep `status_code = 201`, and return `{"ticket_id": str(ticket_id), "status": "RECEIVED", "duplicate": False}`.

#### 3. Done Check (5 Min)
Run the exact same `curl` command twice with `-H "Idempotency-Key: demo-key-001"`:
```bash
curl -s -X POST http://localhost:8000/v1/tickets -H "Content-Type: application/json" -H "X-API-Key: replace-with-local-submitter-key" -H "Idempotency-Key: demo-key-001" -d '{"service_name":"cold-chain","description":"Freezer unit 4 temperature alert"}'
```
* **Pass Criteria:** First call returns `201` (`"duplicate": false`); second call returns `200` (`"duplicate": true`) with the **exact same `ticket_id`**.

---

### Day 6: Decoupling Slow AI Work with a Redis Queue (`LPUSH` / `BRPOP`)

**Historical note:** This describes the original implementation; it was superseded by `BLMOVE` on Day 24.

#### 1. Plain-English Mini-Lesson (15 Min)
* **Everyday Analogy:** Imagine a busy coffee shop. The cashier (`FastAPI`) does **not** grind beans and steam milk while the next customer waits in line—they write the order on a cup, put it on the counter rail (`Redis Queue`), and hand you a token in 1 second. Meanwhile, the barista (`Worker`) picks cups off the rail one by one and makes the drinks in the background.
* **Redis Queue Commands:**
  * `LPUSH("triage_queue", ticket_id)`: Pushes a new ticket ID onto the left side of a Redis list (takes ~1 millisecond).
  * `BRPOP("triage_queue", timeout=5)`: "Blocking Right Pop"—the worker waits quietly using 0% CPU until a ticket arrives, pops the oldest one from the right side (First-In, First-Out), and processes it.

#### 2. Build It Yourself — Micro-Steps (40 Min)
1. Open `app/queue.py`, connect to `REDIS_URL`, and write `enqueue_ticket(ticket_id: str)` calling `r.lpush("triage_queue", str(ticket_id))`.
2. In `app/main.py` (`POST /v1/tickets`), call `enqueue_ticket(str(ticket_id))` immediately after `conn.commit()` (only for new `201` tickets, never for `200` duplicates).
3. Open `workers/triage_worker.py` and write a `run_worker()` loop that:
   * Calls `item = r.brpop("triage_queue", timeout=5)`. If `item is None`, continue looping.
   * Extracts `ticket_id = item[1].decode("utf-8")`.
   * Opens Postgres, updates `tickets.status` to `"PROCESSING"`, calls `log_audit_event(..., "RECEIVED", "PROCESSING", "triage_worker")`, commits, and prints `f"Processed ticket {ticket_id}"`.
4. Add a `worker` service to `docker-compose.yml` (copying the `api` config, removing `ports:`, and setting `command: ["python", "-m", "workers.triage_worker"]`).

#### 3. Done Check (5 Min)
Rebuild and watch the worker logs while submitting a ticket:
```bash
docker compose up -d --build
docker compose logs -f worker
```
* **Pass Criteria:** Submitting a ticket via `curl` prints `Processed ticket <uuid>` in the worker terminal within 1 second.

---

### Day 7: Crash-Recovery Drill, PRD Save & Week 1 Git Milestone

#### 1. Plain-English Mini-Lesson (15 Min)
* **Why This Matters in Interviews:** In production, worker containers crash or restart during deployments. Because your ticket IDs live safely inside Redis until popped and state lives in Postgres, crashing the worker causes **zero lost tickets**.

#### 2. Build It Yourself — Micro-Steps (40 Min)
1. **Crash Drill:** Stop only the worker (`docker compose stop worker`), submit 2 new tickets with unique `Idempotency-Key` headers, check `GET /v1/tickets/{id}` (confirm status is `RECEIVED`), then start the worker (`docker compose start worker`) and verify both automatically move to `PROCESSING`.
2. Save the PRD section from Part 1 into `docs/PRD.md`.
3. Commit and tag your Week 1 milestone:
   ```bash
   git add .
   git commit -m "feat: week 1 async REST API, RBAC, idempotency, and audit log"
   git tag v0.1-week1
   ```

#### 3. Done Check (5 Min)
Run `git tag` and `docker compose ps`—confirm `v0.1-week1` exists and all 4 containers (`api`, `worker`, `db`, `redis`) are running.

---

## Week 2: Hybrid RAG Knowledge Base & MCP Tool Server (Days 8–14)

---

### Day 8: Creating Domain SOPs & Section-Aware Document Chunking

#### 1. Plain-English Mini-Lesson (15 Min)
* **Everyday Analogy:** If you ask an employee a question about a 50-page manual, you don't hand them the whole binder—you hand them the exact index card for that rule. **Chunking** splits long SOP documents into small, self-contained cards tagged with `sop_id` and `section` so the AI can cite its exact source (`SOP-202 | Section 2`).
* **Why Section Splitting Beats Random Character Splitting:** Cutting text every 500 characters often slices a rule in half (separating the condition from the required action). Splitting by Markdown headings (`## `) keeps each rule intact.

#### 2. Build It Yourself — Micro-Steps (40 Min)
1. Create 10 realistic GxP/operations SOP markdown files in `docs/sops/` (`SOP-101.md` through `SOP-108.md`, plus `SOP-202.md` for cold-chain temperature excursions and `SOP-303.md` for vendor security onboarding—10 files total). Give each file 2–3 `## Section` headings with clear severity rules (e.g., *"Temperature excursion > 8°C for > 30 mins = HIGH severity; escalate to Quality Approver"*).
2. Open `app/rag.py` and write `parse_markdown_sops(folder_path="docs/sops") -> list[dict]`:
   * Loop through sorted `.md` files in `folder_path`.
   * Extract `sop_id` from the filename (e.g., `"SOP-202"`).
   * Split file content on `"\n## "` so each section becomes one dictionary: `{"chunk_id": f"{sop_id}-S{idx}", "sop_id": sop_id, "section": section_title, "content": section_body}`.

#### 3. Done Check (5 Min)
Run a quick one-liner inside your container:
```bash
docker compose exec api python -c "from app.rag import parse_markdown_sops; chunks = parse_markdown_sops(); print(len(chunks), chunks[0]['chunk_id'])"
```
* **Pass Criteria:** Prints ~25–30 chunks and a clean ID like `SOP-101-S1`.

---

### Day 9: Turning Text into Vector Embeddings & Storing in `pgvector`

#### 1. Plain-English Mini-Lesson (15 Min)
* **Everyday Analogy:** Imagine plotting books on a giant 3D map by topic—cookbooks sit in one corner, car repair manuals in another, and cold-chain freezer rules sit right next to thermometer calibration guides. **Embeddings** convert any sentence into a list of 384 coordinates (`VECTOR(384)`) representing its meaning. **`pgvector`** lets Postgres measure the angle (cosine distance `<=>`) between a ticket's coordinates and every SOP chunk's coordinates.
* **Zero-Cost Local Model:** We use `fastembed` with `BAAI/bge-small-en-v1.5` (`384` dimensions). It runs locally on your Ubuntu CPU in milliseconds with zero API keys or billing.

#### 2. Build It Yourself — Micro-Steps (40 Min)
1. Update `init_db()` in `app/db.py` to create the `sop_chunks` table:
   `chunk_id TEXT PRIMARY KEY`, `sop_id TEXT NOT NULL`, `section TEXT NOT NULL`, `content TEXT NOT NULL`, `embedding VECTOR(384)`, `tsv TSVECTOR`.
2. Also add a GIN index for fast keyword search: `CREATE INDEX IF NOT EXISTS idx_sop_tsv ON sop_chunks USING GIN(tsv);`.
3. In `app/rag.py`, load the embedder lazily through `get_embedder()` (creates `TextEmbedding(model_name="BAAI/bge-small-en-v1.5")` on first use). Lazy loading keeps the import cheap so offline checks never download the 384-dim model.
4. Write `ingest_sops()`:
   * Call `chunks = parse_markdown_sops()`.
   * Generate embeddings in one batch: `vectors = list(get_embedder().embed([c["content"] for c in chunks]))`.
   * Loop through chunks + vectors and `INSERT INTO sop_chunks ... ON CONFLICT (chunk_id) DO UPDATE SET ...`, converting the vector to `vec.tolist()` and generating `to_tsvector('english', content)` inside SQL.
5. Add a `sop_versions` table in `init_db()`: `id BIGSERIAL PRIMARY KEY`, `corpus_hash TEXT NOT NULL`, `chunk_count INT NOT NULL`, `embedding_model TEXT NOT NULL`, `ingested_at TIMESTAMPTZ NOT NULL DEFAULT now()`. (Day 9's "Updating SOPs Later" section below explains how it is filled.)

#### 3. Done Check (5 Min)
Run ingestion and check the row count in Postgres:
```bash
docker compose exec -T api python scripts/reingest_sops.py
docker compose exec -T db psql -U postgres -d triage -c "SELECT COUNT(*) FROM sop_chunks;"
```
* **Pass Criteria:** The script prints one JSON line with `"status": "ingested"` and `chunk_count` equal to the parsed SOP chunk count; the SQL count matches; zero errors.

#### 4. Updating SOPs Later (Re-Ingest + Version Stamp)
* **Everyday Analogy:** Re-ingest is restocking a shelf: new/edited sections replace old copies, sections no longer in the files are thrown out, and a dated fingerprint label is written so anyone can say which shelf version was used.
* `ingest_sops(force=False)` runs in **one transaction** under `pg_advisory_xact_lock` (so two runs cannot interleave):
  1. Parse `docs/sops/*.md` and compute `compute_corpus_hash(chunks)` = sha256 over sorted `chunk_id:content` lines.
  2. If the hash equals the latest `sop_versions.corpus_hash` and `force` is false, return `"status": "unchanged"` with **no embedding and no writes**.
  3. Otherwise embed, upsert, `DELETE FROM sop_chunks WHERE chunk_id <> ALL(...)` (removes chunks from deleted sections or deleted files), and insert one `sop_versions` row (`corpus_hash`, `chunk_count`, `embedding_model`, `ingested_at`).
* **Audit stamp:** the worker stores `triage_result.sop_version` = first 12 chars of the latest `corpus_hash` (null-safe) when it persists a triage result, so any decision can name the SOP corpus it used.
* **One command, three modes** (`scripts/reingest_sops.py` prints a single-line JSON summary):
  ```bash
  docker compose exec -T api python scripts/reingest_sops.py           # sync if changed; exit 0
  docker compose exec -T api python scripts/reingest_sops.py --check   # no writes; exit 0 fresh, 1 stale, 2 error
  docker compose exec -T api python scripts/reingest_sops.py --force   # re-embed + version row even if unchanged
  ```
* **Automation hook (not built yet):** a file watcher, cron job, or CI step only needs to call this script — unchanged files do nothing, the advisory lock makes overlapping calls safe, and exit codes/JSON give the scheduler its signal. Today nothing runs automatically: if you edit an SOP and forget to re-run the script, the database keeps serving the old text (run `--check` to detect drift).
* **Deliberately skipped:** per-chunk hashing to re-embed only changed sections (20 chunks embed in < 1 s; revisit above ~1000 chunks or 5 s). Note a full re-embed is what you want after changing `embedding_model`.

---

### Day 10: Hybrid Search Combining `pgvector` + BM25 Keyword Search (`RRF`)

#### 1. Plain-English Mini-Lesson (15 Min)
* **Why Pure Vector Search Fails in Enterprises:** If a user types `"Check SOP-202 rules"`, vector embeddings treat `"SOP-202"` as a generic code and often rank it below general policy paragraphs. Conversely, keyword search (`tsvector`) nails `"SOP-202"` instantly, while vector search nails synonyms like `"freezer got too warm"` -> `"thermal excursion"`.
* **Reciprocal Rank Fusion (RRF):** We run both searches inside one SQL query and combine their ranks using the standard RRF formula:
  `rrf_score = (1.0 / (60 + vector_rank)) + (1.0 / (60 + keyword_rank))`
  Documents that rank well in either—or both—float straight to #1.

#### 2. Build It Yourself — Micro-Steps (40 Min)
1. In `app/rag.py`, write `hybrid_search(query: str, top_k: int = 3) -> list[dict]`.
2. Embed `query` using `list(embedder.embed([query]))[0].tolist()`.
3. Write a SQL query using two Common Table Expressions (`WITH`):
   * `vec_search`: selects `chunk_id, ROW_NUMBER() OVER (ORDER BY embedding <=> %s::vector) AS v_rank` from `sop_chunks` (limit 10).
   * `kw_search`: selects `chunk_id, ROW_NUMBER() OVER (ORDER BY ts_rank(tsv, plainto_tsquery('english', %s)) DESC) AS k_rank` from `sop_chunks` where `tsv @@ plainto_tsquery('english', %s)` (limit 10).
   * Join both CTEs onto `sop_chunks` using `LEFT JOIN`, compute `COALESCE(1.0/(60 + v_rank), 0) + COALESCE(1.0/(60 + k_rank), 0) AS rrf_score`, and return the top `top_k` rows (`chunk_id`, `sop_id`, `section`, `content`, `rrf_score`).

#### 3. Done Check (5 Min)
Test both an exact SOP ID query and a plain-English symptom query:
```bash
docker compose exec api python -c "from app.rag import hybrid_search; print(hybrid_search('SOP-202')[0]['sop_id']); print(hybrid_search('freezer unit temperature rose above 8 degrees')[0]['sop_id'])"
```
* **Pass Criteria:** Both queries print `SOP-202` as the #1 result.

---

### Day 11: Measuring Retrieval Accuracy (`Recall@3` Benchmark Script)

#### 1. Plain-English Mini-Lesson (15 Min)
* **Everyday Analogy:** Before blaming an LLM for wrong answers, check whether your search engine actually handed it the right page! **Recall@3** simply asks: *"Out of 10 test questions, how many times did the right SOP appear in the top 3 search results?"*

#### 2. Build It Yourself — Micro-Steps (40 Min)
1. Create `scripts/test_rag.py` containing a list of 10 `(query, expected_sop_id)` pairs—5 using exact codes/terms and 5 using natural everyday phrasing.
2. Loop over all 10 pairs, call `hybrid_search(query, top_k=3)`, check if `expected_sop_id` is in `[r["sop_id"] for r in results]`, and print `PASS` or `FAIL` per query plus the final `Recall@3` percentage.
3. If any query misses, enrich the wording or headings in that SOP markdown file and re-run `ingest_sops()`.

#### 3. Done Check (5 Min)
Run `docker compose exec api python scripts/test_rag.py` and confirm **10/10 (100%) Recall@3**.

---

### Day 12: Building a Scoped MCP Tool Server (`FastMCP`)

#### 1. Plain-English Mini-Lesson (15 Min)
* **Everyday Analogy:** **Model Context Protocol (MCP)** is like a universal USB-C port for AI models. Instead of giving an LLM raw SQL access to your database (where it might accidentally run `DROP TABLE`), you build an **MCP Server** exposing 3 narrow, read-only "buttons" (`@mcp.tool()`). The LLM can only press those 3 buttons.
* **Official Python SDK Pattern:**
  ```python
  from mcp.server.fastmcp import FastMCP
  mcp = FastMCP("AuditTriageTools")

  @mcp.tool()
  def my_tool(arg: str) -> dict:
      """Clear docstring telling the AI when to use this tool."""
      ...
  ```

#### 2. Build It Yourself — Micro-Steps (40 Min)
1. Open `app/mcp_server.py` and initialize `mcp = FastMCP("AuditTriageTools")`.
2. Implement 3 narrow, read-only tools decorated with `@mcp.tool()`:
   * `search_sop_policy(query: str) -> list[dict]`: calls `hybrid_search(query, top_k=3)` and returns matching SOP chunks.
   * `get_service_sla_stats(service_name: str) -> dict`: queries Postgres `tickets` for total ticket count and `HIGH`/`CRITICAL` ticket count for `service_name` over the past 30 days.
   * `check_duplicate_tickets(service_name: str) -> list[dict]`: queries the 3 most recent open tickets (`status != 'EXECUTED'`) for `service_name`.
3. Add `if __name__ == "__main__": mcp.run()` at the bottom so the server runs over standard input/output (`stdio`).

#### 3. Done Check (5 Min)
Verify the module imports and registers all 3 tools cleanly:
```bash
docker compose exec api python -c "import asyncio; from app.mcp_server import mcp; print(asyncio.run(mcp.list_tools()))"
```
* **Pass Criteria:** Prints the JSON schemas for `search_sop_policy`, `get_service_sla_stats`, and `check_duplicate_tickets`.

---

### Day 13: Connecting Your Worker as an MCP Client

#### 1. Plain-English Mini-Lesson (15 Min)
* **Everyday Analogy:** On Day 12 you built the tool shed (`mcp_server.py`). Today you build the **MCP Client** inside `app/agent.py`—it opens the tool shed over `stdio`, asks what tools exist, invokes them for an incoming ticket, and records every tool output into `audit_events` so auditors can verify what facts the AI saw.

#### 2. Build It Yourself — Micro-Steps (40 Min)
1. Open `app/agent.py` and import `ClientSession`, `StdioServerParameters`, and `stdio_client` from `mcp` / `mcp.client.stdio`.
2. Write an async function `gather_mcp_context(ticket_id: str, service_name: str, description: str) -> dict`:
   * Configure `server_params = StdioServerParameters(command="python", args=["-m", "app.mcp_server"])`.
   * Inside `async with stdio_client(server_params) as (read, write): async with ClientSession(read, write) as session:`:
     * Call `await session.initialize()`.
     * Call `sop_res = await session.call_tool("search_sop_policy", {"query": f"{service_name}: {description}"})`.
     * Call `sla_res = await session.call_tool("get_service_sla_stats", {"service_name": service_name})`.
     * Call `dup_res = await session.call_tool("check_duplicate_tickets", {"service_name": service_name})`.
   * Return a clean dictionary combining all three tool results.
3. Log a `CONTEXT_GATHERED` row in `audit_events` with the retrieved SOP IDs and SLA stats.

#### 3. Done Check (5 Min)
Run an async test command inside your container:
```bash
docker compose exec api python -c "import asyncio; from app.agent import gather_mcp_context; print(asyncio.run(gather_mcp_context('00000000-0000-0000-0000-000000000000', 'cold-chain', 'Freezer temperature above 8C')))"
```
* **Pass Criteria:** Prints the retrieved `SOP-202` policy text and SLA stats returned over the MCP protocol.

---

### Day 14: Week 2 Milestone & Free Anthropic MCP Certificate

#### 1. Plain-English Mini-Lesson (15 Min)
* **Career Leverage:** Because you just built a real MCP server and client from scratch in Python, you can now breeze through **Anthropic Academy's free Model Context Protocol (MCP) developer guide** (`anthropic.com/academy`) and earn an official credential to pair with your Week 2 Git tag.

#### 2. Build It Yourself — Micro-Steps (40 Min)
1. Review your `app/rag.py`, `app/mcp_server.py`, and `app/agent.py` code to ensure clean docstrings and zero hardcoded secrets.
2. Complete **Anthropic Academy's free MCP reading/interactive track** (`anthropic.com/academy`).
3. Commit and tag your Week 2 milestone:
   ```bash
   git add .
   git commit -m "feat: week 2 hybrid pgvector+bm25 RAG and scoped MCP tool server"
   git tag v0.2-week2
   ```

#### 3. Done Check (5 Min)
Run `git tag` to confirm both `v0.1-week1` and `v0.2-week2` are recorded in your repository.

---

> **Next Up:** Reply **"Go Part 2B"** to generate `Handbook_Part2B_Days15_to_28_PlainEnglish.md` covering **Days 15–28** (Deterministic State Machine, Pydantic Retries, HITL `/approve`, Prompt-Injection Guardrails, Prometheus Metrics, 429 Failover, Golden Eval Gate, and Career Launch) in the exact same zero-jargon style!
