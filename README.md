# RESII — AI-Powered Career Platform

RESII is an enterprise-grade AI career platform engineered to help job seekers beat modern ATS (Applicant Tracking System) filtering algorithms through intelligent resume analysis, real-time tree editing, targeted job description tailoring, automated job application pipelines, and gamified progress tracking.

---

## Architecture Overview

```mermaid
flowchart TB
    subgraph Client Layer
        Browser["User Browser"]
        Ext["RESII Chrome Extension"]
    end

    subgraph Edge / Gateway Layer
        Caddy["Caddy 2 Reverse Proxy\n(resii.local / app.resii.local / api.resii.local)"]
    end

    subgraph Service Layer
        SPA["/web: React 18 + TS + Vite SPA\n(app.resii.com)"]
        MKT["/marketing: Next.js App Router\n(resii.com)"]
        API["/api: FastAPI Python Service\n(api.resii.com)"]
    end

    subgraph Data & Storage
        DB[(PostgreSQL / SQLite Database)]
        Cache[(Redis Cache)]
        S3[(S3 / MinIO Resume Storage)]
    end

    Browser --> Caddy
    Ext --> Caddy
    Caddy -->|Host: app.resii.com| SPA
    Caddy -->|Host: resii.com| MKT
    Caddy -->|Host: api.resii.com| API
    API --> DB
    API --> Cache
    API --> S3
```

---

## Directory Structure

```
├── /web            # React 18 + TypeScript + Vite SPA (18 pages)
├── /marketing      # Next.js App Router Marketing Site
├── /api            # FastAPI (Python 3.12) REST API + Alembic + Jobs Engine
├── /extension      # Manifest V3 Browser Extension (12 ATS/form adapters)
├── /docs           # Architecture, audit, configuration & progress reports
└── /infra          # Docker Compose, Caddyfile, and environment configs
```

---

## Current Capabilities & Completed Milestones

1. **Web SPA (`/web` — 18 Pages):**
   - Lazy-loaded React 18 + TypeScript + Vite application (`web/src/pages/`) covering Dashboard, Resume Tree Editor, ATS Keep/Check, AI Tailoring, Jobs Feed (`JobsFeedPage.tsx` + `web/src/utils/jobSearch.ts` with Simplify-style query syntax hints, history, multi-select Advanced Filters, `Hide Applied`, honest score breakdown, and source attribution), Job Tracker, Auto-Apply, Billing, Season/XP, Account & Privacy Controls, and Email/Password Recovery flows.
   - Design system tokens in `web/src/styles/tokens.css` with dark theme support (`[data-theme="dark"]`).

2. **FastAPI Backend, AI Engine & Document Pipeline (`/api`):**
   - Modular REST API with Alembic migrations (`api/migrations/env.py`, `api/migrations/versions/`), startup DDL guard in `api/db.py` (`init_db` defers schema DDL to Alembic in production, on PostgreSQL, and on Alembic-tracked databases), unified port configuration (`8100`/`PORT`), FastAPI `lifespan` lifecycle hooks, and unified UTC helpers (`api/timeutil.py`).
   - Resume ingestion, layout/ATS scoring, immutable original resume preservation, DOCX/PDF export, and AI tailoring/cover-letter generation with explicit user consent (`ai_consent_at`) and PII minimization (`minimize_ledger_for_llm`, `strip_pii_from_text`).
   - Stripe billing integration with DB-backed webhook idempotency and timestamp tolerance checks.

3. **Multi-Source Job Discovery & Intelligent Search Engine (`/api/jobs_engine`, `/api/jobs.py`):**
   - **Search, Query Understanding & Ranking (`api/jobs_engine/search/`, `api/jobs_engine/taxonomy.py`, `api/policy/matching.py`):** Safe Simplify-style query parsing (`query_parser.py` — phrases, `-exclusions`, `AND`/`OR`), deterministic intent extraction (`intent.py`), centralized skill/function/industry taxonomy (`taxonomy.py`), multi-backend retrieval (`backend.py` — weighted BM25 SQLite FTS5 + trigram fallback on SQLite; SQL fallback with PostgreSQL boolean/JSON filters on Neon), typo-tolerant fallback (`fuzzy.py`), multi-component explainable ranking (`ranker.py`), and a 108-query relevance evaluation harness (`evaluation.py`).
   - **Ingestion, Backfill & Cross-Source Deduplication (`api/jobs_engine/normalizer.py`, `backfill.py`, `dedup.py`, `service.py`):** Idempotent metadata backfill (`backfill.py`), write-time and batch cross-source deduplication with durable reversible snapshots in `job_dedup_audit` (`dedup.py`, `POST /api/jobs/dedup/restore`), and health metrics (`GET /api/jobs/connectors/health`).
   - **Hardened Connectors (`api/jobs_engine/connectors/`):** Base retry/backoff (`base.py`), `greenhouse.py`, `lever.py`, `ashby.py`, `smartrecruiters.py` (with pagination & detail enrichment), `workable.py`, `remotive.py`, `arbeitnow.py`, `jobicy.py`, `adzuna.py`, and gated `linkedin.py`, with SSRF validation, source attribution back-links, and distributed DB sync leases.

4. **Security, Account Lifecycle & Privacy (GDPR / India DPDP):**
   - Cookie-based session auth (`HttpOnly`, `SameSite=Lax`, `Secure`), Argon2id password hashing, constant-time `hmac.compare_digest` secret verification, and DB-backed Google OAuth state.
   - Password reset (`auth_tokens`), configurable email verification (`REQUIRE_EMAIL_VERIFICATION`), active session listing & revocation, bounded ZIP data export (`GET /api/account/export`), and atomic account deletion (`POST /api/account/delete`).
   - Typed Pydantic configuration (`api/config.py`), DB-backed business data/seeding (`api/seed/`, `api/repositories/`), and strict hardcoded-value auditing (`scripts/scan_hardcoded.py --strict`).

5. **MV3 Browser Extension (`/extension`):**
   - Human-supervised, strictly **fill-only** autofill assistant (`extension/src/content/submit-guard.ts` blocks automated form submission).
   - 12 form adapters (`Greenhouse`, `Lever`, `Workday`, `SmartRecruiters`, `LinkedIn`, `Cornerstone`, `Google`, `Microsoft`, `Google Forms`, `Microsoft Forms`, and `Generic` with Open Shadow DOM & `position: fixed` modal support), covering 38+ ATS host patterns (`extension/ats_hosts.json`).
   - Hardened pairing lockout/backoff, throttled token tracking, device revocation, and TTL-bounded local storage (`buildMinimalStorageCache`).

6. **Infrastructure (`/infra`):**
   - `docker-compose.yml` with non-root Dockerfiles and healthchecks for Caddy, FastAPI, Web SPA, Next.js, PostgreSQL, and Redis.
   - `Caddyfile` for local reverse proxy routing and `.env.example` configuration template.

---

## Running the Application Locally

### Option A: Run directly in terminal

1. **Backend (FastAPI):**
   ```bash
   python -m uvicorn api.main:app --reload --port 8100
   ```
   API interactive docs will be available at: [http://localhost:8100/docs](http://localhost:8100/docs)

2. **Frontend SPA (Vite + React):**
   ```bash
   npm --prefix web run dev
   ```
   SPA will run at: [http://localhost:5173](http://localhost:5173)

3. **Marketing Site (Next.js):**
   ```bash
   npm --prefix marketing run dev
   ```
   Marketing site will run at: [http://localhost:3000](http://localhost:3000)

4. **Browser Extension (MV3):**
   ```bash
   npm --prefix extension test
   npm --prefix extension run build
   ```
   Load the unpacked `extension/dist/` folder in Chrome/Brave (`chrome://extensions` with Developer Mode enabled).

### Option B: Run with Docker Compose

```bash
docker compose -f infra/docker-compose.yml up --build
```

---

## Database Architecture & Migrations

- **Authoritative Production Database:** Neon PostgreSQL (`neondb`, configured via `DATABASE_URL` and `DATABASE_URL_UNPOOLED` in `.env`), managed via Alembic through revision `e4f5a6b7c8d9`.
- **Local / Test SQLite Mode:** `data/resii.db` (`DATABASE_URL=sqlite:///./data/resii.db`) for local offline development; isolated temporary SQLite databases are enforced by `api/tests/conftest.py` during tests.
- **Phase 2–7 Search & Dedup Migrations (`api/migrations/versions/`):**
  - `f7a8b9c0d1e2_add_job_listings_fts5.py` — SQLite FTS5 virtual table and sync triggers
  - `a9b8c7d6e5f4_add_job_taxonomy_and_metadata_fields.py` — Job taxonomy, normalized skills, and posting metadata columns
  - `b1c2d3e4f5a6_add_job_listings_trigram.py` — SQLite trigram virtual table and sync triggers
  - `c2d3e4f5a6b7_add_dedup_and_connector_health_fields.py` — Canonical identity/provenance and connector telemetry columns
  - `d3e4f5a6b7c8_add_job_dedup_audit_table.py` — Idempotent `job_dedup_audit` table and reversible merge defaults
  - `e4f5a6b7c8d9_add_search_facet_composite_index.py` — Composite facet index `ix_job_active_facets`
- Any root-level `rezifi.db` file is an obsolete placeholder and should not be used.

---

## Verification & Documentation

- **Detailed Progress Report:** [docs/RESII_PROGRESS_REPORT.md](docs/RESII_PROGRESS_REPORT.md)
- **Phase 7 Search Rollout & Recovery Docs:**
  - [docs/PHASE_7_DEPLOYMENT_AND_RECOVERY_RUNBOOK.md](docs/PHASE_7_DEPLOYMENT_AND_RECOVERY_RUNBOOK.md)
  - [docs/PHASE_7_PRODUCTION_READINESS_AUDIT.md](docs/PHASE_7_PRODUCTION_READINESS_AUDIT.md)
  - [docs/PHASE_7_OPERATOR_EXECUTION_PACKAGE.md](docs/PHASE_7_OPERATOR_EXECUTION_PACKAGE.md)
  - [docs/NEON_PRODUCTION_MIGRATION_RECONCILIATION.md](docs/NEON_PRODUCTION_MIGRATION_RECONCILIATION.md)
  - [docs/PHASE_7_PRODUCTION_DEPLOYMENT_REPORT.md](docs/PHASE_7_PRODUCTION_DEPLOYMENT_REPORT.md)
- **Configuration Reference:** [docs/CONFIGURATION.md](docs/CONFIGURATION.md)
- **Hardcoded Values Check:** `python scripts/scan_hardcoded.py --strict`
- **Search, Migration & Dedup Tests:**
  ```bash
  python -m pytest api/tests/test_alembic_baseline.py api/tests/test_phase2_search_foundation.py api/tests/test_phase3_filters_and_taxonomy.py api/tests/test_phase4_relevance_and_ranking.py api/tests/test_phase5_dedup_and_connectors.py api/tests/test_phase6_frontend_integration.py api/tests/test_phase7_evaluation_and_perf.py -v
  ```
- **Job Connector Tests:** `python -m pytest api/tests/test_jobs_real.py -v`
- **Extension Tests:** `npm --prefix extension test`

