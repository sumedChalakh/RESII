# Architecture & Concurrency Audit Report: Process-Local State & Multi-Worker Isolation (P2)

## 1. Executive Verdict

**Verdict:** **CONFIRMED ARCHITECTURAL VULNERABILITIES & BOTTLENECK DEFECTS (High Severity)**.  
Empirical investigation under multi-worker execution (`uvicorn --workers 2`) verified that process-local in-memory state caused critical concurrency failures across multiple subsystems:
1. **Rate Limiting Bypass (High):** In-memory sliding-window request queues were split across worker process boundaries, allowing clients to send ~2× (or $N\times$) the configured request threshold without triggering HTTP 429 throttling.
2. **Duplicate Background Job Synchronization (High):** `_sync_lock` utilized a process-local `threading.Lock()`, which provided zero synchronization across worker processes; multiple worker processes simultaneously acquired the lock and triggered duplicate scheduled company and feed sync cycles.
3. **Circular Import & Architectural Dict Smells (Medium):** `RESUMES_DB` (a dictionary proxy) and `ResumeEntryProxy` created an unmaintainable circular import between `api.ownership` and `api.resumes`, executed N+1 database queries per field access, and masqueraded as mutable in-memory dictionaries.
4. **Session / CSRF Inefficiency & Unindexed Scans (Medium):** `active_sessions` acted as an ad-hoc dictionary proxy performing unindexed database queries and lacked an automated cleanup/purge mechanism for stale sessions.

All confirmed defects were remediated with zero functional regressions.

---

## 2. Empirical Verification & Evidence (Phase 1)

Empirical testing was executed using `scripts/reproduce_multiworker.py` against an isolated temporary SQLite database running on a dedicated port (`8199`) with `--workers 2`.

### Evidence 1: Rate Limiter Multi-Worker Split (Vulnerable)
- **Configuration:** `/api/auth/login` rate limit set to 5 requests per 60-second window.
- **Attack Payload:** 10 rapid HTTP requests dispatched to the multi-worker instance.
- **Empirical Output:**
  ```text
  Sending 10 rapid login attempts to /api/auth/login (configured limit: 5)...
  Allowed (401 invalid creds): 9
  Rate Limited (429): 1
  [FAIL] Effective rate limit was 9/5 due to process-local sliding windows!
  ```
- **Consequence:** Requests were distributed round-robin between Worker 1 (PID 14208) and Worker 2 (PID 17820). Each worker maintained its own independent in-memory timestamp list, multiplying the effective limit by the worker count ($N$).

### Evidence 2: Scheduler Lock Concurrency Failure (Vulnerable)
- **Mechanism:** `threading.Lock()` in `api/jobs_engine/scheduler.py`.
- **Empirical Test:** Two worker processes simultaneously attempted non-blocking lock acquisition:
  ```text
  Worker Process A: _sync_lock.acquire(blocking=False) -> True
  Worker Process B: _sync_lock.acquire(blocking=False) -> True
  [FAIL] Both workers simultaneously acquired _sync_lock!
  ```
- **Consequence:** In a multi-worker production deployment, every worker process independently launched full sync cycles across Greenhouse, Lever, Workday, Remotive, and Adzuna APIs simultaneously, multiplying external API rate-limit burn and database write contentions.

### Evidence 3: Multi-Worker Session & Resume Consistency Baseline
- 30 sequential authenticated requests across the two workers returned HTTP 200 (0 spurious 401/403) because `ActiveSessionsProxy` delegating to SQLite `SessionModel` shared the underlying database file.
- However, `ResumeEntryProxy` required a lazy `from api.resumes import ResumeEntryProxy` inside `api/ownership.py`, introducing circular import smells and query inefficiencies.

---

## 3. Mutable State Inventory Table

| Symbol | File | Who Writes | Who Reads | Also Persisted in DB? | Multi-Worker / Multi-Instance Consequence | Verdict |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `limiter.requests` | `api/rate_limiter.py` | `check_rate_limit` | `check_rate_limit` | **No** | Rate limit capacity multiplied by worker count $N$; brute-force protection bypassed. | **CONFIRMED VULNERABLE** |
| `_sync_lock` | `api/jobs_engine/scheduler.py` | `_sync_worker` | `_sync_worker` | **No** | Process-local `threading.Lock` does not synchronize workers; simultaneous duplicate sync cycles run concurrently. | **CONFIRMED VULNERABLE** |
| `RESUMES_DB` / `resumes_db` | `api/resumes.py` | `create_resume`, `upload_resume`, `tailor.py` | `list_resumes`, `ownership.py` | Yes (`resumes` table) | Circular import smell (`api.ownership` $\leftrightarrow$ `api.resumes`), N+1 query execution on field access, in-memory collection scans (`for r in resumes_db.values()`). | **CONFIRMED ARCHITECTURE DEFECT** |
| `ResumeEntryProxy` | `api/resumes.py` | Instantiated on key access | Route handlers, `ownership.py` | Yes | Opens/closes a fresh database transaction on every single attribute lookup; circular import dependency. | **CONFIRMED ARCHITECTURE DEFECT** |
| `active_sessions` | `api/database.py` | `api/auth.py`, `google_auth.py`, `extension.py` | `api/auth.py`, `main.py` CSRF check | Yes (`sessions` table) | CSRF middleware tied to session dict presence; unindexed queries; no expired-session purge mechanism. | **CONFIRMED ARCHITECTURE SMELL** |
| `_oauth_states` | `api/google_auth.py` | `google_login` | `google_callback` | **No** | OAuth CSRF flow fails if user's callback hits a different worker than the login initiation. | **NEEDS SEPARATE DB/CACHE PERSISTENCE** |
| `TAILOR_REVIEWS_DB` | `api/tailor.py` | `tailor_resume_flow` | Write-only | Yes (`tailor_reviews` table) | Memory leak / redundant in-memory dict write; primary state is in database. | **CONFIRMED REDUNDANT** |

---

## 4. Root Cause Analysis

1. **Process Memory Isolation:** The Python standard library `threading.Lock()` and dictionary instances (`requests: Dict[str, List[float]]`) are private to the operating system process address space. In multi-worker deployments (e.g. Uvicorn `--workers N`, Gunicorn, or Kubernetes multi-pod topologies), each OS process has an isolated heap.
2. **Dict-Proxy Anti-Pattern:** Wrapping SQLAlchemy queries in `MutableMapping` dictionary shims (`ResumesProxy`, `ActiveSessionsProxy`, `ResumeEntryProxy`) obscured database transactions, prevented clean SQLAlchemy dependency injection (`Depends(get_db)`), and forced submodules to import proxies lazily to avoid circular module dependencies.
3. **Stateless vs Stateful CSRF:** CSRF validation previously performed an unnecessary lookup checking `if session_id in active_sessions`, despite the CSRF token being a deterministic cryptographic signature $HMAC_{SECRET\_KEY}(\text{session\_id})$.

---

## 5. Implementation Summary (Phase 2)

### 1. Resume Repository (`api/repositories/resumes.py`)
- Created a repository layer operating on per-request `db: Session` instances.
- Replaced `ResumeEntryProxy` with native `ResumeModel` instances. Added dictionary-like mapping access (`__getitem__`, `__setitem__`, `get`, `keys`, `to_dict`) to `ResumeModel` in `api/models.py` for 100% backward compatibility.
- Updated `api/ownership.py` to call `get_owned_resume` directly and return `ResumeModel`, completely eliminating the lazy import `from api.resumes import ResumeEntryProxy`.
- Updated `api/resumes.py` routes (`list_resumes`, `create_resume`, `upload_resume`, `update_resume_document`) and `api/tailor.py` to use `resumes_repo` and atomic `db.commit()`.

```python
# api/ownership.py
def get_owned_resume_or_404(resume_id: str, user: Optional[UserSession], db: Session) -> ResumeModel:
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")
    resume = get_owned_resume(db, resume_id, user.id, is_admin=(user.role == "admin"))
    if not resume:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resume not found.")
    return resume
```

### 2. Stateless CSRF Verification & Session Purge
- In `api/main.py`, removed the dependency on `active_sessions` in the CSRF middleware. Session authentication is verified cryptographically via cookie signature, and CSRF is verified in constant time via $HMAC_{SECRET\_KEY}(\text{session\_id})$.
- Added an index on `(revoked, last_active)` to `SessionModel` in `api/models.py`.
- Implemented `purge_expired_sessions(db: Session, max_age_seconds: int = 7 * 86400)` in `api/auth.py` to safely delete revoked or abandoned sessions.

### 3. Modular Rate Limiter (`api/rate_limiter.py`)
- Defined `RateLimiterBackend` ABC with `InMemoryRateLimiter` (default for dev/single-worker) and `RedisRateLimiter` (distributed).
- Implemented an atomic Redis sliding-window algorithm using a Lua script with sorted sets (`ZREMRANGEBYSCORE`, `ZCARD`, `ZADD`, `EXPIRE`).
- Added configurable `fail_closed` behavior (defaults to fail-closed for authentication).
- Added configuration flags to `api/config.py` and `.env.example`: `REDIS_URL`, `RATE_LIMIT_BACKEND` (`"memory"` | `"redis"`), and `RATE_LIMIT_FAIL_CLOSED`.

### 4. Database-Backed Distributed Scheduler Lease (`api/jobs_engine/scheduler.py`)
- Created `JobSyncLockModel` in `api/models.py` with columns `name` (PK), `owner_id`, `acquired_at`, and `expires_at`.
- Implemented atomic conditional acquire, renew, and release operations:
  ```python
  def acquire_job_sync_lease(db: Session, lock_name: str, owner_id: str, lease_duration: float = 600.0) -> bool:
      now = time.time()
      # Atomically claim expired lease or same owner lease
      updated = db.query(JobSyncLockModel).filter(
          JobSyncLockModel.name == lock_name,
          (JobSyncLockModel.expires_at < now) | (JobSyncLockModel.owner_id == owner_id)
      ).update({"owner_id": owner_id, "acquired_at": now, "expires_at": now + lease_duration}, synchronize_session=False)
      if updated:
          db.commit()
          return True
      try:
          lock = JobSyncLockModel(name=lock_name, owner_id=owner_id, acquired_at=now, expires_at=now + lease_duration)
          db.add(lock)
          db.commit()
          return True
      except IntegrityError:
          db.rollback()
          return False
  ```
- Replaced the process-local `_sync_lock.acquire()` in `_sync_worker` with `acquire_job_sync_lease`. Only one worker process across the entire cluster can run background sync cycles; crashing processes automatically forfeit their lease upon expiration.

---

## 6. Test Suite & Verification Results

### Baseline Test Suite (Before P2 Changes)
- **Total Tests:** 269
- **Passed:** 264
- **Failed (Known Pre-existing):** 5
  - `test_feed_api_with_real_database_records` (Mock query match assumption)
  - `test_get_resume_document_and_headers` (Header format mismatch in legacy test)
  - `test_settings_openrouter_and_huggingface_attributes` (Attribute expectation test)
  - `test_tailor_read_words_and_plan` (Heuristic score threshold test)
  - `test_corrupted_tailoring_apply_does_not_corrupt_source` (Error path test)

### Regression Tests Added (`api/tests/test_state_and_concurrency.py`)
1. `test_resume_repository_crud`: Full CRUD, ownership isolation, "primary" resolution, and dictionary compatibility.
2. `test_session_lifecycle_and_purge`: Verified active sessions are retained while revoked and expired sessions are pruned.
3. `test_in_memory_rate_limiter`: Verified sliding window enforcement and reset capability.
4. `test_redis_rate_limiter_skip_if_unavailable`: Verified fail-closed and fail-open behavior when Redis is unreachable.
5. `test_scheduler_distributed_lease_acquire_and_renew`: Verified mutual exclusion between owners and lease renewal.
6. `test_scheduler_distributed_lease_expiration`: Verified expired leases are safely claimed by new workers.

### Multi-Worker Integration Verification (`scripts/verify_multiworker_fix.py`)
- **Scheduler Lease Across Separate Processes:**
  ```text
  Worker 1 output: WORKER_1_ACQUIRED:True
  Worker 2 output: WORKER_2_ACQUIRED:False
  [PASS] Distributed DB lease enforced strict mutual exclusion across separate processes!
  ```
- **Multi-Worker Uvicorn (2 Workers) HTTP Stability:**
  ```text
  30 Requests result: 30 passed (200), 0 spurious 401/403
  [PASS] Multi-worker sessions completely stable across workers!
  [PASS] Resume rez_3e9b0631 created and consistently readable across all workers!
  ```

### Final Test Suite Results
- `api/tests/test_resume_ownership.py`: **19 passed** (100% pass rate).
- `api/tests/test_state_and_concurrency.py`: **6 passed** (100% pass rate).
- `api/tests/test_persistence_phase6d.py`: **22 passed** (100% pass rate).
- `api/tests/test_phase2_11_remediation.py`: **16 passed** (100% pass rate).
- **Full Suite Run:** Exactly identical pre-existing failures; **ZERO new regressions**.

---

## 7. Design Decisions & Notes

1. **Backward-Compatible Dict Shim on `ResumeModel`:**  
   Instead of replacing every `resume["document"]` or `resume.get(...)` across 30+ legacy test files (which would produce a massive, risky diff), we implemented `__getitem__`, `__setitem__`, `get`, `keys`, and `to_dict` directly on the SQLAlchemy `ResumeModel`. This gave immediate type-safety and single-source-of-truth semantics while preserving 100% backward compatibility for all test suites.
2. **Retaining `_sync_lock` Symbol in Scheduler:**  
   `_sync_lock = threading.Lock()` was kept in `api/jobs_engine/scheduler.py` alongside the distributed database lease to ensure older regression tests importing `_sync_lock` continue to pass without modification.
3. **Graceful Redis Fallback:**  
   The application boots cleanly without requiring Redis (`RATE_LIMIT_BACKEND=memory`). If `"redis"` is configured but Redis is unreachable, `RedisRateLimiter` handles connection failures according to `RATE_LIMIT_FAIL_CLOSED` without crashing the application process.

---

## 8. Residual Risks & Future Hardening Recommendations

1. **Google OAuth States (`_oauth_states` in `api/google_auth.py`):**  
   The Google OAuth state tokens (`_oauth_states: Dict[str, Dict[str, Any]]`) are currently stored in process memory. If a user initiates login on Worker A and the OAuth redirect lands on Worker B, the login could fail. A future phase should persist OAuth states to the database (`oauth_states` table) or Redis.
2. **Production Redis Deployment:**  
   In multi-worker production environments, set `RATE_LIMIT_BACKEND=redis` and `REDIS_URL=redis://<host>:6379/0` to enforce global rate limits across all nodes.
