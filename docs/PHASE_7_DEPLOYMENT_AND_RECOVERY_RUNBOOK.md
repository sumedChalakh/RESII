# RESII Search Engine — Production Deployment & Recovery Runbook

**Scope:** Phases 2–7 Job Search Engine (`f7a8b9c0d1e2` through `e4f5a6b7c8d9`)  
**Target Production Database:** `data/resii.db` (SQLite, WAL mode)  
**Policy:** Stop all FastAPI workers & schedulers first. Do **not** execute destructive operations or schema migrations without taking and verifying a pre-change backup first.

---

## Pre-Flight Notes & Legacy Schema Findings

During isolated verification against a copy of `data/resii.db`:
- `data/resii.db` currently has an empty `alembic_version` table (`[]`), because baseline tables (`companies`, `job_listings`, `extension_tokens.device_label`, `extension_pairing_codes.failed_attempts` / `locked_until`) were originally provisioned via `Base.metadata.create_all()` at revision **`31cd2d08a62a`**.
- Revision **`313b778d5be3`** (`widen_job_applications_job_id`) has **not** been applied yet (`job_applications.job_id` is still `VARCHAR(64)`).
- `alembic check` against `data/resii.db` surfaces **three pre-existing, unrelated legacy schema diffs** left over from pre-Alembic schema creation:
  1. `managed_files.is_immutable` (`nullable=True` in DB vs `False` in ORM)
  2. `resumes.original_page_count` (`nullable=True` in DB vs `False` in ORM)
  3. Missing index `ix_sessions_revoked_last_active` on `sessions(revoked, last_active)`  
  All `job_*` tables (`job_listings`, `job_applications`, `job_sync_logs`, `job_dedup_audit`) have **zero** schema diffs after upgrading to `head`. Do **not** alter those three unrelated columns/indexes as part of search rollout unless separately planned.

---

## 1. Database Backup & Integrity Verification

Stop background schedulers / application writers first so WAL frames are quiescent, then perform an online SQLite backup and verify integrity:

```powershell
# PowerShell (run from E:\SUMED_DATA\Rezifi; use forward slashes inside Python paths)
$ts = Get-Date -Format "yyyyMMdd_HHmmss"
New-Item -ItemType Directory -Force -Path "data/backups" | Out-Null
$bak = "data/backups/resii_pre_search_rollout_$ts.db"

python -c "import sqlite3; src=sqlite3.connect('data/resii.db'); dst=sqlite3.connect('$bak'); src.backup(dst); dst.close(); src.close()"
python -c "import sqlite3, hashlib; p='$bak'; c=sqlite3.connect(p); print('integrity:', c.execute('PRAGMA integrity_check').fetchone()); print('jobs:', c.execute('SELECT is_active, COUNT(*) FROM job_listings GROUP BY is_active').fetchall()); c.close(); print('sha256:', hashlib.sha256(open(p,'rb').read()).hexdigest())"
```

Expected: `integrity: ('ok',)` and `jobs: [(0, 339), (1, 10615)]` (matching current active/inactive baseline).

---

## 2. Production Alembic Baseline Verification & Stamping

Inspect the live `alembic_version` and schema markers read-only before stamping:

```powershell
python -c "import sqlite3; c=sqlite3.connect('file:data/resii.db?mode=ro', uri=True); print('alembic_version:', c.execute('SELECT version_num FROM alembic_version').fetchall()); print('job_id_col:', [r for r in c.execute('PRAGMA table_info(job_applications)') if r[1]=='job_id']); print('ext_tok_cols:', [r[1] for r in c.execute('PRAGMA table_info(extension_tokens)')]); c.close()"
```

If `alembic_version` is `[]`, `device_label` is present on `extension_tokens`, and `job_applications.job_id` is `VARCHAR(64)`:

```powershell
python -m alembic stamp 31cd2d08a62a
python -m alembic current
```

Expected output: `31cd2d08a62a`.
- If `alembic_version` already shows a valid revision >= `313b778d5be3`, **skip** `alembic stamp`.
- **Failure condition**: If `alembic_version` is `[]` AND `extension_tokens.device_label` is absent, **abort** — inspect `3808f90d8109`..`31cd2d08a62a` before stamping.

---

## 3. Migration Upgrade

Stop FastAPI / background workers before running migrations (startup `init_db()` assumes migrated columns exist). Run the migration chain forward to `head` (`e4f5a6b7c8d9`):

```powershell
python -m alembic upgrade head
python -m alembic current
```

Migrations applied (when starting from `31cd2d08a62a`):
1. `313b778d5be3` — Widens `job_id` to `VARCHAR(512)` on `cover_letters`, `job_applications`, `tailored_resumes`.
2. `f7a8b9c0d1e2` — Creates `job_listings_fts` (SQLite FTS5) + 3 sync triggers + initial backfill.
3. `a9b8c7d6e5f4` — Adds Phase 3 taxonomy/metadata columns (`state`, `functions`, `industries`, `normalized_skills`, `internship_duration`, `is_paid`, `degree_requirements`, `graduation_batch`, `visa_sponsorship`), upgrades FTS5 triggers, and **rebuilds `job_listings_fts`** to eliminate `batch_alter_table` `rowid` compaction drift.
4. `b1c2d3e4f5a6` — Creates `job_listings_trigram` + 3 sync triggers + backfill.
5. `c2d3e4f5a6b7` — Adds dedup columns (`canonical_url`, `canonical_job_id`, `dedup_fingerprint`, `source_provenance`) & `job_sync_logs` telemetry columns (`duplicates_detected`, `rate_limit_responses`, `error_count`).
6. `d3e4f5a6b7c8` — Creates `job_dedup_audit` for durable, reversible merge snapshots.
7. `e4f5a6b7c8d9` — Adds composite covering index `ix_job_active_facets` on `(is_active, country, experience_level, workplace_type, employment_type)`.

Optional schema diff sanity check (note: exits non-zero `1` solely due to the 3 pre-existing legacy diffs listed above; confirm **zero** `job_*` tables appear in the diff output):

```powershell
python -m alembic check
```

---

## 4. Search-Index Rebuild

Rebuild both FTS5 and trigram virtual tables idempotently (via CLI or authenticated Admin HTTP call):

```powershell
python -c "from api.db import SessionLocal; from api.jobs_engine.search import rebuild_search_index; db=SessionLocal(); print(rebuild_search_index(db)); db.close()"
```

*(HTTP alternative: `POST /api/jobs/search/rebuild` with admin cookie + `X-CSRF-Token`.)*

---

## 5. Taxonomy Backfill

Normalize countries, states, experience levels, employment types, normalized skills, job functions, industries, and posting metadata across all existing `job_listings` rows, followed by a clean index rebuild. **Keep background sync paused during execution**, because `backfill_job_metadata` temporarily drops and recreates `UPDATE` triggers (`trg_job_listings_fts_au`, `trg_job_listings_tri_au`) for bulk speed:

```powershell
python -c "from api.db import SessionLocal; from api.jobs_engine.backfill import backfill_job_metadata; db=SessionLocal(); print(backfill_job_metadata(db)); db.close()"
```

*(HTTP alternative: `POST /api/jobs/search/backfill` with admin cookie + `X-CSRF-Token`. Safe and idempotent to re-run.)*

---

## 6. Deduplication Dry-Run & Review

Never apply cross-source deduplication without inspecting the dry-run preview first (`dry_run=True` makes zero DB writes):

```powershell
python -c "import json; from api.db import SessionLocal; from api.jobs_engine.dedup import deduplicate_job_listings; db=SessionLocal(); res=deduplicate_job_listings(db, dry_run=True, sample_limit=25); print(json.dumps({k:v for k,v in res.items()}, indent=2)); db.close()"
```

Review `duplicate_groups`, `duplicates_detected`, `sample_groups` (verify winners/losers make sense), and `sample_rejected` (verify distinct requisitions/cities/companies are not collapsed).

---

## 7. Deduplication Execution

Execute deduplication and record the returned `merge_batch_id` cleanly in deployment notes:

```powershell
python -c "import json; from api.db import SessionLocal; from api.jobs_engine.dedup import deduplicate_job_listings; db=SessionLocal(); res=deduplicate_job_listings(db, dry_run=False); print(json.dumps({k:v for k,v in res.items() if k not in ('sample_groups','sample_rejected')}, indent=2)); db.close()"
```

Save the printed `merge_batch_id` (e.g., `dedup_xxxxxxxxxxxx`) for instant batch-level rollback if needed.

---

## 8. Search-Index Integrity Verification

Verify 1:1 parity across `job_listings (is_active = 1)`, `job_listings_fts`, `job_listings_trigram`, and `ix_job_active_facets` (zero missing, extra, inactive, orphaned, duplicate, or `rowid`-mismatched rows):

```powershell
python -c "import sqlite3; from collections import Counter; c=sqlite3.connect('file:data/resii.db?mode=ro', uri=True); act={r[0] for r in c.execute('SELECT id FROM job_listings WHERE is_active=1')}; inact={r[0] for r in c.execute('SELECT id FROM job_listings WHERE is_active=0')}; fts=[r[1] for r in c.execute('SELECT rowid,job_id FROM job_listings_fts')]; tri=[r[1] for r in c.execute('SELECT rowid,job_id FROM job_listings_trigram')]; fts_mis=c.execute('SELECT COUNT(*) FROM job_listings_fts f LEFT JOIN job_listings j ON j.rowid=f.rowid WHERE j.id IS NULL OR j.is_active!=1 OR f.job_id!=j.id').fetchone()[0]; tri_mis=c.execute('SELECT COUNT(*) FROM job_listings_trigram t LEFT JOIN job_listings j ON j.rowid=t.rowid WHERE j.id IS NULL OR j.is_active!=1 OR t.job_id!=j.id').fetchone()[0]; idxs={r[0] for r in c.execute(\"SELECT name FROM sqlite_master WHERE type='index'\")}; print({'active':len(act),'fts':len(fts),'tri':len(tri),'missing_fts':len(act-set(fts)),'extra_fts':len(set(fts)-act),'missing_tri':len(act-set(tri)),'extra_tri':len(set(tri)-act),'in_inactive':len(set(fts)&inact),'orphaned':len(set(fts)-(act|inact)),'dups':sum(1 for v in Counter(fts).values() if v>1),'fts_mis':fts_mis,'tri_mis':tri_mis,'has_facet_idx':'ix_job_active_facets' in idxs}); c.close()"
```

Expected: `missing_fts: 0, extra_fts: 0, missing_tri: 0, extra_tri: 0, in_inactive: 0, orphaned: 0, dups: 0, fts_mis: 0, tri_mis: 0, has_facet_idx: True`.

---

## 9. API & Frontend Smoke Tests

After starting the API and serving the freshly built `web/dist` (`npm --prefix web run build`):

1. `GET /api/jobs/count` -> `200`, matches active count (`total_active` post-dedup).
2. `GET /api/jobs/taxonomy` -> `200`, returns populated `functions`, `industries`, `sort_options`.
3. `GET /api/jobs/feed?query=%22Machine%20Learning%22%20-Senior` -> `200`, `search_meta.retrieval_scope == "full_database"`, zero Senior titles in top hits.
4. `GET /api/jobs/feed?query=Machne%20Learning` -> `200`, `search_meta.fuzzy_used == true`, `search_meta.corrected_query` present.
5. `GET /api/jobs/feed?query=Remote%20GenAI%20Intern%20Bengaluru` -> `200`, `interpreted_intent` populated (`workplace_types`, `experience_levels`, `locations`).
6. Open `/jobs` in browser -> verify results load, Advanced Filters open/close, filter chips update count, and `score_breakdown` renders without fabricated match percentages when no resume is attached.

---

## 10. Application Tracking Verification

Using an authenticated test/smoke account (with session cookie + `X-CSRF-Token` from `resii_csrf` cookie):
1. Verify `POST /api/jobs/applications` **without** `X-CSRF-Token` returns `403`.
2. Verify `POST /api/jobs/applications` **with** `X-CSRF-Token` returns `200`/`201`.
3. Verify `GET /api/jobs/applications` lists the created record.
4. Verify `GET /api/jobs/feed?exclude_applied=true` omits both the applied job and any canonical winner if the applied job was a merged duplicate.
5. Clean up the smoke application record via `DELETE /api/jobs/applications/{id}` with `X-CSRF-Token`.

---

## 11. Dedup Restoration (Reversing a Merge Batch)

To safely undo a deduplication batch while preserving any legitimate post-merge manual or ATS edits on winners/losers:

```powershell
# Admin HTTP endpoint (requires admin session + valid X-CSRF-Token; rejects conflicting or empty selectors with 400):
# POST /api/jobs/dedup/restore?merge_batch_id=<merge_batch_id>

# Offline Python execution:
python -c "from api.db import SessionLocal; from api.jobs_engine.dedup import restore_dedup_merge; db=SessionLocal(); print(restore_dedup_merge(db, merge_batch_id='<merge_batch_id>')); db.close()"
```

After restoration, re-run **Section 8 (Search-Index Integrity Verification)** to confirm restored records reappeared cleanly in both `job_listings_fts` and `job_listings_trigram`.

---

## 12. Full Database Restoration from Backup

If a full point-in-time rollback to pre-rollout state is required:

1. **Stop** all running FastAPI workers and background schedulers so zero open handles remain on `data/resii.db`.
2. Verify backup integrity first:
   ```powershell
   python -c "import sqlite3; c=sqlite3.connect('$bak'); print(c.execute('PRAGMA integrity_check').fetchone()); c.close()"
   ```
3. Replace `data/resii.db` and clear WAL/SHM sidecar files (critical for SQLite WAL safety):
   ```powershell
   Remove-Item -Force -ErrorAction SilentlyContinue "data/resii.db-wal", "data/resii.db-shm"
   Copy-Item -Force "$bak" "data/resii.db"
   ```
4. Verify restored `PRAGMA integrity_check` = `('ok',)` and expected row counts before restarting the service.

---

## 13. Recovery from Partial Migration Failure

SQLite executes DDL outside multi-statement atomic rollback (`Will assume non-transactional DDL`). If an error interrupts `alembic upgrade`:

1. **Do not** ignore the error or re-stamp blindly. Record the exact failing revision and inspect `alembic current` + `sqlite_master` (`SELECT type, name FROM sqlite_master WHERE name LIKE '_alembic_tmp%' OR name LIKE 'job_%'`).
2. **If interrupted inside `a9b8c7d6e5f4` `batch_alter_table`** (e.g., leftover `_alembic_tmp_job_listings` table or missing triggers):
   - Follow **Section 12 (Full Database Restoration from Backup)** immediately so no partially copied table or stale `rowid` state persists.
3. **If interrupted after a clean completed revision** (e.g., failed before `e4f5a6b7c8d9`, `d3e4f5a6b7c8`, or `c2d3e4f5a6b7` commit):
   - Check `python -m alembic current`.
   - Step back cleanly with `python -m alembic downgrade <last_known_good_rev>` (e.g., `d3e4f5a6b7c8`, `b1c2d3e4f5a6` — note downgrading `d3e4f5a6b7c8 -> c2d3e4f5a6b7` automatically reverts any un-reverted `applied` dedup audit rows — or `31cd2d08a62a`), then re-verify `PRAGMA integrity_check` and **Section 8**, or restore from backup if any uncertainty remains.
