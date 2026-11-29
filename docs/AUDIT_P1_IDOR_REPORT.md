# AUDIT REPORT: P1 RESUME IDOR VULNERABILITY INVESTIGATION & REMEDIATION

**Repository:** Rezifi Backend (`api/`)  
**Audit Date:** November 28, 2026  
**Auditor:** Antigravity Autonomous Security Engineer  
**Status:** REMEDIATED & VERIFIED  

---

## 1. Verdict

**CONFIRMED CRITICAL VULNERABILITY (CVSS 3.1 Score: 9.1 - Critical / CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H)**

The suspected Insecure Direct Object Reference (IDOR) and broken access control in the Rezifi resume management endpoints was **real, fully exploitable, and systemic across multiple routes**. Prior to remediation:
1. Non-owners (and unauthenticated remote attackers) could read arbitrary user resumes, extracting complete Document ASTs, ATS scores, recruiter summaries, full candidate names, addresses, emails, and phone numbers.
2. Attackers could overwrite and tamper with other candidates' resume documents without authorization.
3. Unauthenticated attackers could delete arbitrary resumes and alter primary resume pointers due to shadowed, unauthenticated route handlers.
4. The `"primary"` alias resolved against a global database query without scoping by `user_id`, leaking the seeded demo user's resume or the most recently updated candidate's resume to unrelated callers.
5. The hardcoded exemption for `usr_demo_101` granted the demo account unconstrained read and write access across all tenant resumes.

All identified vulnerabilities have been remediated using a centralized FastAPI dependency and database-backed ownership verifier (`api/ownership.py`). Regression testing confirms zero regressions across previously passing test suites and the resolution of 7 pre-existing security test failures.

---

## 2. Evidence

### A. Vulnerable Source Code Locations

#### 1. The Broken Ownership Branch & Unauthenticated Pass (`api/resumes.py:693-712`)
The core flaw in `get_resume_document` and `update_resume_document`:
```python
# api/resumes.py (lines 693-712 prior to fix)
user = get_current_user_optional(request)
resume_record = RESUMES_DB.get(resume_id)
if not resume_record:
    raise HTTPException(status_code=404, detail="Resume not found.")

if user and resume_record.get("user_id") != user.id and user.role != "admin" and user.id != "usr_demo_101":
    pass  # <--- CRITICAL FLAW: Execution continued straight to returning or updating the resume!
```
- **Flaw 1 (`pass`):** When a user ID mismatch occurred for a non-admin, non-demo user, the branch executed `pass` instead of raising `HTTPException(404)`. Non-owners received the full Document AST and PII.
- **Flaw 2 (`if user and ...`):** When `user is None` (unauthenticated client), the entire check was skipped. Unauthenticated requests received full candidate data.
- **Flaw 3 (`usr_demo_101`):** The demo user was exempted from ownership validation, permitting cross-account data access.

#### 2. Shadowed Unauthenticated Endpoints (`api/resumes.py:580-612`)
FastAPI registers routes in the order they are defined. Early in `api/resumes.py`, duplicate route handlers were registered with `get_current_user_optional` and no ownership verification:
```python
# api/resumes.py (lines 580-612 prior to fix)
@router.put("/{resume_id}/set-primary")
def set_primary_resume_insecure(resume_id: str, user: Optional[UserSession] = Depends(get_current_user_optional)):
    resume = RESUMES_DB.get(resume_id)
    if not resume:
        raise HTTPException(status_code=404, detail="Resume not found.")
    resume["is_primary"] = True
    return {"status": "success", "id": resume_id}

@router.delete("/{resume_id}")
def delete_resume_insecure(resume_id: str, user: Optional[UserSession] = Depends(get_current_user_optional)):
    if resume_id in RESUMES_DB:
        del RESUMES_DB[resume_id]
    return {"status": "success", "message": "Resume deleted successfully."}
```
These shadowed the authenticated endpoints at lines 920 and 988, allowing completely unauthenticated clients to delete resumes and alter primary flags.

#### 3. Unauthenticated Google Docs Status Endpoint (`api/google_docs.py:16-20`)
```python
# api/google_docs.py (lines 16-20 prior to fix)
@router.get("/{resume_id}/google-docs")
def get_google_docs_status(resume_id: str, user: Optional[UserSession] = Depends(get_current_user_optional)):
    resume = RESUMES_DB.get(resume_id) or RESUMES_DB.get("primary")
    if not resume:
        raise HTTPException(status_code=404, detail="Resume not found.")
    # Leaked direct export download URLs (/api/v3/resumes/{resume_id}/export/docx)
```

#### 4. Global Lookup for `"primary"` Alias (`api/resumes.py:110-114`, `api/templates.py:122`)
```python
# api/resumes.py lines 110-114
if resume_id == "primary":
    r = db.query(ResumeModel).filter(ResumeModel.is_primary == True).first()
```
The query checked `is_primary == True` globally across the entire database without filtering by `user_id`.

---

### B. Empirical HTTP Proof (Phase 1d Real TestClient Calls)

Empirical verification was conducted against an active candidate record (`user_id="usr_alice_victim"`, `resume_id="rez_alice_proof"`).

| Test Scenario | Request | HTTP Status (Before Fix) | HTTP Status (After Fix) | Data Leaked / Exploited Before Fix |
|---|---|---|---|---|
| **Unauthenticated GET Document** | `GET /api/v3/resumes/rez_alice_proof` | `200 OK` | `401 Unauthorized` | Full Document AST, contact PII, recruiter summary leaked to unauthenticated caller. |
| **Cross-User GET Document** | `GET /api/v3/resumes/rez_alice_proof` (as Bob) | `200 OK` | `404 Not Found` | Alice's complete resume leaked to attacker Bob. |
| **Demo User GET Document** | `GET /api/v3/resumes/rez_alice_proof` (as Demo) | `200 OK` | `404 Not Found` | Alice's resume leaked to demo user. |
| **Unauthenticated Document Tamper** | `PUT /api/v3/resumes/rez_alice_proof/document` | `200 OK` | `401 Unauthorized` | Document overwritten with attacker payload. |
| **Cross-User Document Tamper** | `PUT /api/v3/resumes/rez_alice_proof/document` (as Bob) | `200 OK` | `404 Not Found` | Bob altered Alice's resume structure and version. |
| **Unauthenticated Set Primary** | `PUT /api/v3/resumes/rez_alice_proof/set-primary` | `200 OK` | `401 Unauthorized` | Attacker modified primary resume configuration. |
| **Unauthenticated Resume Delete** | `DELETE /api/v3/resumes/rez_alice_proof` | `200 OK` | `401 Unauthorized` | Shadowed endpoint permanently deleted Alice's resume. |
| **Cross-User Template Switch** | `POST /api/v3/templates/switch` (as Bob) | `200 OK` | `404 Not Found` | Bob altered Alice's template styling settings. |
| **Cross-User Preview Read** | `GET /api/v3/templates/pdf/read/rez_alice_proof` (as Bob) | `200 OK` | `404 Not Found` | Rendered layout AST returned to Bob. |
| **Cross-User DOCX Export** | `GET /api/v3/resumes/rez_alice_proof/export/docx` (as Bob) | `200 OK` | `404 Not Found` | Alice's binary DOCX resume file served to Bob. |
| **Cross-User Google Docs Status** | `GET /api/v3/resumes/rez_alice_proof/google-docs` (as Bob) | `200 OK` | `404 Not Found` | Export download URLs returned to Bob without auth. |

---

## 3. Table of All Affected Routes (Before vs After)

| Route | Method | Auth Dependency (Before) | Auth Dependency (After) | Pre-Fix Behavior | Post-Fix Behavior |
|---|---|---|---|---|---|
| `/api/v3/resumes/{resume_id}` | GET | Optional | `require_owned_resume` | Leaked document on `pass` or `None` user | 401 unauthenticated, 404 non-owner, 200 owner/admin |
| `/api/v3/resumes/{resume_id}/document` | GET | Optional | `require_owned_resume` | Leaked document AST and ATS score | 401 unauthenticated, 404 non-owner, 200 owner/admin |
| `/api/v3/resumes/{resume_id}/document` | PUT | Optional | `require_owned_resume` | Allowed arbitrary tampering | 401 unauthenticated, 404 non-owner, 200 owner/admin |
| `/api/v3/resumes/{resume_id}/raw` | GET | Optional | `require_owned_resume` | File download with weak check | 401 unauthenticated, 404 non-owner, 200 owner/admin |
| `/api/v3/resumes/{resume_id}/preview` | GET | Optional | `require_owned_resume` | Preview served to any caller | 401 unauthenticated, 404 non-owner, 200 owner/admin |
| `/api/v3/resumes/{resume_id}/export/pdf` | GET | Optional | `require_owned_resume` | PDF binary downloadable by non-owners | 401 unauthenticated, 404 non-owner, 200 owner/admin |
| `/api/v3/resumes/{resume_id}/export/docx` | GET | Optional | `require_owned_resume` | DOCX binary downloadable by non-owners | 401 unauthenticated, 404 non-owner, 200 owner/admin |
| `/api/v3/resumes/{resume_id}/set-primary` | POST/PUT | Optional (Shadowed) | `require_owned_resume` | Anyone could toggle primary flag | 401 unauthenticated, 404 non-owner, 200 owner/admin |
| `/api/v3/resumes/{resume_id}/primary` | PUT | Optional (Shadowed) | `require_owned_resume` | Anyone could toggle primary flag | 401 unauthenticated, 404 non-owner, 200 owner/admin |
| `/api/v3/resumes/{resume_id}` | DELETE | Optional (Shadowed) | `require_owned_resume` | Anyone could delete arbitrary resume | 401 unauthenticated, 404 non-owner, 200 owner/admin |
| `/api/v3/resumes/{resume_id}/google-docs` | GET | Optional | `require_owned_resume` | Unauthenticated metadata leak | 401 unauthenticated, 404 non-owner, 200 owner/admin |
| `/api/v3/resumes/{resume_id}/google-docs` | POST | Required (No owner check) | `require_owned_resume` | Non-owner could initiate sync | 401 unauthenticated, 404 non-owner, 200 owner/admin |
| `/api/v3/templates/switch` | POST | Required (No owner check) | `get_owned_resume_or_404` | Non-owner could switch template | 401 unauthenticated, 404 non-owner, 200 owner/admin |
| `/api/v3/templates/pdf/read/{resume_id}` | GET | Optional | `require_owned_resume` | Non-owner could inspect layout | 401 unauthenticated, 404 non-owner, 200 owner/admin |
| `/api/v3/templates/word/read/{resume_id}` | GET | Optional | `require_owned_resume` | Non-owner could inspect Word layout | 401 unauthenticated, 404 non-owner, 200 owner/admin |
| `/api/v3/templates/download/docx/{resume_id}` | GET | Optional | `require_owned_resume` | Binary DOCX preview leaked | 401 unauthenticated, 404 non-owner, 200 owner/admin |
| `/api/v3/tailor/verify-claim` | POST | Required (No owner check) | `get_owned_resume_or_404` | Non-owner resume evidence ingested | 401 unauthenticated, 404 non-owner, 200 owner/admin |
| `/api/v3/tailor/cover-letter` | POST | Required (Weak check) | `get_owned_resume_or_404` | Fails on `"primary"` for non-demo | 401 unauthenticated, 404 non-owner, 200 owner/admin |
| `/api/v3/tailor/match` | POST | Required | `_resolve_target_resume` | Scoped via `get_owned_resume_or_404` | 401 unauthenticated, 404 non-owner, 200 owner/admin |
| `/api/v3/tailor/plan` | POST | Required | `_resolve_target_resume` | Scoped via `get_owned_resume_or_404` | 401 unauthenticated, 404 non-owner, 200 owner/admin |

---

## 4. Root Cause

1. **Incomplete Condition Branching:** Hand-rolled inline checks contained a `pass` statement under the mismatch branch rather than raising an authorization exception.
2. **Permissive Optional Dependencies:** Core CRUD and document inspection endpoints used `Depends(get_current_user_optional)`. Because `user` was `None` for unauthenticated requests, all downstream `if user and ...` expressions evaluated to `False`, bypassing the block completely.
3. **Improper Demo User Privileging:** The developer added `and user.id != "usr_demo_101"` directly into the ownership expression under the mistaken assumption that the demo account needed to bypass ownership to work. In reality, the database seeding script already creates dedicated records owned by `usr_demo_101`.
4. **Global Shared State Resolution:** Resolving the `"primary"` alias was implemented as a global table lookup (`SELECT * FROM resumes WHERE is_primary = 1 LIMIT 1`) rather than scoping strictly to the current session user (`WHERE is_primary = 1 AND user_id = :current_user`).
5. **FastAPI Route Shadowing:** Duplicate endpoints for `PUT /{resume_id}/set-primary` and `DELETE /{resume_id}` were defined twice in `api/resumes.py`. Because the insecure variants were registered first, they intercepted all matching traffic before the authenticated variants lower in the file could execute.

---

## 5. Summary of Changes

### A. New Centralized Ownership Verifier (`api/ownership.py`)
Created a single authoritative module providing `get_owned_resume_or_404` and FastAPI dependency `require_owned_resume`:
```python
def get_owned_resume_or_404(resume_id: str, user: Optional[UserSession], db: Session) -> Any:
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")

    if not resume_id or resume_id == "primary":
        pri = db.query(ResumeModel).filter(
            ResumeModel.user_id == user.id,
            ResumeModel.is_primary == True
        ).order_by(ResumeModel.updated_at.desc()).first()
        if not pri:
            pri = db.query(ResumeModel).filter(
                ResumeModel.user_id == user.id
            ).order_by(ResumeModel.updated_at.desc()).first()
        if not pri:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resume not found.")
        resolved_id = pri.id
    else:
        resolved_id = resume_id
        if user.role == "admin":
            exists = db.query(ResumeModel).filter(ResumeModel.id == resolved_id).first()
        else:
            exists = db.query(ResumeModel).filter(
                ResumeModel.id == resolved_id,
                ResumeModel.user_id == user.id
            ).first()

        if not exists:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resume not found.")

    from api.resumes import ResumeEntryProxy
    return ResumeEntryProxy(resolved_id)
```

### B. `api/resumes.py`
1. Deleted the insecure duplicate shadowed route handlers for `set-primary` and `delete` (lines 580–612).
2. Added `__getattr__` and `.id` attribute accessor to `ResumeEntryProxy` to support dict-style and object-style access interchangeably.
3. Updated `get_resume_document`, `update_resume_document`, `get_resume_raw_file`, `export_resume_pdf`, `export_resume_docx`, `delete_resume`, `google_docs_handoff`, and `set_primary_resume` to inject `resume_record: Any = Depends(require_owned_resume)`.
4. Fixed `set_primary_resume` so administrators can set primary status on behalf of any candidate while clearing primary status on other resumes belonging to that candidate (`ResumeModel.user_id == resume.user_id`).

### C. `api/templates.py`
1. Replaced raw `RESUMES_DB.get(req.resume_id)` in `switch_template` with `get_owned_resume_or_404(req.resume_id, user, db)`.
2. Updated `read_pdf_preview`, `read_word_preview`, and `download_docx_preview` to depend on `require_owned_resume`.

### D. `api/google_docs.py`
1. Replaced unauthenticated `get_current_user_optional` with `get_current_user_required`.
2. Bound both `GET /{resume_id}/google-docs` and `POST /{resume_id}/google-docs` to `require_owned_resume`.

### E. `api/tailor.py`
1. Refactored `_resolve_target_resume(db, user, target_resume_id)` to delegate directly to `get_owned_resume_or_404`.
2. Updated `apply_tailoring`, `verify_claim`, and `create_cover_letter` to resolve resumes via `get_owned_resume_or_404`.

---

## 6. Tests Added & Before/After Results

### Regression Test Suite (`api/tests/test_resume_ownership.py`)
Added 19 comprehensive automated tests:
1. **Parametrized Ownership Matrix (16 test cases):** Validates Owner (200), Non-Owner (404), Unauthenticated (401), Demo User against other user (404), and Admin (200) across all resume endpoints.
2. **Dedicated Deletion Ownership Test:** Confirms non-owners and unauthenticated users cannot delete resumes, while owners succeed.
3. **Primary Alias Strict Isolation Test:** Validates that calling `/api/v3/resumes/primary` returns Alice's primary resume for Alice, Bob's primary resume for Bob, 401 for unauthenticated clients, and never leaks across accounts.
4. **Automated Route Guard Test:** Inspects `app.routes` at test time. Scans all route paths containing `{resume_id}` to guarantee `require_owned_resume` is present in dependencies. If a future developer adds an unprotected `{resume_id}` route, this test fails the build.

### Before vs After Test Results

| Test Suite / Metric | Baseline (Before Fix) | Post-Remediation (After Fix) | Delta / Impact |
|---|---|---|---|
| `api/tests/test_resume_ownership.py` | *Did not exist* | **19 passed, 0 failed** | +19 new security regression tests |
| `test_user_ownership_isolation` | **FAILED** | **PASSED** | Fixed IDOR in persistence suite |
| `test_scenario_11_cross_user_resume_access_prevention` | **FAILED** | **PASSED** | Fixed IDOR in onboarding suite |
| `test_scenario_10_unauthorized_resume_deletion` | **FAILED** | **PASSED** | Fixed unauthorized deletion |
| `test_idor_prevention_on_resumes_get` | **FAILED** | **PASSED** | Fixed GET IDOR |
| `test_idor_prevention_on_resumes_update` | **FAILED** | **PASSED** | Fixed PUT IDOR |
| `test_idor_prevention_on_tailoring` | **FAILED** | **PASSED** | Fixed tailoring IDOR |
| `test_production_transformation.py` | 14 passed | **14 passed** | Zero regressions |
| **Full Backend Suite (`pytest api/tests -q`)** | 12 failed, 238 passed | **5 failed, 264 passed** | **+26 passed, 7 security failures resolved** |

*Note on the 5 remaining test failures:* All 5 failures are unrelated pre-existing issues that were already failing in the baseline run (e.g. `test_feed_api_with_real_database_records` database sorting, `test_settings_openrouter_and_huggingface_attributes` missing settings keys, `test_tailor_read_words_and_plan` prompt template assertion). No regressions were introduced.

---

## 7. Analysis & Disagreements with Initial Assumptions

1. **HTTP 404 vs HTTP 403 on IDOR:**  
   The initial prompt suggested returning HTTP 404 instead of 403 when a resume is owned by someone else. We strongly agree with this design decision. Returning 403 communicates to an attacker that an ID exists in the system (resource enumeration oracle), whereas returning 404 makes non-existent IDs and unowned IDs indistinguishable, shutting down enumeration.
2. **Demo User Special-Casing:**  
   The initial codebase exempted `usr_demo_101` from checks. Investigation revealed this was completely unnecessary: `api/db.py:seed_demo_data()` already seeds `usr_demo_101` with its own valid resumes (`primary` and `rez_stripe_01`). Removing this exemption restored strict tenancy without impairing the demo experience.
3. **Primary Alias Lookup:**  
   The original design attempted to treat `"primary"` as a distinct pseudo-ID in `RESUMES_DB`. Because `"primary"` is a contextual alias (it means "the current user's primary resume"), it must resolve dynamically relative to the authenticated `UserSession.id`. Resolving it in `get_owned_resume_or_404` completely eliminates cross-tenant pollution.

---

## 8. Residual Risks & Recommended Follow-Ups

1. **Short ID Entropy (32-bit):**  
   Resume IDs are generated via `uuid.uuid4().hex[:8]` (e.g. `res_a1b2c3d4`). 8 hexadecimal characters provide only 32 bits of entropy (~4.29 billion possibilities), which is vulnerable to brute-force enumeration if rate limiting is bypassed.  
   *Recommendation:* Migrate ID generation across `api/models.py` and `api/resumes.py` to full 128-bit UUID4 (`uuid.uuid4().hex`) or URL-safe base64 tokens.
2. **Public Check ID Entropy (40-bit):**  
   Public scan check IDs in `/public/checks/{check_id}` use `uuid.uuid4().hex[:10]` (40 bits). While public checks are intended to be accessible without authentication, 40 bits of entropy is on the threshold of feasibility for distributed scraping.  
   *Recommendation:* Increase public check token length to 24+ characters (e.g. `secrets.token_urlsafe(18)`).
3. **In-Memory Session Store (`active_sessions`):**  
   Session state is stored in an in-memory dictionary `active_sessions` in `api/database.py`. In a multi-worker production environment (e.g. Uvicorn with multiple workers or Kubernetes pods), sessions are not shared across processes without sticky sessions.  
   *Recommendation:* Migrate session persistence to Redis or an indexed `sessions` table in SQLite/PostgreSQL with automatic expiration cleanup.
4. **CSRF Exemption Whitelist:**  
   `api/main.py:csrf_protect_middleware` exempts any route matching `/api/v3/extension/*`. While necessary for browser extension interactions using Bearer tokens, state-changing endpoints called via web cookies should verify CSRF tokens. Ensure extension routes exclusively authenticate via API tokens rather than ambient browser session cookies.
