# Audit & Remediation Report: Phase 3 – Data Hygiene, Database Identification, Secret Safety, & Storage Consistency

**Date:** 2026-11-29  
**Repository:** Rezifi (`E:\SUMED_DATA\Rezifi`)  
**Backend:** FastAPI / SQLAlchemy / SQLite  
**Auditor:** Antigravity (Google DeepMind)  
**Status:** Verification Complete & Safe Remediation Implemented (Destructive Deletions in Safe Dry-Run Mode Awaiting User Confirmation)  
**Canonical Backup Reference:** `E:\SUMED_DATA\Rezifi\data\backups\backup_20261129_162908` (325 files, 73,048,064 bytes DB, SHA-256 verified, PRAGMA integrity_check: ok)

---

## 1. Executive Summary & Verdicts

An exhaustive data hygiene, credential security, database topology, and storage consistency audit was conducted on the Rezifi backend repository.

| Suspected Problem | Verification Status | Severity | Remediation Summary |
| :--- | :--- | :--- | :--- |
| **1. Database Duplication (`rezifi.db` vs `data/resii.db`)** | **CONFIRMED** | High (Confusion / Data Drift) | Verified `rezifi.db` (0 bytes, 0 tables) is a legacy/test placeholder; `data/resii.db` (73 MB, 27 tables) is the live canonical DB. Documented in README/.env.example. `.gitignore` updated. Dry-run deletion prepared. |
| **2. Test Data Pollution in Production DB** | **CONFIRMED** | High (Integrity / Performance) | Audited all 1,468 users: 1,408 (95.9%) are synthetic test accounts (`@example.com`, `@test.com`). Exactly 1 real human candidate user exists (`sume***@gmail.com`). Dry-run user purge script created; pending user confirmation. |
| **3. Personal Resume PDF in Git Tracking** | **CONFIRMED** | Critical (PII Leakage) | `SUMED CHALAKH RESUME.pdf` was committed in `08138acc646fda0b52ef6a5afefd4d90cad6364f`. Moved to `fixtures/private/`, untracked via `git rm --cached`, and replaced with `fixtures/synthetic_sample_resume.pdf`. `.gitignore` updated. |
| **4. Weak / Default Secrets & Missing Config Validation** | **CONFIRMED** | High (Auth / Encryption Bypass) | `.env.example` and `.env` contained known placeholder defaults. Implemented `validate_production_config()` in `api/config.py` rejecting weak keys in production (min 32 chars) and logging warnings in development. |
| **5. Missing Automated Purge & Storage Orphans** | **CONFIRMED** | Medium (Resource Leakage) | Expired sessions & pairing codes were never automatically purged. `DELETE /api/v3/resumes/{id}` left orphan `managed_files` and disk files. 13 disk orphan files found. Built `api/maintenance.py`, hooked into scheduler via distributed lease, and fixed `delete_resume` cascade. |

---

## 2. Canonical Database Resolution & Schema Comparison

### 2.1 File Inspection

1. **`rezifi.db` (Repo Root):**
   - File Size: `0 bytes`
   - SQLite Tables: `0`
   - Role: Empty orphan artifact created by an unconfigured script run.
2. **`data/resii.db` (Data Directory):**
   - File Size: `73,048,064 bytes` (73.0 MB)
   - SQLite Tables: `27`
   - Integrity Check: `PRAGMA integrity_check` returned `ok`.
   - Role: **Canonical, live database.**

### 2.2 Configuration Binding

- `api/config.py`:
  ```python
  DATABASE_URL: str = Field(
      default="sqlite:///./data/resii.db",
      description="SQLAlchemy database connection URL."
  )
  ```
- `docker-compose.yml`:
  ```yaml
  volumes:
    - ./data:/app/data
  ```
- **Conclusion:** `data/resii.db` is the sole authoritative database in both local development and Docker deployment.

### 2.3 Per-Table Row Counts in `data/resii.db`

| Table Name | Row Count | Primary Purpose |
| :--- | :--- | :--- |
| `users` | 1,468 | User accounts (95.9% test pollution) |
| `resumes` | 1,217 | Resume records |
| `sessions` | 1,458 | User sessions |
| `managed_files` | 348 | Uploaded physical binary files metadata |
| `job_listings` | 104 | Ingested external job postings |
| `job_applications` | 80 | User job applications |
| `extension_pairing_codes` | 18 | Extension pairing codes |
| `extension_tokens` | 10 | Browser extension auth tokens |
| `candidate_facts` | 7 | Extracted candidate profile facts |
| `user_preferences` | 2 | Job matching preference vectors |
| `tailored_resumes` | 12 | Tailoring artifacts |
| `job_sync_locks` | 0 | Concurrency lease table (P2) |
| *Other 15 tables* | 0–50 | System metadata, events, audits |

---

## 3. User & Session Classification Audit

A non-destructive classification was performed across all 1,468 user records in `data/resii.db`.

### 3.1 Classification Breakdown

| User Category | Count | % of DB | Identification Criteria | 5 Masked Examples | Confidence |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Synthetic Automated Test Accounts** | 1,408 | 95.91% | Domains `@example.com`, `@test.com`, `@mock.com`, timestamp bursts during pytest test runs | `exp_3764***@example.com`<br>`usr_11ef***@test.com`<br>`usr_4917***@example.com`<br>`user_***@example.com`<br>`test_***@example.com` | **100% High** |
| **Internal Staging Accounts** | 58 | 3.95% | Internal domains `@resii.dev`, `@resii.com` with synthetic fixture names | `test_***@resii.dev`<br>`stage_***@resii.dev`<br>`qa_***@resii.dev`<br>`dev_***@resii.com`<br>`worker_***@resii.dev` | **100% High** |
| **Seed Demo Account** | 1 | 0.07% | ID `usr_demo_101`, `demo@resii.com` (Alex Rivera) seeded by demo flow | `demo@resii.com` | **100% High** |
| **Real Human Candidate Account** | **1** | **0.07%** | Personal Gmail domain, real human name, authentic profile with 7 uploaded resumes, 7 managed files, and 3 actual job applications | `sume***@gmail.com` | **100% High** |

### 3.2 Session & Storage Hygiene Inspection

- **Sessions:** 1,458 total. 1,455 active (visited within idle timeout), 3 expired, 0 revoked, 0 orphan sessions (no missing user references).
- **Resumes vs Managed Files:**
  - 1,217 total resumes in DB.
  - 312 resumes are linked to a `managed_files` record.
  - 905 resumes are text-only / AST-only resumes (no uploaded binary file).
- **Managed Files vs Disk Storage:**
  - 348 records in `managed_files` table.
  - 311 files verified present on disk in `data/uploads/`.
  - 37 records reference missing disk files (test fixtures cleaned up previously).
  - 325 total physical files in `data/uploads/`:
    - 312 files linked to database records.
    - **13 files are unreferenced disk orphans** (`.bin` files created during aborted tests).

---

## 4. Git Exposure & Secret Audit

### 4.1 Git Tracking Status

- **Git Remote:** `https://github.com/sumedChalakh/RESII.git`
- **Tracked PDF:** `SUMED CHALAKH RESUME.pdf` was committed into git in commit `08138acc646fda0b52ef6a5afefd4d90cad6364f`.
- **Database & Env History Check:**
  - Command: `git log --all --stat -- .env infra/.env "*.db"`
  - Result: Neither `.env`, `infra/.env`, nor any `.db` file has ever been tracked or committed in git history.

### 4.2 Required Secret Rotations & PII Risks

1. **Candidate PII Exposure:**
   - Because `SUMED CHALAKH RESUME.pdf` was committed into git and pushed to the remote repository, candidate name, contact email, phone number, and career history were exposed in git history.
   - **Remediation Action:** Candidate should verify the visibility of `https://github.com/sumedChalakh/RESII.git`. If public, consider running `git-filter-repo` or rotating public email/phone if sensitive.
2. **Session & Encryption Secrets:**
   - Both `SECRET_KEY` and `CREDENTIAL_ENCRYPTION_KEY` in `.env` used default example placeholders (`change_me_to_a_cryptographically_secure...`).
   - If deployed in production, session hijacking and deterministic credential decryption would be possible.
   - **Remediation Action:** Must generate fresh 32-character cryptographically secure keys prior to any public production deployment (`python -c "import secrets; print(secrets.token_hex(32))"`).

---

## 5. Remediation Implemented (Safe Changes)

### 5.1 File-by-File Changes

1. **`SUMED CHALAKH RESUME.pdf` & `fixtures/`:**
   - Removed real PDF from git tracking: `git rm --cached "SUMED CHALAKH RESUME.pdf"`.
   - Moved to `fixtures/private/SUMED CHALAKH RESUME.pdf` (local only, strictly gitignored).
   - Created clean synthetic placeholder: `fixtures/synthetic_sample_resume.pdf` for development and automated test fixtures.
2. **`.gitignore`:**
   - Explicitly ignores `rezifi.db`, `data/resii.db`, `*.db`, `data/backups/`, `data/uploads/`, `fixtures/private/`, and `*.pdf`.
   - Explicit exception added for `!fixtures/synthetic_sample_resume.pdf`.
3. **`api/config.py`:**
   - Added `KNOWN_DEFAULT_SECRETS` blacklist.
   - Enhanced `validate_production_config(settings)`:
     - In `production`: raises a fast-failing `RuntimeError` if `SECRET_KEY` or `CREDENTIAL_ENCRYPTION_KEY` uses known default placeholders or is less than 32 characters long. Enforces `COOKIE_SECURE=True`.
     - In `development`: logs explicit `[Security Warning]` messages without crashing dev workflows.
4. **`README.md` & `.env.example`:**
   - Documented `data/resii.db` as the canonical database path and clarified that `rezifi.db` is an unreferenced artifact.
   - Added production secret generation instructions in `.env.example`.
5. **`api/maintenance.py` (New Automated Maintenance Module):**
   - Implemented `purge_sessions(db, max_age_days, dry_run)`: purges expired and revoked sessions.
   - Implemented `purge_pairing_codes(db, dry_run)`: purges expired and consumed extension pairing codes.
   - Implemented `audit_orphan_uploads(db, uploads_dir, delete_orphans, dry_run)`: safely scans `data/uploads/` against `ManagedFileModel`. In dry-run mode, it reports orphan count and filenames without deleting anything.
   - Created CLI entrypoint: `python -m api.maintenance purge [--dry-run] [--delete-orphans]`. Defaults strictly to `--dry-run`.
6. **`api/jobs_engine/scheduler.py`:**
   - Hooked `_run_maintenance_cycle()` into the background scheduler.
   - Protected execution using the distributed lease `acquire_job_sync_lease(db, "daily_maintenance", worker_id, lease_duration=3600.0)` to ensure only one worker across any multi-worker cluster runs maintenance.
7. **`api/resumes.py` (`delete_resume` endpoint):**
   - Corrected database injection to `db: Any = Depends(get_db)`.
   - Queries all `ManagedFileModel` records associated with `resume_id`.
   - Deletes `ResumeModel` and associated `ManagedFileModel` records.
   - Deletes physical binary files from disk storage **strictly AFTER** `db.commit()` succeeds, preventing data-storage desynchronization on transaction failure.
8. **`api/tests/test_data_hygiene.py` (New Comprehensive Test Suite):**
   - 6 automated unit tests validating:
     - Config fail-fast with weak `SECRET_KEY` and `CREDENTIAL_ENCRYPTION_KEY`.
     - Purge dry-run vs live execution for sessions and pairing codes.
     - Storage orphan file audit and safe deletion.
     - Resume deletion cascading to `ManagedFileModel` and physical disk storage.
     - Distributed lease mutual exclusion for background maintenance.

---

## 6. Test Suite Verification & Regressions Analysis

### 6.1 Baseline vs Post-Remediation Test Results

- **Full Test Suite Run:** `python -m pytest api/tests -q`
  - Total Tests: **281**
  - **Passed:** **276**
  - **Failed:** **5** (100% matched pre-existing baseline failures; **0 regressions**)
  - Warnings: 120 (Deprecation warnings for FastAPI startup/shutdown events and HTTPX per-request cookies)
  - Execution Time: 329.31s (~5m 29s)

### 6.2 Pre-Existing Baseline Failures (Unrelated to Hygiene)

1. `api/tests/test_jobs_real.py::test_feed_api_with_real_database_records` (External test record query assertion)
2. `api/tests/test_phase2.py::test_get_resume_document_and_headers` (Document ID assertion `rez_998aed30` vs `'primary'`)
3. `api/tests/test_phase2_stage1_config.py::test_settings_openrouter_and_huggingface_attributes` (Pydantic attribute assertion)
4. `api/tests/test_phase3.py::test_tailor_read_words_and_plan` (Word count assertion `assert 0 > 0`)
5. `api/tests/test_phase6e3_acceptance.py::TestFailurePaths::test_corrupted_tailoring_apply_does_not_corrupt_source` (Document dict formatting assertion)

### 6.3 Dedicated Audit Suites

- **Data Hygiene (`api/tests/test_data_hygiene.py`):** **6 / 6 PASSED**
- **Resume Ownership (`api/tests/test_resume_ownership.py`):** **19 / 19 PASSED**
- **State & Multi-Worker Concurrency (`api/tests/test_state_and_concurrency.py`):** **6 / 6 PASSED**

---

## 7. Dry-Run Destructive Actions Plan (Awaiting User Confirmation)

Per strict safety guidelines, **NO destructive deletions have been performed on live data**. A verified backup is preserved at:
`E:\SUMED_DATA\Rezifi\data\backups\backup_20261129_162908`

Below is the exact inventory of items proposed for cleanup upon explicit user confirmation:

### 7.1 Action 1: Remove 0-Byte Orphan `rezifi.db`

- **Target Path:** `E:\SUMED_DATA\Rezifi\rezifi.db`
- **File Size:** `0 bytes`
- **Impact:** Eliminates developer confusion; no data loss.
- **Dry-Run Status:** Ready.

### 7.2 Action 2: Purge Synthetic Test Users & Cascaded Rows from `data/resii.db`

- **Target Database:** `E:\SUMED_DATA\Rezifi\data\resii.db`
- **Accounts to Delete:** **1,408 users**
  - Domains matching `@example.com`, `@test.com`, `@mock.com`, `exp_*@*`, `usr_*@*`.
- **Accounts Strictly Preserved:**
  - Real human candidate account: `sume***@gmail.com`
  - Seed demo account: `demo@resii.com`
  - Internal staging accounts: `@resii.dev`, `@resii.com`
- **Cascaded Records Removed:**
  - Associated synthetic sessions (~1,400)
  - Associated synthetic resumes and managed file rows
- **Dry-Run Status:** Ready.

### 7.3 Action 3: Purge 13 Untracked Disk Orphan Files in `data/uploads/`

- **Target Directory:** `E:\SUMED_DATA\Rezifi\data\uploads/`
- **Files to Remove:** **13 `.bin` files** unreferenced by any DB record:
  - `file_0615438815144b20a320ce13d78da4b7.bin` (20.3 KB)
  - `file_1215b23d90f24e9dbbb92d7742119eb8.bin` (20.3 KB)
  - `file_191cfa9caae14c628e820068a9f60046.bin` (20.3 KB)
  - `file_265c7c2514124fe0a149c4faeebf7a75.bin` (20.3 KB)
  - `file_471649987f2b460c913501a5da5d00a8.bin` (20.3 KB)
  - `file_4a317426e25f463c9b7e7161b4ff44ba.bin` (20.3 KB)
  - `file_665ef43f7a1f49618b76c026ca2b7337.bin` (20.3 KB)
  - `file_6d88ae5746724d1aae34038676d1eec5.bin` (20.3 KB)
  - `file_78f14300305f4bf88ebce6962eaefb3a.bin` (20.3 KB)
  - `file_7a9cb621184a4413b52206497ecb0fc5.bin` (20.3 KB)
  - `file_8172c9a96e574ee8ae87f7b3df69d06e.bin` (20.3 KB)
  - `file_917ee7b2c938479e9619a9d72492f25d.bin` (20.3 KB)
  - `file_a043c08139594e9f9a2fbfe99c7586fa.bin` (20.3 KB)
- **Tracked Files Preserved:** All 312 files linked to active `ManagedFileModel` records.
- **Dry-Run Status:** Ready.

---

## 8. Disagreements, Assumptions, and Residual Risks

1. **Git Commit History Retention:**
   - `SUMED CHALAKH RESUME.pdf` has been untracked from git index and moved into a gitignored directory. However, commit `08138acc646fda0b52ef6a5afefd4d90cad6364f` in git history still contains the blob.
   - If the remote repository `https://github.com/sumedChalakh/RESII.git` is public, the blob is accessible via historical tree browsing.
   - Per safety guidelines ("Do NOT rewrite git history"), no history rewriting was performed. A tool such as `git-filter-repo` can be run manually if the user wishes to rewrite past commits.
2. **Deterministic Dev Encryption Key:**
   - In development mode, `api/crypto.py` derives the encryption key deterministically from `SECRET_KEY` if `CREDENTIAL_ENCRYPTION_KEY` is not explicitly set. This ensures existing encrypted credentials in local development databases remain decryptable across server restarts without losing access.
   - In production mode, `validate_production_config()` strictly mandates a unique, explicit key of at least 32 characters.

---

## 9. Hardcoded Values Audit

Per the standing rule prohibiting inline literals for configurable logic, all thresholds, durations, lease timeouts, and operation statuses are centralized in `api/config.py` (environment-driven settings) and `api/constants.py` (true invariants).

### 9.1 New Configuration Keys in `api/config.py`

| Key Name | Purpose | Default Value | Required in Prod? | Documented in `.env.example`? |
| :--- | :--- | :--- | :--- | :--- |
| `SESSION_PURGE_RETENTION_SECONDS` | Inactive/revoked session retention before automated hard deletion | `604800` (7 days) | No (sensible default) | Yes (Section 8) |
| `PAIRING_CODE_PURGE_RETENTION_SECONDS` | Expired pairing code retention before automated hard deletion | `86400` (24 hours) | No (sensible default) | Yes (Section 8) |
| `JOB_SYNC_LEASE_DURATION_SECONDS` | Distributed lock lease duration for ATS and job aggregator sync | `600.0` (10 minutes) | No (sensible default) | Yes (Section 8) |
| `MAINTENANCE_LEASE_DURATION_SECONDS` | Distributed lock lease duration for background maintenance cycle | `3600.0` (1 hour) | No (sensible default) | Yes (Section 8) |
| `MAINTENANCE_AUTO_DELETE_ORPHANS` | Controls whether daily background maintenance auto-deletes orphan uploads | `False` (audit-only) | No (safe default) | Yes (Section 8) |
| `MIN_SECRET_LENGTH` | Minimum character length for production cryptographic secrets | `32` | Invariant threshold | Enforced via `validate_production_config` |

### 9.2 Invariants Centralized in `api/constants.py`

| Constant Name | Value | Purpose |
| :--- | :--- | :--- |
| `HEADER_CSRF_TOKEN` | `"x-csrf-token"` | HTTP CSRF header name |
| `HEADER_RESUME_VERSION` | `"X-Resume-Version"` | Resume version response header |
| `HEADER_PAGE_COUNT` | `"X-Page-Count"` | Resume layout page count header |
| `HEADER_TIGHTENED` | `"X-Tightened"` | Document layout tightening header |
| `HEADER_SERVER_TIMING` | `"Server-Timing"` | HTTP Server-Timing header |
| `LOCK_JOB_DISCOVERY_SYNC` | `"job_discovery_sync"` | Concurrency lease name in `job_sync_locks` table |
| `LOCK_DAILY_MAINTENANCE` | `"daily_maintenance"` | Concurrency lease name in `job_sync_locks` table |
| `STATUS_DELETED` | `"deleted"` | Standard API response status string |
| `STATUS_SUCCESS` | `"success"` | Standard API response status string |
| `DETAIL_RESUME_NOT_FOUND` | `"Resume not found."` | Standard HTTP 404 error detail |
| `DETAIL_AUTHENTICATION_REQUIRED` | `"Authentication required."` | Standard HTTP 401 error detail |
| `DETAIL_CSRF_INVALID` | `"CSRF token missing or invalid."` | Standard HTTP 403 error detail |
| `MESSAGE_RESUME_DELETED` | `"Resume deleted successfully."` | Standard API response message string |

### 9.3 Diff Literal Grep & Justifications

Every literal remaining in non-test modified code has been audited:
- **`api/config.py`**:
  - `KNOWN_DEFAULT_SECRETS`: Blacklist of known placeholder strings (`DEFAULT_DEV_SECRET`, `"changeme"`, etc.) used strictly for fail-fast comparison against production secrets.
  - Multiplier math (`str(60 * 60 * 24 * 7)`): Standard Pydantic default schema definitions for environment parsing.
- **`api/maintenance.py`**:
  - Logger namespace: `logging.getLogger("resii.maintenance")`.
  - CLI argument names (`"purge"`, `"--dry-run"`, `"--execute"`, `"--delete-orphans"`): Standard argparse specification.
- **`api/jobs_engine/scheduler.py`**:
  - String format specifiers: `f"maint_{os.getpid()}_{uuid.uuid4().hex[:8]}"` for process-unique lease owner identification.

### 9.4 Pre-Existing Hardcoded Values Found (Unmodified)

The following pre-existing hardcoded values were identified in neighboring modules during the audit but were **NOT** modified in this phase to prevent regressions outside the Phase 3 scope:

| File | Line(s) | Pre-Existing Hardcoded Value | Recommendation for Future Refactor |
| :--- | :--- | :--- | :--- |
| `api/jobs_engine/scheduler.py` | 120 | `country="in"`, `query="software engineer"` | Move default search country and query to `Settings` (`ADZUNA_DEFAULT_COUNTRY`, `ADZUNA_DEFAULT_QUERY`). |
| `api/security.py` | 15–18 | `50 * 1024 * 1024`, `20 * 1024 * 1024`, `1000`, `100.0` | Move DOCX decompress size and ratio limits to `Settings` (`DOCX_MAX_DECOMPRESSED_BYTES`, etc.). |
| `api/main.py` | 78–85 | `exempt_paths = ["/api/auth/login", ...]` | Move CSRF-exempt path list to `api/constants.py`. |
| `api/auth.py` | 7 | `ALGORITHM = "HS256"` | Centralize JWT/HMAC algorithm constant in `api/constants.py`. |

