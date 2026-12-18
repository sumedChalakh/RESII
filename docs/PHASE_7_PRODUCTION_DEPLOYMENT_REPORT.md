# RESII — Phase 7 Neon Production Deployment Report

**Deployment Date:** `2026-12-19` (`2026-12-19T01:58` – `03:09` IST)  
**Repository Path:** `E:\SUMED_DATA\Rezifi`  
**Authoritative Production Database:** Neon PostgreSQL `18.7` — Project `tiny-lake-39580560` (`my-first-project`), Branch `br-cool-thunder-bix9t77y` (`production`), Region `aws-ap-southeast-1`, Database `neondb` (`ep-winter-wind-bibddzko.c-5.ap-southeast-1.aws.neon.tech`)  
**Deployment Status:** **`PHASE 7 PRODUCTION DEPLOYMENT SUCCESSFUL`**

---

## 1. Neon Backup & Recovery Verification

1. **Pre-Deployment Quiescence Check:** Confirmed `0` local `uvicorn`/`vite`/worker listeners on ports `8100`/`5173` and `0` worker processes before backup and migrations.
2. **Persistent Neon Snapshot Created:**
   - Snapshot ID: `snap-twilight-brook-biv272g6` (`name: pre-phase7-neon-deploy-20261219`, `source_branch_id: br-cool-thunder-bix9t77y`, `created_at: 2026-12-18T20:29:25Z`, `manual: true`).
3. **Custom-Format `pg_dump` Backup Created & Verified:**
   - Tool: Official PostgreSQL `18.7` `pg_dump` / `pg_restore` (matching Neon's `PostgreSQL 18.7` engine).
   - File: `E:\SUMED_DATA\Rezifi\data\backups\neon_pre_phase7_20261219_021116.dump`
   - Size: `12,345,228` bytes
   - SHA-256: `eae4159938122d4fb5a2ae5b775c5d4f5c234ada88274ec7f39e20d6c512199a`
   - Verification (`pg_restore --list`): **`212` TOC entries**, exit code `0`.
4. **Restoration Procedure (Not Executed — Preserved as Recovery Point):**
   - Provider restore: create a new branch from snapshot `snap-twilight-brook-biv272g6` or restore via Neon Console/API after explicit authorization.
   - Logical restore: `pg_restore --clean --if-exists --no-owner --no-privileges --dbname="$DATABASE_URL_UNPOOLED" data/backups/neon_pre_phase7_20261219_021116.dump`.
   - Note: Local SQLite files (`data/resii.db` and `data/backups/resii_pre_search_rollout_20261219_014838.db`) are separate local artifacts and were **not** used as production Neon targets.

---

## 2. Migration Conflict Resolution & Startup Safety Fixes

Before touching production `br-cool-thunder-bix9t77y`, every change below was validated against local isolated SQLite tests (`41 passed in 13.80s`) **and** a disposable Neon PostgreSQL `18.7` test branch (`br-broad-mud-bixeft5j`, `test-phase7-deploy-verify`):

1. **Migration Baseline Reconciliation (`31cd2d08a62a -> 313b778d5be3`):**
   - Verified `cover_letters.job_id`, `job_applications.job_id`, and `tailored_resumes.job_id` were already `character varying(512)` on Neon (proving `313b778d5be3` was physically applied prior to the earlier accidental `stamp 31cd2d08a62a`).
   - Restored Alembic revision to `313b778d5be3`.
2. **`d3e4f5a6b7c8` Safe Reconciliation (`api/migrations/versions/d3e4f5a6b7c8_add_job_dedup_audit_table.py` & `api/models.py`):**
   - Preserved the existing `job_dedup_audit` table (and all rows cleanly in tests; `0` rows on Neon) without dropping it.
   - Reconciled missing indexes (checked cleanly via inspector) and added the three missing PostgreSQL `server_default`s (`winner_prev_snapshot -> '{}'::json`, `winner_post_snapshot -> '{}'::json`, `status -> 'applied'::character varying`), matching `JobDedupAuditModel` in `api/models.py`.
3. **Application Startup DDL Guard (`api/db.py:init_db()`):**
   - Restricted `Base.metadata.create_all(bind=target_engine, checkfirst=True)` so it is **never** executed when `alembic_version` exists, in `ENVIRONMENT == "production"`, or on non-SQLite databases (such as Neon PostgreSQL), unless explicitly opted in via `RESII_AUTO_CREATE_TABLES=1`. Fresh dev/test SQLite runs remain unaffected.

---

## 3. Alembic Revisions & Schema Changes Applied

- **Starting Recorded Revision:** `31cd2d08a62a` (true physical baseline verified as `313b778d5be3`)
- **Reconciled Revision:** `313b778d5be3` (`widen_job_applications_job_id`)
- **Migrations Executed:** `f7a8b9c0d1e2` (dialect no-op on PG) -> `a9b8c7d6e5f4` (9 taxonomy/metadata columns + `ix_job_listings_state`) -> `b1c2d3e4f5a6` (dialect no-op on PG) -> `c2d3e4f5a6b7` (4 dedup columns + 3 indexes on `job_listings`, 3 connector health columns on `job_sync_logs`) -> `d3e4f5a6b7c8` (reconciled `job_dedup_audit` server defaults) -> `e4f5a6b7c8d9` (`ix_job_active_facets`)
- **Final Revision (`alembic current`):** **`e4f5a6b7c8d9 (head)`**
- **Schema Diff Verification (`alembic check`):** **`No new upgrade operations detected.`** (`exit 0`, zero unexpected differences across all 38 tables).

---

## 4. Metadata Backfill Results

Executed `backfill_job_metadata(db, batch_size=500)` against `neondb` (`ep-winter-wind-bibddzko`):
- **`status`:** `completed`
- **`processed`:** `11,591` (`10,900` active + `691` inactive)
- **`updated`:** `11,591`
- **`experience_fixed`:** `4,698`
- **`countries_normalized`:** `5,836`
- **`fts_rebuild`:** `{"status": "skipped", "indexed": 0, "backend": "sql_fallback"}` (expected on PostgreSQL)
- **Duration:** `1128.29s` (~18m48s over WAN TLS)
- **Post-backfill integrity:** `users = 1`, `resumes = 1`, `job_applications = 4`, `jobs = [(False, 691), (True, 10900)]` (zero rows deleted or corrupted).

---

## 5. Deduplication Results

1. **Dry-Run Preview (`data/backups/neon_dedup_dry_run_preview.json`):**
   - `active_scanned`: `10,900`
   - `duplicate_groups`: `27`, `duplicates_detected`: `27`, `duplicates_merged`: `0`, `rejected_borderline_count`: `20`
   - Manually inspected all `27` proposed groups (`Greenhouse`/`Lever`/`Ashby` primary ATS winning over `Arbeitnow`/`Jobicy`, plus exact `Arbeitnow`/`Jobicy` cross-aggregator matches across GitLab, Spotify, Stripe, Ashby, Twilio, Supabase, Chainguard, Jamf, Zscaler, TRM Labs, Monzo, ElevenLabs) and verified `0` false positives (`20` distinct-country/requisition pairs rejected cleanly).
2. **Production Execution (`dry_run=False`):**
   - **`merge_batch_id`:** `dedup_6ef5d651a6cd`
   - **`active_scanned`:** `10,900`
   - **`duplicate_groups`:** `27`
   - **`duplicates_detected`:** `27`
   - **`duplicates_merged`:** `27` (`skipped = 0`, `failed = 0`)
   - **`rejected_borderline_count`:** `20`
   - **`job_dedup_audit`:** `[('applied', 27)]`, matching `27` soft-merged `duplicate_merged` rows (`is_active = False`, `canonical_job_id` populated) and reversible via `restore_dedup_merge`.
   - **Immediate post-dedup counts:** `10,873` active, `718` inactive (`11,591` total).

---

## 6. PostgreSQL Search Compatibility Results

- **Dialect Compatibility Fixes Verified on Neon (`PostgreSQL 18.7`):**
  - Updated `_build_sql_filter_clauses` (`api/jobs_engine/search/backend.py`) so non-SQLite PostgreSQL uses `j.is_active IS TRUE`, native `bool` parameters for `is_paid` and `visa_sponsorship`, and a PostgreSQL text-cast `degree_requirements` filter instead of SQLite-only integer/JSON-function syntax.
  - Updated `api/jobs_engine/search/fuzzy.py` to query `WHERE is_active = TRUE` (portable across PostgreSQL & SQLite 3.23+).
  - Updated `api/jobs.py` so token-level typo correction (`run_fuzzy_fallback` -> `correct_search_query`) activates on `SqlFallbackBackend` as well as SQLite FTS5.
- **Measured Search & Filter Verification (Neon `SqlFallbackBackend`):**
  - `"Machine Learning" -Senior`: `418`–`419` matches (`SqlFallbackBackend`)
  - `Machne Learning` typo fallback: **`fuzzy_used = True`**, corrected to `'machine Learning'` (`884` matches)
  - `experience_levels=['internship'], country='India'`: `17` matches post-backfill
  - `is_paid=True, visa_sponsorship=True` and `degree_requirements=['bachelor'], function_ids=['AI_ML']`: executed cleanly with zero SQL type errors.
- **Honest SQLite vs PostgreSQL Differences (Remaining Limitations):**
  - Neon (`neondb`) currently runs **`SqlFallbackBackend`** (SQL `LIKE` filtering + `correct_search_query` typo correction + Python `rank_candidates` scoring when personalized), **NOT** SQLite FTS5 BM25 or SQLite trigram matching.
  - PostgreSQL `tsvector` + GIN indexes + `pg_trgm` remain **not installed/implemented** (`pg_extension` = `plpgsql` only) in order to preserve the Phase 7 schema contract (`e4f5a6b7c8d9` head). Broad keyword queries over Neon (`~600ms–4000ms` over WAN) are therefore slower and rank unpersonalized keyword results by recency rather than full-text BM25 weight until PostgreSQL `tsvector`/`pg_trgm` is added in a future phase.

---

## 7. Frontend Build, Live Smoke Tests & Service Health

1. **Frontend Production Build (`npm --prefix web run build`):**
   - `tsc && vite build` exited `0`, transforming `1,523` modules in `3.63s` (`web/dist/assets/JobsFeedPage-N_Sne7_Y.js`).
2. **Services Started & Healthy:**
   - Backend API: `uvicorn api.main:app --host 127.0.0.1 --port 8100` (`GET /api/health` -> `200`, `status: "healthy"`, `database: "online"`, `storage: "writable"`). Live scheduler synced `ashby` cleanly (`60` fetched, `2` newly inserted, `58` updated, `0` errors), bringing live active jobs from `10,873` to `10,875`.
   - Frontend server: Vite dev/proxy server running on `http://127.0.0.1:5173`.
3. **API, Auth, CSRF & Tracking Smoke Tests (`LIVE_NEON_SMOKE_TESTS_PASSED`):**
   - Verified `/api/health`, `/api/jobs/count` (`10875`), `/api/jobs/taxonomy`, `/api/jobs/feed` (`"Machine Learning" -Senior` -> `418` hits, anonymous `match_percentage is None`, `Machne Learning` -> `fuzzy_used=True`, `experience_levels=internship&country=India&sort_by=newest` -> `17` hits), and `/api/jobs/detail/{id}`.
   - Registered an ephemeral smoke account (`smoke_*@example.com`), verified `/api/auth/login` + `/api/auth/get-session`, verified CSRF `403` without `X-CSRF-Token`, created a smoke application (`app_1f1c0750`), verified `exclude_applied=true` hid the job, deleted the application via `DELETE` + `GET /api/jobs/applications` absence check (`SMOKE_CLEANUP_VERIFIED_DELETED`), and deleted the ephemeral smoke account (`SMOKE_USER_DELETED_CLEANLY`).
4. **Playwright Headless Chromium Verification (`PLAYWRIGHT_AUTHENTICATED_NEON_JOBS_OK`):**
   - Unauthenticated `/jobs` redirected cleanly to `/login` (`0` console errors, `0` HTTP `>= 400`).
   - Authenticated smoke session loaded `http://127.0.0.1:5173/jobs` displaying `Upload Resume to Match`, `Filters`, and `Hide Applied` with **`0` console errors** and **`0` HTTP `>= 400` errors**, followed by clean smoke account deletion.

---

## 8. Final Production Database State (`Stage 10` Verified Read-Only)

- **Host / DB:** `ep-winter-wind-bibddzko.c-5.ap-southeast-1.aws.neon.tech` / `neondb` (`br-cool-thunder-bix9t77y`)
- **Alembic Version:** `e4f5a6b7c8d9 (head)` (`alembic check`: `0` diffs)
- **`job_dedup_audit` Defaults Verified:** `status` (`'applied'::character varying`), `winner_prev_snapshot` (`'{}'::json`), `winner_post_snapshot` (`'{}'::json`), all `NOT NULL`
- **Active / Inactive Jobs:** `10,875` active (`10,900 - 27 merged + 2 live Ashby sync`), `718` inactive (`691 + 27 merged`), `11,593` total
- **Existing User / Resume / Application Preservation:** `users = 1`, `resumes = 1` (`document IS NOT NULL` OK), `job_applications = 4`, **`0` FK orphans** across `resumes`, `job_applications`, and `job_listings.company_id`.
- **Backup & Disposable Test Branch Note:**
  - Production snapshot `snap-twilight-brook-biv272g6` and `data/backups/neon_pre_phase7_20261219_021116.dump` are preserved.
  - Disposable test branch `br-broad-mud-bixeft5j` (`test-phase7-deploy-verify`) remains available in Neon for review/manual deletion when no longer needed (not auto-deleted without explicit `delete_branch` approval).
