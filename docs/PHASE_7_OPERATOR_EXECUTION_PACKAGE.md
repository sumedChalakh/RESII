# RESII — Phase 7 Final Operator Execution Package

**Status:** Awaiting Explicit Human Approval (`DO NOT EXECUTE UNSUPERVISED`)  
**Shell Target:** Windows PowerShell 5.1 (`E:\SUMED_DATA\Rezifi`; never chain commands with `&&` or `||`; use forward slashes inside Python string literals)  
**Target Database:** `data/resii.db` (baseline observed read-only: `10,615` active jobs, `339` inactive, `alembic_version=[]`)  
**Target Migration Head:** `e4f5a6b7c8d9` (`add_search_facet_composite_index`)

---

## 1. Pre-Deployment Checks & Process Shutdown

### 1.1 Baseline Database & Environment Check
```powershell
Set-Location E:\SUMED_DATA\Rezifi
python --version
node -v
python -c "import sqlite3; c=sqlite3.connect('file:data/resii.db?mode=ro', uri=True); print('integrity:', c.execute('PRAGMA integrity_check').fetchone()); print('alembic_version:', c.execute('SELECT version_num FROM alembic_version').fetchall()); print('jobs:', c.execute('SELECT is_active, COUNT(*) FROM job_listings GROUP BY is_active ORDER BY is_active').fetchall()); print('apps:', c.execute('SELECT COUNT(*) FROM job_applications').fetchone()[0]); c.close()"
```
- **Mode:** `Read-Only`
- **Expected Output:** `integrity: ('ok',)`, `alembic_version: []`, `jobs: [(0, 339), (1, 10615)]`, integer `apps` count (`>= 0`).
- **Failure / STOP Condition:** **STOP** if exit code `!= 0`, `integrity != ('ok',)`, or `jobs` active count is `0` / materially diverges from expected baseline.
- **Recovery Action:** Do not start rollout; investigate DB health or host environment errors before any write command.

### 1.2 Inspect Running Workers & Listeners
```powershell
Get-NetTCPConnection -LocalPort 8100,5173 -ErrorAction SilentlyContinue | Select-Object LocalAddress,LocalPort,State,OwningProcess
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'uvicorn|api\.main:app|vite|resii' -and $_.ProcessId -ne $PID } | Select-Object ProcessId,Name,CommandLine
```
- **Mode:** `Read-Only`
- **Expected Output:** Table of active API (`8100`) / Vite (`5173`) / Python worker PIDs (or empty if already stopped).
- **Failure / STOP Condition:** **STOP** progression if running processes appear and are not owned/approved to stop for the maintenance window.
- **Recovery Action:** Stop all identified processes in Section 1.3 before backup or DDL.

### 1.3 Stop Application Processes & Confirm Zero Writers
```powershell
# Run ONLY for PIDs returned in 1.2 (or stop Docker Compose if running via container):
# Stop-Process -Id <PID> -Force
# docker compose down
# docker compose -f infra/docker-compose.yml down

# Confirm zero listeners & zero worker processes remain:
$ports = Get-NetTCPConnection -LocalPort 8100,5173 -State Listen -ErrorAction SilentlyContinue
$procs = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'uvicorn|api\.main:app|vite|resii' -and $_.ProcessId -ne $PID }
if ($ports -or $procs) { throw "Active listeners or worker processes still running - aborting rollout" }
Write-Output "SHUTDOWN_CONFIRMED_ZERO_WRITERS"
```
- **Mode:** `Mutating (process termination — only when operator stops listed PIDs/containers)` / verification check `Read-Only`
- **Expected Output:** `SHUTDOWN_CONFIRMED_ZERO_WRITERS`
- **Failure / STOP Condition:** **STOP** if `Active listeners or worker processes still running` is raised or ports `8100`/`5173` remain in `Listen`.
- **Recovery Action:** Identify remaining `OwningProcess` PID or service manager (`sc.exe` / Task Scheduler / Docker) and halt it cleanly before Section 2.

---

## 2. Backup Creation, Source SHA-256 Parity & Separate-File Restoration Test

### 2.1 Ensure Quiescent WAL State (Zero Uncheckpointed WAL Frames)
```powershell
python -c "import os, sqlite3; wal='data/resii.db-wal'; sz=os.path.getsize(wal) if os.path.exists(wal) else 0; print('wal_bytes_before:', sz); c=sqlite3.connect('data/resii.db') if sz>0 else None; cp=c.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone() if c else 'SKIPPED_WAL_EMPTY'; c.close() if c else None; sz2=os.path.getsize(wal) if os.path.exists(wal) else 0; print('wal_checkpoint:', cp, 'wal_bytes_after:', sz2); assert sz2==0, f'Uncheckpointed WAL remains: {sz2} bytes'"
if ($LASTEXITCODE -ne 0) { throw "WAL quiesce verification failed" }
```
- **Mode:** `Read-Only` when `wal_bytes_before == 0`; `Mutating (WAL checkpoint to main DB)` ONLY if `wal_bytes_before > 0` while all Section 1.3 writers are stopped.
- **Expected Output:** `wal_bytes_before: 0`, `wal_checkpoint: SKIPPED_WAL_EMPTY`, `wal_bytes_after: 0` (or `wal_checkpoint: (0, <frames>, <frames>)`, `wal_bytes_after: 0`).
- **Failure / STOP Condition:** **STOP** if `wal_bytes_after != 0` or SQLite reports `database is locked`.
- **Recovery Action:** Re-run Section 1.3 to terminate remaining DB handles; never copy `data/resii.db` with non-zero `-wal` unless copying WAL consistently.

### 2.2 Create Backup & Verify Byte-Exact SHA-256 Parity Against Source
```powershell
$ts = Get-Date -Format "yyyyMMdd_HHmmss"
New-Item -ItemType Directory -Force -Path "data/backups" | Out-Null
$bak = "data/backups/resii_pre_search_rollout_$ts.db"

@"
import os, shutil, sqlite3, hashlib
src = 'data/resii.db'
dst = '$bak'
wal = 'data/resii.db-wal'
assert (os.path.getsize(wal) if os.path.exists(wal) else 0) == 0, 'WAL not empty'
shutil.copy2(src, dst)
h = lambda p: hashlib.sha256(open(p, 'rb').read()).hexdigest()
src_sha = h(src)
bak_sha = h(dst)
assert src_sha == bak_sha and os.path.getsize(src) == os.path.getsize(dst), f'SHA mismatch src={src_sha} bak={bak_sha}'
print('BACKUP_CREATED:', dst)
print('src_sha256:', src_sha)
print('bak_sha256:', bak_sha)
print('sha_match:', src_sha == bak_sha)
"@ | python -
if ($LASTEXITCODE -ne 0) { throw "Backup creation or source SHA-256 comparison failed" }
```
*(Note: Because `sqlite3.Connection.backup()` updates SQLite header change-counter bytes `[27]` and `[95]` on save, cold `shutil.copy2` after confirming stopped writers + zero-byte `-wal` yields a byte-for-byte identical backup so `src_sha256 == bak_sha256`.)*
- **Mode:** `Mutating (writes new backup file $bak; data/resii.db unchanged)`
- **Expected Output:** `BACKUP_CREATED: data/backups/resii_pre_search_rollout_<ts>.db`, identical 64-char `src_sha256` and `bak_sha256`, `sha_match: True`.
- **Failure / STOP Condition:** **STOP** if `src_sha256 != bak_sha256`, byte lengths differ, or exit code `!= 0`.
- **Recovery Action:** Delete incomplete `$bak`, verify disk space (`Get-PSDrive E`) and stopped writers, and retry Section 2.1–2.2.

### 2.3 Separate-File Restoration Verification Test
```powershell
$verify_bak = "data/backups/resii_restore_verify_$ts.db"
@"
import os, shutil, sqlite3, hashlib
bak = '$bak'
ver = '$verify_bak'
shutil.copy2(bak, ver)
h = lambda p: hashlib.sha256(open(p, 'rb').read()).hexdigest()
assert h(bak) == h(ver), 'Verify copy SHA mismatch'
cs = sqlite3.connect('file:data/resii.db?mode=ro', uri=True)
cv = sqlite3.connect(f'file:{ver}?mode=ro', uri=True)
s_int = cs.execute('PRAGMA integrity_check').fetchone()
v_int = cv.execute('PRAGMA integrity_check').fetchone()
s_jobs = cs.execute('SELECT is_active, COUNT(*) FROM job_listings GROUP BY is_active ORDER BY is_active').fetchall()
v_jobs = cv.execute('SELECT is_active, COUNT(*) FROM job_listings GROUP BY is_active ORDER BY is_active').fetchall()
s_apps = cs.execute('SELECT COUNT(*) FROM job_applications').fetchone()[0]
v_apps = cv.execute('SELECT COUNT(*) FROM job_applications').fetchone()[0]
s_ver = cs.execute('SELECT version_num FROM alembic_version').fetchall()
v_ver = cv.execute('SELECT version_num FROM alembic_version').fetchall()
cs.close()
cv.close()
assert v_int == ('ok',) and v_int == s_int and v_jobs == s_jobs and v_apps == s_apps and v_ver == s_ver, f'Mismatch: int={v_int} jobs={v_jobs} apps={v_apps} ver={v_ver}'
print('SEPARATE_FILE_RESTORE_TEST_PASSED', {'integrity': v_int, 'jobs': v_jobs, 'apps': v_apps, 'alembic_version': v_ver})
"@ | python -
if ($LASTEXITCODE -ne 0) { throw "Separate-file restoration test failed" }
Remove-Item -Force -ErrorAction SilentlyContinue "$verify_bak"
```
- **Mode:** `Mutating (writes and deletes temporary verification file $verify_bak; data/resii.db untouched)`
- **Expected Output:** `SEPARATE_FILE_RESTORE_TEST_PASSED {'integrity': ('ok',), 'jobs': [(0, 339), (1, 10615)], 'apps': <N>, 'alembic_version': []}`
- **Failure / STOP Condition:** **STOP** if `integrity != ('ok',)` or any row count / revision / SHA-256 differs from `data/resii.db`.
- **Recovery Action:** Clean up `$verify_bak`, discard suspect `$bak`, re-verify Section 1.3 + 2.1 + 2.2 before touching migrations.

---

## 3. Explicit Schema Verification, Alembic Stamp & Upgrade to `e4f5a6b7c8d9`

### 3.0 Explicit Revision & Schema Verification Gate (Never Infer from Ordering Alone)
```powershell
@'
import sqlite3
c = sqlite3.connect('file:data/resii.db?mode=ro', uri=True)
ver = [r[0] for r in c.execute('SELECT version_num FROM alembic_version')]
tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
idxs = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='index'")}
trgs = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
cols = lambda t: {r[1]: r[2] for r in c.execute(f'PRAGMA table_info({t})')}
ext = cols('extension_tokens')
pair = cols('extension_pairing_codes')
app = cols('job_applications')
job = cols('job_listings')
req_trgs = {
    'trg_job_listings_fts_ai', 'trg_job_listings_fts_au', 'trg_job_listings_fts_ad',
    'trg_job_listings_tri_ai', 'trg_job_listings_tri_au', 'trg_job_listings_tri_ad',
}
req_job_cols = {'canonical_url', 'canonical_job_id', 'normalized_functions', 'search_updated_at'}
inter_revs = {'31cd2d08a62a', '313b778d5be3', 'f7a8b9c0d1e2', 'a9b8c7d6e5f4', 'b1c2d3e4f5a6', 'c2d3e4f5a6b7', 'd3e4f5a6b7c8'}
c.close()
if ver == [] and {'revoked_at', 'device_label'} <= set(ext) and {'failed_attempts', 'locked_until'} <= set(pair) and app.get('job_id') == 'VARCHAR(64)' and not ({'job_listings_fts', 'job_listings_trigram', 'job_dedup_audit'} & tables):
    action = 'STAMP_31cd2d08a62a_THEN_UPGRADE'
elif len(ver) == 1 and ver[0] == 'e4f5a6b7c8d9' and {'job_listings_fts', 'job_listings_trigram', 'job_dedup_audit'} <= tables and req_job_cols <= set(job) and 'ix_job_active_facets' in idxs and req_trgs <= trgs and app.get('job_id') != 'VARCHAR(64)':
    action = 'ALREADY_AT_HEAD_VERIFIED'
elif len(ver) == 1 and ver[0] in inter_revs:
    action = 'INSPECT_INTERMEDIATE_BEFORE_UPGRADE'
else:
    action = 'ABORT_SCHEMA_REVISION_MISMATCH'
print({
    'alembic_version': ver, 'action': action,
    'ext_has_device_label': 'device_label' in ext,
    'pair_has_locked_until': 'locked_until' in pair,
    'job_id_type': app.get('job_id'),
    'has_fts': 'job_listings_fts' in tables,
    'has_tri': 'job_listings_trigram' in tables,
    'has_dedup': 'job_dedup_audit' in tables,
    'has_facet_idx': 'ix_job_active_facets' in idxs,
    'trg_count': len(req_trgs & trgs),
})
assert action in ('STAMP_31cd2d08a62a_THEN_UPGRADE', 'ALREADY_AT_HEAD_VERIFIED'), f'Blocked action={action}'
'@ | python -
if ($LASTEXITCODE -ne 0) { throw "Explicit revision and schema gate failed - STOP" }
```
- **Mode:** `Read-Only`
- **Expected Output (fresh production rollout):** `'alembic_version': []`, `'action': 'STAMP_31cd2d08a62a_THEN_UPGRADE'`, `'job_id_type': 'VARCHAR(64)'`, `'has_fts': False`, `'has_tri': False`, `'has_dedup': False`, `'has_facet_idx': False`, `'trg_count': 0`.
- **Failure / STOP Condition:** **STOP** if `action` is `'ABORT_SCHEMA_REVISION_MISMATCH'` or `'INSPECT_INTERMEDIATE_BEFORE_UPGRADE'`. Never infer readiness from revision strings alone without matching physical schema checks.
- **Recovery Action:** Manually inspect `sqlite_master` and `PRAGMA table_info(...)` vs `api/migrations/versions/` before issuing any `stamp` or `upgrade`. Only skip Section 3.1 + 3.2 if `action == 'ALREADY_AT_HEAD_VERIFIED'`.

### 3.1 Stamp Baseline (`31cd2d08a62a`)
*(Execute ONLY when Section 3.0 returned `action == 'STAMP_31cd2d08a62a_THEN_UPGRADE'`.)*
```powershell
python -m alembic stamp 31cd2d08a62a
if ($LASTEXITCODE -ne 0) { throw "Alembic stamp failed" }
python -m alembic current
```
- **Mode:** `Mutating (creates/populates alembic_version table with 31cd2d08a62a)`
- **Expected Output:** `INFO  [alembic.runtime.migration] Running stamp_revision  -> 31cd2d08a62a` followed by `31cd2d08a62a`.
- **Failure / STOP Condition:** **STOP** if exit code `!= 0` or `alembic current` does not print `31cd2d08a62a`.
- **Recovery Action:** Execute **Section 8 Stage A** (or Stage D backup restore if DB locked/corrupted).

### 3.2 Upgrade Schema to `e4f5a6b7c8d9`
*(Execute ONLY when Section 3.0 returned `STAMP_31cd2d08a62a_THEN_UPGRADE` [after 3.1] or manually verified intermediate `UPGRADE_ONLY`.)*
```powershell
python -m alembic upgrade head
if ($LASTEXITCODE -ne 0) { throw "Alembic upgrade failed - execute Section 8 Stage A/D recovery" }
python -m alembic current
```
*(Applies strictly: `313b778d5be3` -> `f7a8b9c0d1e2` -> `a9b8c7d6e5f4` [includes initial FTS5/trigram rebuild] -> `b1c2d3e4f5a6` -> `c2d3e4f5a6b7` -> `d3e4f5a6b7c8` -> `e4f5a6b7c8d9`.)*
- **Mode:** `Mutating (DDL + FTS5/trigram index population)`
- **Expected Output:** Final line `e4f5a6b7c8d9 (head)` with clean exit `0`.
- **Failure / STOP Condition:** **STOP** if exit code `!= 0` or `alembic current` != `e4f5a6b7c8d9 (head)`.
- **Recovery Action:** Execute **Section 8 Stage A** immediately (or **Stage D** if failure occurred inside `a9b8c7d6e5f4` or any `_alembic_tmp_*` table remains).

### 3.3 Alembic Schema Diff Check
```powershell
python -m alembic check
Write-Output "alembic_check_exit_code=$LASTEXITCODE"
```
- **Mode:** `Read-Only`
- **Expected Output:** Exits with code **`1`** (`AutogenerateDiffsDetected`) listing **strictly the 3 documented non-job legacy diffs**:
  1. `managed_files.is_immutable` (`nullable True -> False`)
  2. `resumes.original_page_count` (`nullable True -> False`)
  3. `sessions` index `ix_sessions_revoked_last_active`
- **Failure / STOP Condition:** **STOP** if output contains **any** diff on `job_listings`, `job_applications`, `job_sync_logs`, `job_dedup_audit`, or `companies`.
- **Recovery Action:** Execute **Section 8 Stage A / D** before proceeding to Section 4.

---

## 4. Taxonomy Backfill & Deduplication (Dry-Run -> Pre-Execution Gate -> Execution)

### 4.1 Taxonomy Backfill (Also Rebuilds & Optimizes FTS5/Trigram Indexes)
*(Keep API/scheduler stopped during execution because `backfill_job_metadata` temporarily drops update triggers across its bulk loop.)*
```powershell
python -c "import json; from api.db import SessionLocal; from api.jobs_engine.backfill import backfill_job_metadata; db=SessionLocal(); res=backfill_job_metadata(db); db.close(); print(json.dumps(res, indent=2))"
if ($LASTEXITCODE -ne 0) { throw "Taxonomy backfill failed" }
```
- **Mode:** `Mutating (updates normalized metadata on job_listings + rebuilds FTS5/trigram)`
- **Expected Output:** JSON with `"status": "completed"`, `"processed": 10954`, `"fts_rebuild": {"status": "rebuilt", "indexed": 10615, "backend": "sqlite_fts5"}`.
- **Failure / STOP Condition:** **STOP** if exit code `!= 0`, `status != "completed"`, or `fts_rebuild.indexed` != active count (`10615`).
- **Recovery Action:** Re-verify workers stopped, inspect traceback, run **Section 8 Stage B** (if DB integrity is `'ok'` and only indexes drifted) or **Stage D** (full backup restore).

### 4.2 Deduplication DRY-RUN (Zero Writes — Full Group Listing)
```powershell
@'
import json
from api.db import SessionLocal
from api.jobs_engine.dedup import deduplicate_job_listings
db = SessionLocal()
res = deduplicate_job_listings(db, dry_run=True, sample_limit=5000)
db.close()
assert res['dry_run'] is True and res['duplicates_merged'] == 0
assert len(res['sample_groups']) == res['duplicate_groups'], f"Truncated groups: {len(res['sample_groups'])} != {res['duplicate_groups']}"
open('data/backups/dedup_dry_run_preview.json', 'w', encoding='utf-8').write(json.dumps(res, indent=2))
print(json.dumps({
    'dry_run': res['dry_run'], 'active_scanned': res['active_scanned'],
    'duplicate_groups': res['duplicate_groups'], 'duplicates_detected': res['duplicates_detected'],
    'duplicates_merged': res['duplicates_merged'], 'rejected_borderline_count': res['rejected_borderline_count'],
    'preview_file': 'data/backups/dedup_dry_run_preview.json',
}, indent=2))
'@ | python -
if ($LASTEXITCODE -ne 0) { throw "Dedup dry-run failed" }
```
- **Mode:** `Read-Only` on `data/resii.db` (writes JSON preview artifact to `data/backups/dedup_dry_run_preview.json`)
- **Expected Output:** `dry_run: true`, `active_scanned: 10615`, `duplicates_merged: 0`, full `duplicate_groups` saved to `dedup_dry_run_preview.json` with zero truncation.
- **Failure / STOP Condition:** **STOP** if `duplicates_merged != 0`, `active_scanned != 10615`, or `sample_groups` length `< duplicate_groups`.
- **Recovery Action:** Do not run Section 4.3; investigate unexpected scan count or truncation (`sample_limit`).

### 4.2.1 Deduplication Pre-Execution Gate (Mandatory Review & Stability Check)
```powershell
# 1. Inspect EVERY proposed duplicate group from data/backups/dedup_dry_run_preview.json:
@'
import json, sqlite3
p = json.load(open('data/backups/dedup_dry_run_preview.json', encoding='utf-8'))
print(f"TOTAL_GROUPS={p['duplicate_groups']} TOTAL_LOSERS={p['duplicates_detected']} REJECTED={p['rejected_borderline_count']}")
for i, g in enumerate(p['sample_groups']):
    losers = [(l['id'], l['title'], l['location'], l['source']) for l in g['losers']]
    print(f"[{i+1}] win={g['winner_id']} | {g['winner_title']} @ {g['winner_company']} ({g['winner_location']}) [{g['winner_source']}] -> losers={losers}")
c = sqlite3.connect('file:data/resii.db?mode=ro', uri=True)
act = c.execute('SELECT COUNT(*) FROM job_listings WHERE is_active=1').fetchone()[0]
tot = c.execute('SELECT COUNT(*) FROM job_listings').fetchone()[0]
max_upd = c.execute('SELECT MAX(updated_at) FROM job_listings').fetchone()[0]
c.close()
assert act == p['active_scanned'], f"Source count drifted: db={act} vs dry_run={p['active_scanned']}"
print({'db_active_now': act, 'db_total_now': tot, 'max_updated_at': max_upd, 'stable_vs_preview': act == p['active_scanned']})
'@ | python -
if ($LASTEXITCODE -ne 0) { throw "Dedup pre-execution gate failed" }
```
- **Mode:** `Read-Only`
- **Expected Output:** Prints all `TOTAL_GROUPS` proposed winner/loser pairs (`1..N`), `stable_vs_preview: True`, `db_active_now == 10615`.
- **Failure / STOP Condition:** **STOP** if:
  1. Any printed group merges distinct locations/countries, distinct requisitions, or false positives.
  2. `stable_vs_preview != True` (indicating active count or source jobs changed since dry-run `4.2`).
  3. `TOTAL_LOSERS` materially exceeds expected duplicate rate (e.g., `> 500` on `10,615` jobs).
- **Recovery Action:** Abort Section 4.3; if source changed, confirm workers stopped and re-run Section 4.2; if false-positive rules spotted, fix `api/jobs_engine/dedup.py` in dev before rollout.

### 4.3 Deduplication EXECUTION (`dry_run=False`)
```powershell
python -c "import json; from api.db import SessionLocal; from api.jobs_engine.dedup import deduplicate_job_listings; prev=json.load(open('data/backups/dedup_dry_run_preview.json', encoding='utf-8')); db=SessionLocal(); res=deduplicate_job_listings(db, dry_run=False); db.close(); print(json.dumps({k:v for k,v in res.items() if k not in ('sample_groups','sample_rejected')}, indent=2)); assert res['merge_batch_id'] and res['active_scanned']==prev['active_scanned'] and res['duplicate_groups']==prev['duplicate_groups'] and res['duplicates_detected']==prev['duplicates_detected'] and res['duplicates_merged']==res['duplicates_detected'], f'Preview/Execution mismatch: {res} vs {prev}'"
if ($LASTEXITCODE -ne 0) { throw "Dedup execution failed or diverged from dry-run preview" }
```
*(Record the printed `merge_batch_id` — e.g. `$batch = "dedup_xxxxxxxxxxxx"` — immediately.)*
- **Mode:** `Mutating (soft-merges duplicate losers in job_listings, syncs FTS5/trigram triggers, inserts job_dedup_audit rows)`
- **Expected Output:** `dry_run: false`, non-null `merge_batch_id`, `active_scanned == 10615`, `duplicates_merged == duplicates_detected == prev.duplicates_detected`.
- **Failure / STOP Condition:** **STOP** if `merge_batch_id` is empty, `duplicates_merged != prev['duplicates_detected']`, or `active_scanned != prev['active_scanned']`.
- **Recovery Action:** Execute **Section 8 Stage C** (`restore_dedup_merge(db, merge_batch_id='<merge_batch_id>')`) immediately; if interrupted/corrupt, verify DB integrity or run **Stage D**.

---

## 5. SQL Verification (Active/Inactive Counts, FTS5, Trigram, Indexes & Dedup Audit)

```powershell
@'
import sqlite3
from collections import Counter
c = sqlite3.connect('file:data/resii.db?mode=ro', uri=True)
act = {r[0] for r in c.execute('SELECT id FROM job_listings WHERE is_active=1')}
inact = {r[0] for r in c.execute('SELECT id FROM job_listings WHERE is_active=0')}
fts = [r[1] for r in c.execute('SELECT rowid, job_id FROM job_listings_fts')]
tri = [r[1] for r in c.execute('SELECT rowid, job_id FROM job_listings_trigram')]
fts_mis = c.execute('SELECT COUNT(*) FROM job_listings_fts f LEFT JOIN job_listings j ON j.rowid=f.rowid WHERE j.id IS NULL OR j.is_active!=1 OR f.job_id!=j.id').fetchone()[0]
tri_mis = c.execute('SELECT COUNT(*) FROM job_listings_trigram t LEFT JOIN job_listings j ON j.rowid=t.rowid WHERE j.id IS NULL OR j.is_active!=1 OR t.job_id!=j.id').fetchone()[0]
idxs = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='index'")}
trgs = sorted(r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='trigger'"))
daud = c.execute("SELECT status, COUNT(*) FROM job_dedup_audit GROUP BY status ORDER BY status").fetchall()
merged_cnt = c.execute("SELECT COUNT(*) FROM job_listings WHERE is_active=0 AND verification_status='duplicate_merged' AND canonical_job_id IS NOT NULL").fetchone()[0]
sample_hits = c.execute('SELECT COUNT(*) FROM job_listings_fts WHERE job_listings_fts MATCH \'"Machine Learning"\'').fetchone()[0]
c.close()
m = {
    'active': len(act), 'inactive': len(inact), 'total': len(act) + len(inact),
    'fts': len(fts), 'tri': len(tri),
    'missing_fts': len(act - set(fts)), 'extra_fts': len(set(fts) - act),
    'missing_tri': len(act - set(tri)), 'extra_tri': len(set(tri) - act),
    'in_inactive': len(set(fts) & inact), 'orphaned': len(set(fts) - (act | inact)),
    'dups': sum(1 for v in Counter(fts).values() if v > 1),
    'fts_mis': fts_mis, 'tri_mis': tri_mis,
    'has_facet_idx': 'ix_job_active_facets' in idxs, 'triggers': trgs,
    'dedup_audit': daud, 'merged_losers': merged_cnt, 'fts_ml_hits': sample_hits,
}
print(m)
assert m['total'] == 10954 and all(m[k] == 0 for k in ('missing_fts', 'extra_fts', 'missing_tri', 'extra_tri', 'in_inactive', 'orphaned', 'dups', 'fts_mis', 'tri_mis')) and m['has_facet_idx'] and len(trgs) == 6 and sample_hits > 0, 'Parity assertion failed'
'@ | python -
if ($LASTEXITCODE -ne 0) { throw "SQL parity check failed - do not start API traffic" }
```
- **Mode:** `Read-Only`
- **Expected Output:** `total=10954`, `missing_fts=0`, `extra_fts=0`, `missing_tri=0`, `extra_tri=0`, `in_inactive=0`, `orphaned=0`, `dups=0`, `fts_mis=0`, `tri_mis=0`, `has_facet_idx=True`, 6 triggers present, `dedup_audit == [('applied', merged_losers)]`, `fts_ml_hits > 0`.
- **Failure / STOP Condition:** **STOP** if exit code `!= 0` or **any** parity metric is non-zero / missing index / missing trigger.
- **Recovery Action:** Execute **Section 8 Stage B** (strictly after confirming `PRAGMA integrity_check == ('ok',)` and `0` running writers) or **Stage D** if integrity check fails.

---

## 6. Build, Service Start & Smoke Tests (API, Frontend, Auth, Tracking)

### 6.1 Build Production Frontend
```powershell
npm --prefix web run build
if ($LASTEXITCODE -ne 0) { throw "Frontend build failed" }
```
- **Mode:** `Mutating (rebuilds web/dist static assets)`
- **Expected Output:** `tsc && vite build` exits `0`, writing `web/dist/assets/JobsFeedPage-*.js`.
- **Failure / STOP Condition:** **STOP** if TypeScript or Vite build fails (`$LASTEXITCODE -ne 0`).
- **Recovery Action:** Fix build issue or check out prior release commit; do not serve stale `web/dist`.

### 6.2 Start Production API & Confirm Health Before Smoke Tests
```powershell
# Start API via supervisor / Docker / dedicated terminal:
# python -m uvicorn api.main:app --host 0.0.0.0 --port 8100

python -c "import httpx; h=httpx.get('http://127.0.0.1:8100/api/health', timeout=10.0); print(h.status_code, h.text); assert h.status_code==200 and h.json().get('status')=='healthy'"
if ($LASTEXITCODE -ne 0) { throw "API failed health check on port 8100" }
```
- **Mode:** `Mutating (starts API server process)` / `Read-Only` HTTP `/api/health`
- **Expected Output:** `200 {"status": "healthy", ...}`
- **Failure / STOP Condition:** **STOP** if `/api/health != 200` or server crashes on startup.
- **Recovery Action:** Stop API immediately, inspect startup logs (`init_db()` / port conflict), restore via **Stage D** if schema incompatible.

### 6.3 API, Search, Auth, CSRF & Application-Tracking Smoke Test (Verified Cleanup)
```powershell
# Set $env:SMOKE_EMAIL and $env:SMOKE_PASSWORD for a valid smoke test account first:
@'
import os, httpx
b = 'http://127.0.0.1:8100'
c = httpx.Client(base_url=b, timeout=20.0)
aid = None
csrf = None
created_job_id = None
try:
    h = c.get('/api/health')
    assert h.status_code == 200 and h.json()['status'] == 'healthy', h.text
    cnt = c.get('/api/jobs/count')
    assert cnt.status_code == 200 and cnt.json()['count'] > 10000
    tax = c.get('/api/jobs/taxonomy')
    assert tax.status_code == 200 and len(tax.json()['functions']) >= 10
    f1 = c.get('/api/jobs/feed', params={'query': '"Machine Learning" -Senior', 'page_size': 5})
    assert f1.status_code == 200 and f1.json()['search_meta']['retrieval_scope'] == 'full_database'
    f2 = c.get('/api/jobs/feed', params={'query': 'Machne Learning', 'page_size': 5})
    assert f2.status_code == 200 and f2.json()['search_meta']['fuzzy_used'] is True
    f3 = c.get('/api/jobs/feed', params={'query': 'Remote GenAI Intern Bengaluru', 'page_size': 5})
    assert f3.status_code == 200 and 'remote' in (f3.json()['interpreted_intent'].get('workplace_types') or [])
    anon_job = f1.json()['jobs'][0]
    assert anon_job['match_percentage'] is None and anon_job['match_report']['status'] == 'no_resume'
    lg = c.post('/api/auth/login', json={'email': os.environ['SMOKE_EMAIL'], 'password': os.environ['SMOKE_PASSWORD']})
    assert lg.status_code == 200, lg.text
    csrf = c.cookies.get('resii_csrf')
    assert csrf
    no_csrf = c.post('/api/jobs/applications', json={'job_id': anon_job['id'], 'title': anon_job['title'], 'company': anon_job['company'], 'stage': 'applied'})
    assert no_csrf.status_code == 403
    app_r = c.post('/api/jobs/applications', headers={'X-CSRF-Token': csrf}, json={'job_id': anon_job['id'], 'title': anon_job['title'], 'company': anon_job['company'], 'stage': 'applied'})
    assert app_r.status_code in (200, 201), app_r.text
    aid = app_r.json()['id']
    created_job_id = anon_job['id']
    hid = c.get('/api/jobs/feed', params={'query': '"Machine Learning" -Senior', 'exclude_applied': 'true', 'page_size': 20})
    assert hid.status_code == 200 and all(j['id'] != created_job_id for j in hid.json()['jobs'])
    print('CORE_SMOKE_ASSERTIONS_PASSED', {'active_count': cnt.json()['count'], 'typo_corrected': f2.json()['search_meta']['corrected_query']})
finally:
    if aid is not None and csrf:
        del_r = c.delete(f'/api/jobs/applications/{aid}', headers={'X-CSRF-Token': csrf})
        assert del_r.status_code in (200, 204), f'Cleanup DELETE failed: {del_r.status_code} {del_r.text}'
        chk = c.get('/api/jobs/applications')
        assert chk.status_code == 200, chk.text
        rows = chk.json() if isinstance(chk.json(), list) else chk.json().get('applications', chk.json().get('items', []))
        assert all(str(r.get('id')) != str(aid) for r in rows), f'Smoke record {aid} still present after DELETE!'
        print('SMOKE_CLEANUP_VERIFIED_DELETED', {'deleted_application_id': aid})
'@ | python -
if ($LASTEXITCODE -ne 0) { throw "API/auth/tracking smoke test or cleanup verification failed" }
```
- **Mode:** `Mutating (logs in smoke user, temporarily inserts and deletes one test job_applications row)`
- **Expected Output:** `CORE_SMOKE_ASSERTIONS_PASSED ...` followed by `SMOKE_CLEANUP_VERIFIED_DELETED {'deleted_application_id': <id>}`.
- **Failure / STOP Condition:** **STOP** if any assertion fails, anonymous results return non-null `match_percentage`, unauthenticated CSRF check `!= 403`, `exclude_applied=true` returns the created job, OR `SMOKE_CLEANUP_VERIFIED_DELETED` does not confirm `aid` absence.
- **Recovery Action:** Inspect server logs; manually delete any leftover test `job_applications` row if cleanup failed; halt traffic or execute **Section 8 Stage C/D** depending on failure type.

### 6.4 Frontend Manual Browser Verification
1. Open `/jobs` in Chrome/Edge against the production origin (`http://localhost:5173/jobs` or production domain).
2. Confirm zero console errors and zero HTTP `>= 400` network errors; verify no-resume `Upload Resume to Match`, authenticated `score_breakdown`, syntax hints, recent search history (`max 5` + `×` delete + clear), Advanced Filters + `Hide Applied`, and `Track` -> `Tracked`.
- **Mode:** `Read-Only` (visual QA; revert any test `Track` click if performed manually)
- **Expected Output:** Clean render, accurate UI counts, working filters, and zero console/network errors.
- **Failure / STOP Condition:** **STOP** if JS runtime exceptions, HTTP `500` responses, CORS/CSRF errors, or fabricated match data appear.
- **Recovery Action:** Stop rollout traffic, rebuild/roll back frontend bundle or execute **Section 8 Stage D** if backend state regressed.

---

## 7. Final Post-Deployment Verification Gate

Run this consolidated gate after Sections 1–6 pass and **before** announcing production rollout completion:

```powershell
python -m alembic current
python -m alembic check
Write-Output "alembic_check_exit=$LASTEXITCODE"
@'
import sqlite3
c = sqlite3.connect('file:data/resii.db?mode=ro', uri=True)
ver = [r[0] for r in c.execute('SELECT version_num FROM alembic_version')]
act = c.execute('SELECT COUNT(*) FROM job_listings WHERE is_active=1').fetchone()[0]
inact = c.execute('SELECT COUNT(*) FROM job_listings WHERE is_active=0').fetchone()[0]
merged = c.execute("SELECT COUNT(*) FROM job_listings WHERE is_active=0 AND verification_status='duplicate_merged' AND canonical_job_id IS NOT NULL").fetchone()[0]
applied = c.execute("SELECT COUNT(*) FROM job_dedup_audit WHERE status='applied'").fetchone()[0]
batches = c.execute("SELECT DISTINCT merge_batch_id FROM job_dedup_audit WHERE status='applied'").fetchall()
fts = c.execute('SELECT COUNT(*) FROM job_listings_fts').fetchone()[0]
tri = c.execute('SELECT COUNT(*) FROM job_listings_trigram').fetchone()[0]
fts_mis = c.execute('SELECT COUNT(*) FROM job_listings_fts f LEFT JOIN job_listings j ON j.rowid=f.rowid WHERE j.id IS NULL OR j.is_active!=1 OR f.job_id!=j.id').fetchone()[0]
tri_mis = c.execute('SELECT COUNT(*) FROM job_listings_trigram t LEFT JOIN job_listings j ON j.rowid=t.rowid WHERE j.id IS NULL OR j.is_active!=1 OR t.job_id!=j.id').fetchone()[0]
idxs = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='index'")}
trgs = sorted(r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='trigger'"))
c.close()
assert ver == ['e4f5a6b7c8d9']
assert act == fts == tri and fts_mis == 0 and tri_mis == 0
assert act + inact == 10954 and act == 10615 - applied and inact == 339 + applied and merged == applied
assert 'ix_job_active_facets' in idxs and len(trgs) == 6
print('FINAL_VERIFICATION_GATE_PASSED', {
    'alembic_head': ver[0], 'active': act, 'inactive': inact,
    'applied_dedups': applied, 'merged_losers': merged, 'batches': [b[0] for b in batches],
    'fts': fts, 'tri': tri, 'fts_mis': fts_mis, 'tri_mis': tri_mis,
    'has_facet_idx': True, 'triggers': len(trgs),
})
'@ | python -
if ($LASTEXITCODE -ne 0) { throw "FINAL VERIFICATION GATE FAILED" }
```
*(Manually confirm in `alembic check` output that the ONLY 3 reported diffs remain `managed_files.is_immutable`, `resumes.original_page_count`, and `ix_sessions_revoked_last_active` — zero `job_*` diffs — and confirm Section 6.3 printed both `CORE_SMOKE_ASSERTIONS_PASSED` and `SMOKE_CLEANUP_VERIFIED_DELETED`.)*
- **Mode:** `Read-Only`
- **Expected Output:** `e4f5a6b7c8d9 (head)`, `alembic_check_exit=1` (strictly 3 documented non-job diffs), and `FINAL_VERIFICATION_GATE_PASSED` with exact baseline count arithmetic (`10615 - applied == active`, `339 + applied == inactive`), `0` index mismatches, and verified `applied_dedups == merged_losers`.
- **Failure / STOP Condition:** **STOP** if **any** assertion fails, any unexpected schema diff appears, or smoke cleanup was not verified.
- **Recovery Action:** Trigger **Section 8 Stage B** (if integrity is `'ok'` and only FTS5/trigram drifted), **Stage C** (if dedup audit mismatch / bad merges), or **Stage D** (schema corruption / unrecoverable partial failure).

---

## 8. Stage-by-Stage Recovery Commands

### Stage A — Recovery from Failed Stamp or Partial Migration Failure
```powershell
# Stop all workers first (Section 1.3), then inspect Alembic state and temp/search objects:
python -m alembic current
@'
import sqlite3
c = sqlite3.connect('file:data/resii.db?mode=ro', uri=True)
print('integrity:', c.execute('PRAGMA integrity_check').fetchone())
print('objs:', c.execute("SELECT type, name FROM sqlite_master WHERE name LIKE '_alembic_tmp%' OR name LIKE 'job_%' OR name LIKE 'trg_job_%' ORDER BY type, name").fetchall())
c.close()
'@ | python -
```
- **Mode:** `Read-Only` (diagnostic); follow-up `alembic downgrade` is `Mutating`
- **Expected Output:** Clean `integrity: ('ok',)`, zero `_alembic_tmp_*` tables, and clear current revision.
- **Failure / STOP Condition:** If interrupted inside `a9b8c7d6e5f4`, any `_alembic_tmp_*` table exists, or `integrity != ('ok',)`, **do not run `alembic downgrade`** — proceed directly to **Stage D**.
- **Recovery Action:** Only if `_alembic_tmp_*` is absent AND `integrity == ('ok',)`, run `python -m alembic downgrade 31cd2d08a62a` (confirming target prior revision), check `python -m alembic current`, otherwise run **Stage D**.

### Stage B — Conditional Search-Index Rebuild Recovery
```powershell
# Step B1: Mandatory Shutdown + Integrity Pre-Gate (Read-Only)
$ports = Get-NetTCPConnection -LocalPort 8100,5173 -State Listen -ErrorAction SilentlyContinue
$procs = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'uvicorn|api\.main:app|vite|resii' -and $_.ProcessId -ne $PID }
if ($ports -or $procs) { throw "STOP: Stop all API/worker processes before Stage B index rebuild" }
python -c "import sqlite3; c=sqlite3.connect('file:data/resii.db?mode=ro', uri=True); res=c.execute('PRAGMA integrity_check').fetchone(); c.close(); print('integrity:', res); assert res==('ok',), 'DB corrupt - STOP Stage B and run Stage D'"
if ($LASTEXITCODE -ne 0) { throw "Stage B pre-gate failed - do not rebuild indexes; inspect or execute Stage D" }

# Step B2: Mutating Index Rebuild (runs ONLY if Step B1 passed cleanly)
python -c "from api.db import SessionLocal; from api.jobs_engine.search import rebuild_search_index; db=SessionLocal(); print(rebuild_search_index(db)); db.close()"
if ($LASTEXITCODE -ne 0) { throw "Index rebuild failed - execute Stage D" }
```
- **Mode:** Step B1 `Read-Only`; Step B2 `Mutating (recreates/repopulates job_listings_fts and job_listings_trigram)`
- **Expected Output:** `integrity: ('ok',)` followed by `{'status': 'rebuilt', 'indexed': <active_count>, 'backend': 'sqlite_fts5'}`.
- **Failure / STOP Condition:** **STOP** Step B immediately if workers are running or `PRAGMA integrity_check != ('ok',)`.
- **Recovery Action:** If integrity failed or rebuild raises error, execute **Stage D** (full backup restore). After successful Stage B2, re-run **Section 5** parity check before restarting workers.

### Stage C — Recovery from Bad / False-Positive Deduplication Batch (Reversible Restore)
```powershell
# Ensure workers stopped if offline, OR use admin HTTP endpoint with cookie + X-CSRF-Token.
# Replace <merge_batch_id> with the exact batch ID from Section 4.3:
python -c "from api.db import SessionLocal; from api.jobs_engine.dedup import restore_dedup_merge; db=SessionLocal(); print(restore_dedup_merge(db, merge_batch_id='<merge_batch_id>')); db.close()"
if ($LASTEXITCODE -ne 0) { throw "Dedup restore failed" }
```
*(Admin HTTP equivalent: `POST /api/jobs/dedup/restore?merge_batch_id=<merge_batch_id>` with admin auth cookie + `X-CSRF-Token`; missing/conflicting query selectors return `400`.)*
- **Mode:** `Mutating (restores job_listings pre-merge fields, respects post-merge edits, re-indexes FTS5/trigram, marks audit rows reverted)`
- **Expected Output:** JSON summary showing `restored` count equal to merged losers and `reverted` audit count.
- **Failure / STOP Condition:** **STOP** if `restore_dedup_merge` raises an error or **Section 5** shows post-restore index drift.
- **Recovery Action:** If index parity drifts after restore and `PRAGMA integrity_check == ('ok',)`, run **Stage B**; otherwise execute **Stage D**.

### Stage D — Full Point-in-Time Database Restoration from Backup

> [!CAUTION]
> **PERMANENT DATA-LOSS WARNING:** Overwriting `data/resii.db` with `$bak` is destructive and irreversible for post-backup activity. **Every database write committed after the `$bak` timestamp will be permanently lost** — including newly synced jobs, newly registered users, sessions, uploaded resumes, tailored resumes, job application tracker entries, and dedup audit logs. Never execute Stage D if **Stage B** or **Stage C** can cleanly recover the state.

```powershell
# 1. Confirm ZERO listeners / workers remain (Section 1.3):
$ports = Get-NetTCPConnection -LocalPort 8100,5173 -State Listen -ErrorAction SilentlyContinue
$procs = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'uvicorn|api\.main:app|vite|resii' -and $_.ProcessId -ne $PID }
if ($ports -or $procs) { throw "STOP: Active listeners or worker processes detected - shut down before Stage D restore" }

# 2. Verify backup file path ($bak) integrity and counts BEFORE touching data/resii.db:
# $bak = "data/backups/resii_pre_search_rollout_<YYYYMMDD_HHMMSS>.db"
@"
import sqlite3, hashlib
p = '$bak'
c = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
bi = c.execute('PRAGMA integrity_check').fetchone()
bj = c.execute('SELECT is_active, COUNT(*) FROM job_listings GROUP BY is_active ORDER BY is_active').fetchall()
c.close()
bh = hashlib.sha256(open(p, 'rb').read()).hexdigest()
print({'bak': p, 'bak_integrity': bi, 'bak_jobs': bj, 'bak_sha256': bh})
assert bi == ('ok',)
"@ | python -
if ($LASTEXITCODE -ne 0) { throw "Backup verification failed - DO NOT overwrite data/resii.db" }

# 3. Require explicit human operator confirmation before destructive overwrite:
$confirm = Read-Host "DATA-LOSS WARNING: All writes after $bak are permanently lost. Type 'RESTORE-PROD-CONFIRM' to overwrite data/resii.db"
if ($confirm -ne "RESTORE-PROD-CONFIRM") { throw "Stage D restoration aborted by operator" }

# 4. Mutating overwrite: clear SQLite WAL/SHM sidecars and copy verified backup into place:
Remove-Item -Force -ErrorAction SilentlyContinue "data/resii.db-wal", "data/resii.db-shm"
Copy-Item -Force "$bak" "data/resii.db"

# 5. Read-only verification of restored database & exact SHA-256 identity:
@"
import sqlite3, hashlib
b = '$bak'
r = 'data/resii.db'
h = lambda p: hashlib.sha256(open(p, 'rb').read()).hexdigest()
c = sqlite3.connect(f'file:{r}?mode=ro', uri=True)
ri = c.execute('PRAGMA integrity_check').fetchone()
rv = c.execute('SELECT version_num FROM alembic_version').fetchall()
rj = c.execute('SELECT is_active, COUNT(*) FROM job_listings GROUP BY is_active ORDER BY is_active').fetchall()
c.close()
bh = h(b)
rh = h(r)
assert ri == ('ok',) and bh == rh, f'Restore verification failed: integrity={ri} sha_eq={bh == rh}'
print('STAGE_D_RESTORE_VERIFIED', {'integrity': ri, 'alembic_version': rv, 'jobs': rj, 'sha_match': True, 'sha256': rh})
"@ | python -
if ($LASTEXITCODE -ne 0) { throw "Post-restore verification FAILED - keep services stopped and escalate" }
```
- **Mode:** Steps 1, 2, 5 `Read-Only`; Step 3 Interactive confirmation gate; Step 4 `Mutating (overwrites data/resii.db and clears WAL/SHM sidecars)`
- **Expected Output:** Interactive confirmation accepted, followed by `STAGE_D_RESTORE_VERIFIED {'integrity': ('ok',), 'alembic_version': [], 'jobs': [(0, 339), (1, 10615)], 'sha_match': True, ...}`.
- **Failure / STOP Condition:** **STOP** if workers remain running, backup integrity `!= ('ok',)`, operator declines `RESTORE-PROD-CONFIRM`, or restored SHA-256 != `$bak` SHA-256.
- **Recovery Action:** Keep API workers and scheduler completely stopped; inspect disk/filesystem health or alternate backup in `data/backups/` before restarting prior application version.
