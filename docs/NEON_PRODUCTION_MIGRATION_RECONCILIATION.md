# RESII — Neon PostgreSQL Production Migration Reconciliation Report

**Report Date:** `2026-12-19`  
**Audit Mode:** Strictly Read-Only (`SET TRANSACTION READ ONLY`; zero DB or schema mutations performed)  
**Authoritative Production Database:** Neon PostgreSQL `18.7` — Project `tiny-lake-39580560` (`my-first-project`), Branch `br-cool-thunder-bix9t77y` (`production`), Region `aws-ap-southeast-1`, Database `neondb` (`95,084,544` bytes logical size)  
**Non-Authoritative Local DB:** `data/resii.db` (SQLite — separate local copy, not production source of truth)

---

## 1. Executive Summary & Current Revision Status

- **Prior Neon Alembic Revision:** `313b778d5be3` (`widen_job_applications_job_id`)
- **Current Neon Alembic Revision (post unintended stamp):** `31cd2d08a62a` (`add_extension_device_label_and_pairing_attempts`)
- **Failed Upgrade Step:** `c2d3e4f5a6b7 -> d3e4f5a6b7c8` (`add_job_dedup_audit_table`)
- **Exact Error:** `psycopg2.errors.DuplicateTable: relation "job_dedup_audit" already exists`
- **Transaction Rollback Verification:** Confirmed **100% rolled back**. PostgreSQL wrapped the `upgrade head` run in a single DDL transaction (`Will assume transactional DDL`); zero columns/indexes from `a9b8c7d6e5f4` or `c2d3e4f5a6b7` were committed. Only the separate earlier `alembic stamp 31cd2d08a62a` invocation persists in `alembic_version`.
- **Compare-Metadata Drift (`Base.metadata` vs live `neondb`):** Exactly **21 pending schema diffs** (all in `job_listings` and `job_sync_logs`), zero unrelated table diffs.

---

## 2. Read-Only Neon Physical Schema Inventory

### 2.1 Database Counts & Search Environment
- **PostgreSQL Engine:** `PostgreSQL 18.7`
- **Installed Extensions:** `[('plpgsql', '1.0')]` (neither `pg_trgm` nor custom full-text triggers/functions are installed; `triggers = []`, `pg_functions = []`)
- **Runtime Search Backend on PostgreSQL:** `SqlFallbackBackend` (`api/jobs_engine/search/backend.py:1303`), which falls back to SQL `LIKE` matching (`is_sqlite=False`) rather than SQLite FTS5/trigram or Postgres `tsvector`/`pg_trgm`
- **Active / Inactive Jobs:** `10,900` active (`is_active=True`), `691` inactive (`is_active=False`), `11,591` total
- **Applications (`job_applications`):** `4` rows
- **`job_dedup_audit`:** **`0` rows** (`[]` status breakdown)
- **`job_sync_logs`:** `108` rows
- **`users` / `resumes`:** `1` user, `1` resume
- **Public Tables (`38` application tables + `alembic_version`):**
  `ai_provider_settings`, `ai_usage_logs`, `alembic_version`, `auth_tokens`, `auto_apply_preferences`, `badge_definitions`, `candidate_facts`, `companies`, `cover_letters`, `extension_pairing_codes`, `extension_tokens`, `job_applications`, `job_dedup_audit`, `job_listings`, `job_sync_locks`, `job_sync_logs`, `job_verifications`, `managed_files`, `oauth_accounts`, `oauth_states`, `plan_quotas`, `plans`, `public_checks`, `resumes`, `saved_searches`, `season_rules`, `seed_versions`, `sessions`, `stripe_events`, `submission_history`, `tailor_events`, `tailor_reviews`, `tailored_resumes`, `template_catalog`, `user_billing`, `user_preferences`, `user_profiles`, `user_seasons`, `users`.

### 2.2 Detailed Verification of Key Tables & Constraints

| Table | Verified Physical Structure on Neon (`neondb`) | Search / Migration Status |
|---|---|---|
| `alembic_version` | PK `version_num VARCHAR(32) NOT NULL`, value `['31cd2d08a62a']` | **Stale** — physically behind actual schema (`313b778d5be3` is applied; `job_dedup_audit` pre-created). |
| `job_listings` | **32 baseline columns only**, PK `id`, `company_id -> companies(id) ON DELETE SET NULL`, `uq_job_source_external_id (source_name, external_job_id)`, 16 standard btree indexes (`ix_job_active_posted`, `ix_job_company_title`, `ix_job_country_workplace`, etc.). Zero triggers, zero `tsvector`/`pg_trgm` indexes. | **Missing 13 columns + 5 indexes** from `a9b8c7d6e5f4`, `c2d3e4f5a6b7`, and `e4f5a6b7c8d9`. ⚠️ Note: `SqlFallbackBackend.fetch_candidates` selects `_PROJ_COLS` (including `state`, `functions`, `canonical_job_id`), which do not yet exist in `neondb`. |
| `job_applications` | `14` columns; `job_id` is `character varying(512)` nullable; PK `id`; `ix_job_applications_user_id`; FK `user_id -> users(id) ON DELETE CASCADE` (no FK to `job_listings`). | Up to date with `313b778d5be3` (`VARCHAR(512)` verified on `cover_letters.job_id`, `job_applications.job_id`, and `tailored_resumes.job_id`). |
| `job_sync_logs` | `11` baseline columns only (`id`, `source_name`, `company_id`, `started_at`, `completed_at`, `jobs_fetched`, `jobs_inserted`, `jobs_updated`, `jobs_deactivated`, `status`, `error_message`), PK `id`, `ix_job_sync_logs_source_name`. | **Missing 3 columns** from `c2d3e4f5a6b7` (`duplicates_detected`, `rate_limit_responses`, `error_count`). |
| `job_dedup_audit` | `15` columns (`id`, `merge_batch_id`, `winner_id`, `loser_id`, `reason`, `confidence`, `loser_prev_is_active`, `loser_prev_verification_status`, `loser_prev_canonical_job_id`, `loser_prev_updated_at`, `winner_prev_snapshot JSON NOT NULL`, `winner_post_snapshot JSON NOT NULL`, `status VARCHAR(32) NOT NULL`, `merged_at`, `reverted_at`), PK `id`, 4 indexes (`merge_batch_id`, `winner_id`, `loser_id`, `status`), **0 rows**. | **Conflicts with `d3e4f5a6b7c8`** AND **`column_default = NULL`** on `winner_prev_snapshot`, `winner_post_snapshot`, and `status` (missing Alembic's `server_default`s). |
| `extension_tokens` | `11` columns including `revoked_at VARCHAR(64)` and `device_label VARCHAR(128)`; PK `id`, unique `ix_extension_tokens_token_hash`, `ix_extension_tokens_user_id`, FK `user_id -> users(id) ON DELETE CASCADE`. | Up to date with `9c9928b06a3a` & `31cd2d08a62a`. |
| `extension_pairing_codes` | `8` columns including `failed_attempts INTEGER NOT NULL` and `locked_until DOUBLE PRECISION`; PK `id`, `ix_extension_pairing_codes_code_hash`, `ix_extension_pairing_codes_user_id`, FK `user_id -> users(id) ON DELETE CASCADE`. | Up to date with `31cd2d08a62a`. |
| `managed_files`, `resumes`, `sessions` | `managed_files.is_immutable NOT NULL`, `resumes.original_page_count NOT NULL`, `sessions` index `ix_sessions_revoked_last_active` present. | **Zero legacy diffs** (`3808f90d8109` alignment already applied cleanly on Neon). |

---

## 3. Audit of Unintended Stamp (`313b778d5be3 -> 31cd2d08a62a`)

- **What happened:** The rollout command executed `python -m alembic stamp 31cd2d08a62a` before checking `alembic current` against Neon. Because Neon was previously at **`313b778d5be3`**, Alembic moved the recorded revision **backward** by one step (`313b778d5be3 -> 31cd2d08a62a`).
- **Physical verification of `31cd2d08a62a` and `313b778d5be3`:**
  - Every schema requirement from `87ebdf484586` through `31cd2d08a62a` is physically satisfied on Neon.
  - Revision **`313b778d5be3`** (`widen_job_applications_job_id`) is **also** physically satisfied (`cover_letters.job_id`, `job_applications.job_id`, and `tailored_resumes.job_id` are all `character varying(512)`), even though `alembic_version` currently hides it by sitting at `31cd2d08a62a`.
  - No migrations prior to `313b778d5be3` were skipped physically.
- **Re-applying `31cd2d08a62a -> 313b778d5be3` during failed upgrade:** Because `313b778d5be3` alters `varchar(64) -> varchar(512)` (already `512`) and rolled back with the failed `upgrade head` transaction, that revision step remains unrecorded in `alembic_version` (`31cd2d08a62a`) until stamped/upgraded cleanly.

---

## 4. Exact Duplicate-Table Conflict Analysis (`job_dedup_audit`)

1. **Origin of the pre-existing `job_dedup_audit` table:**
   - Migration `d3e4f5a6b7c8_add_job_dedup_audit_table.py` creates `job_dedup_audit` with `server_default=sa.text("'{}'")` on `winner_prev_snapshot` & `winner_post_snapshot`, and `server_default=sa.text("'applied'")` on `status`.
   - Conversely, `JobDedupAuditModel` in `api/models.py` declares Python ORM `default=dict` / `default="applied"` with **no `server_default`**.
   - On Neon, `information_schema.columns` shows **`column_default = NULL`** on `winner_prev_snapshot`, `winner_post_snapshot`, and `status`.
   - `api/db.py:init_db()` (line 331) executes `Base.metadata.create_all(bind=target_engine, checkfirst=True)` on application startup. When code containing `JobDedupAuditModel` started against Neon, `create_all()` created the brand-new table `job_dedup_audit` (plus its 4 indexes) out-of-band before `alembic upgrade` ran, while skipping missing *columns* on pre-existing `job_listings` and `job_sync_logs` (`checkfirst=True` never alters existing tables).
2. **Equivalence Assessment:**
   - **Not identical to `d3e4f5a6b7c8`**: Column names, types, nullability, PK, and 4 secondary indexes match, **except** PostgreSQL server-level `DEFAULT` expressions (`'{}'`, `'{}'`, `'applied'`) are missing. Raw SQL inserts omitting those 3 columns would fail `NOT NULL` constraints on Neon unless aligned or created via `d3e4f5a6b7c8`.
   - Currently contains **`0` rows** — zero audit records would be lost by replacing the empty out-of-band table via `d3e4f5a6b7c8` (provided workers are stopped first so `init_db()` cannot recreate it mid-recovery).

---

## 5. Migration-by-Migration Classification (`87ebdf484586` -> `e4f5a6b7c8d9`)

| Revision | Description | Classification | Physical Evidence on Neon (`neondb`) |
|---|---|---|---|
| `87ebdf484586` | `baseline schema` | **Physically applied and verified** | Core auth/resume/job tables & FKs present. |
| `3808f90d8109` | `add_business_data_tables_and_align_schema` | **Physically applied and verified** | Business tables present; `managed_files.is_immutable` NOT NULL, `resumes.original_page_count` NOT NULL, `ix_sessions_revoked_last_active` present. |
| `44c28f98293c` | `add_stripe_events_table` | **Physically applied and verified** | `stripe_events` table present and aligned. |
| `9c9928b06a3a` | `add_account_lifecycle_and_privacy_tables` | **Physically applied and verified** | `oauth_states`, `ai_usage_logs`, `auth_tokens`, plus `users`/`sessions`/`extension_tokens` lifecycle columns present. |
| `31cd2d08a62a` | `add_extension_device_label_and_pairing_attempts` | **Physically applied and verified** | `extension_pairing_codes.failed_attempts`, `locked_until`, and `extension_tokens.device_label` present. Current `alembic_version`. |
| `313b778d5be3` | `widen_job_applications_job_id` | **Physically applied and verified (untracked in `alembic_version`)** | `cover_letters.job_id`, `job_applications.job_id`, and `tailored_resumes.job_id` are `VARCHAR(512)`; overwritten in `alembic_version` by accidental `stamp 31cd2d08a62a`. |
| `f7a8b9c0d1e2` | `add_job_listings_fts5` | **Not applied** *(SQLite-only migration)* | `upgrade()` checks `if bind.dialect.name != "sqlite": return`. No Postgres triggers/TSVector created; safe no-op for Alembic progression. |
| `a9b8c7d6e5f4` | `add_job_taxonomy_and_metadata_fields` | **Not applied** *(rolled back)* | Missing 9 columns on `job_listings` (`state`, `functions`, `industries`, `normalized_skills`, `internship_duration`, `is_paid`, `degree_requirements`, `graduation_batch`, `visa_sponsorship`) and `ix_job_listings_state`. |
| `b1c2d3e4f5a6` | `add_job_listings_trigram` | **Not applied** *(SQLite-only migration)* | `upgrade()` checks `if bind.dialect.name != "sqlite": return`. No Postgres `pg_trgm` created; safe no-op for Alembic progression. |
| `c2d3e4f5a6b7` | `add_dedup_and_connector_health_fields` | **Not applied** *(rolled back)* | Missing 4 columns + 3 indexes on `job_listings` (`canonical_url`, `canonical_job_id`, `dedup_fingerprint`, `source_provenance`) and 3 columns on `job_sync_logs` (`duplicates_detected`, `rate_limit_responses`, `error_count`). |
| `d3e4f5a6b7c8` | `add_job_dedup_audit_table` | **Conflicting** *(created out-of-band without server defaults)* | Table `job_dedup_audit` (`0` rows) & 4 indexes already exist via `Base.metadata.create_all()`, missing the 3 `server_default`s defined in `d3e4f5a6b7c8`. Caused `DuplicateTable` failure. |
| `e4f5a6b7c8d9` | `add_search_facet_composite_index` | **Not applied** *(blocked behind `d3e4f5a6b7c8`)* | Composite index `ix_job_active_facets` missing on `job_listings`. |

---

## 6. Neon Backup & Recovery Readiness (Stage 5)

Verified via read-only Neon API (`list_projects`, `list_branches`, `list_snapshots`, `get_snapshot_schedule`):
- **Named Snapshots:** **None** (`list_snapshots = []`)
- **Snapshot Schedule:** **None configured** (`schedule = []`)
- **Available Provider Restore Window:** Neon instant branch/point-in-time recovery (`history_retention_seconds = 21600`, i.e., **6-hour rolling window only**). Any change older than 6 hours cannot be recovered via Neon time-travel without a pre-change snapshot or logical dump.
- **Local SQLite Backup:** `data/backups/resii_pre_search_rollout_20261219_014838.db` protects **only** local `data/resii.db` and offers **zero** protection for Neon `neondb`.
- **Mandatory Pre-Recovery Protection:** Before executing any approved recovery DDL on Neon:
  1. Create a **persistent Neon snapshot** (`create_snapshot` or recovery branch `br-pre-reconcile-...`) on `br-cool-thunder-bix9t77y`, **AND**
  2. Export a verified local **`pg_dump`** archive using `DATABASE_URL_UNPOOLED` (`--format=custom --no-owner`).
  - **Data-Loss Implication of Restore:** Restoring a Neon snapshot or point-in-time branch discards all writes committed to `neondb` after that snapshot/timestamp (users, sessions, resumes, applications, synced jobs).

---

## 7. Safest Proposed Migration Recovery Strategy (Requires Separate Approval)

### Preconditions Before Any Execution
1. Ensure **all API/worker processes pointing at Neon `.env` are stopped** (`api/db.py:init_db()` runs `Base.metadata.create_all()` on startup and would recreate `job_dedup_audit` immediately if left running).
2. Create a persistent Neon snapshot/branch **plus** a verified `pg_dump` backup.
3. Confirm read-only that `SELECT COUNT(*) FROM job_dedup_audit` is still **`0`**.

### Recommended Sequence (Option A — Clean Schema Alignment Without Editing Migration Files)
1. **Re-stamp accurate pre-search revision (`313b778d5be3`):**
   ```powershell
   # Confirm current is 31cd2d08a62a and cover_letters/job_applications/tailored_resumes.job_id are varchar(512), then:
   python -m alembic stamp 313b778d5be3
   python -m alembic current
   ```
2. **Clear empty out-of-band `job_dedup_audit` conflict (ONLY if `COUNT(*) == 0` and snapshot/dump verified):**
   ```powershell
   # Read-only row check first -> abort if count > 0:
   python -c "import os; from sqlalchemy import create_engine, text; from api.config import settings; u=os.getenv('DATABASE_URL_UNPOOLED') or os.getenv('DATABASE_URL') or settings.DATABASE_URL; e=create_engine(u); c=e.connect(); n=c.execute(text('SELECT COUNT(*) FROM job_dedup_audit')).scalar(); c.close(); assert n==0, f'Not empty: {n}'; print('SAFE_TO_DROP_EMPTY_AUDIT_TABLE', n)"
   # Drop empty out-of-band table so d3e4f5a6b7c8 creates it cleanly with server_defaults:
   python -c "import os; from sqlalchemy import create_engine, text; from api.config import settings; u=os.getenv('DATABASE_URL_UNPOOLED') or os.getenv('DATABASE_URL') or settings.DATABASE_URL; e=create_engine(u); c=e.connect(); c.execute(text('DROP TABLE job_dedup_audit')); c.commit(); c.close(); print('DROPPED_EMPTY_JOB_DEDUP_AUDIT')"
   ```
   *(Alternative Option B if any audit rows exist or migration idempotency is preferred for future deploys: update `d3e4f5a6b7c8` to check `inspector.has_table('job_dedup_audit')` and apply missing `ALTER TABLE ... ALTER COLUMN ... SET DEFAULT ...` + `create_index(..., if_not_exists=True)`, or fix `api/db.py` `init_db()` ordering so `create_all` does not outrun Alembic.)*
3. **Run `alembic upgrade head` (`313b778d5be3 -> e4f5a6b7c8d9`):**
   ```powershell
   python -m alembic upgrade head
   python -m alembic current
   python -m alembic check
   ```
   - Expected `alembic current`: `e4f5a6b7c8d9 (head)`
   - Expected `alembic check`: exits **`0`** (`No new upgrade operations detected`) because Neon already had `managed_files`, `resumes`, and `sessions` aligned!
4. **Run Taxonomy Backfill & Read-Only Dedup Preview on Neon (`neondb`):**
   ```powershell
   python -c "import json; from api.db import SessionLocal; from api.jobs_engine.backfill import backfill_job_metadata; db=SessionLocal(); print(json.dumps(backfill_job_metadata(db), indent=2)); db.close()"
   python -c "import json; from api.db import SessionLocal; from api.jobs_engine.dedup import deduplicate_job_listings; db=SessionLocal(); res=deduplicate_job_listings(db, dry_run=True, sample_limit=5000); db.close(); open('data/backups/neon_dedup_dry_run_preview.json','w',encoding='utf-8').write(json.dumps(res, indent=2)); print({k:v for k,v in res.items() if k not in ('sample_groups','sample_rejected')})"
   ```
   *(Inspect every proposed Neon merge group in `neon_dedup_dry_run_preview.json` before authorizing `dry_run=False`.)*

---

## 8. Remaining Risks & Verification Requirements

1. **PostgreSQL Search Engine Scope (`SqlFallbackBackend`):** Migrations `f7a8b9c0d1e2` and `b1c2d3e4f5a6` explicitly skip PostgreSQL. On Neon, `get_search_backend()` uses `SqlFallbackBackend` (`LIKE`-based matching without `tsvector` GIN or `pg_trgm`), whereas SQLite runs FTS5 BM25 + trigram fallback. After `e4f5a6b7c8d9` lands, structured facets (`country`, `state`, `functions`, `industries`, `normalized_skills`, `canonical_job_id`) and `ix_job_active_facets` will work cleanly on Neon, **while PostgreSQL `tsvector` + `pg_trgm` remains an unimplemented future enhancement**.
2. **`init_db()` Startup Race:** Because `api/main.py` triggers `Base.metadata.create_all(checkfirst=True)` on import/startup, any future ORM model added before running `alembic upgrade` will recreate the same `DuplicateTable` hazard against Neon unless Alembic runs while workers are stopped (or `create_all` is skipped in production).
3. **Final Verification Gates Required Post-Recovery:**
   - `alembic current == e4f5a6b7c8d9 (head)` and `alembic check` returns `0` diffs.
   - All `21` currently missing columns/indexes on `job_listings` and `job_sync_logs` verified present.
   - `job_dedup_audit` `server_default`s (`'{}'`, `'{}'`, `'applied'`) verified in `information_schema.columns`.
   - Active/inactive job counts (`10,900` / `691` pre-dedup) and `4` `job_applications` rows intact; API `/api/jobs/feed`, `/api/jobs/count`, `/api/jobs/taxonomy`, auth, and CSRF tracking verified cleanly against Neon.
