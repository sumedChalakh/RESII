# RESII (Rezifi) Product Progress Report

**Generated:** 2026-12-09  
**Repository:** `E:\SUMED_DATA\Rezifi` (`main` branch)

---

## 1. Architecture & Module Inventory

- **Backend (`/api`):** FastAPI + SQLAlchemy + Alembic migrations (unified port `8100`), with **38** test modules under `api/tests/`.
- **Web App (`/web`):** React + Vite SPA with **18 pages** under `web/src/pages/`:
  - `AccountPage.tsx`, `AutoApplyPage.tsx`, `BillingPage.tsx`, `DashboardPage.tsx`, `EditTreePage.tsx`, `ForgotPasswordPage.tsx`, `GoogleDocsPage.tsx`, `JobsFeedPage.tsx`, `JobTrackerPage.tsx`, `KeepCheckPage.tsx`, `LoginPage.tsx`, `NotFoundPage.tsx`, `PublicCheckPage.tsx`, `ResetPasswordPage.tsx`, `SeasonPage.tsx`, `TailorPage.tsx`, `TemplateGalleryPage.tsx`, `VerifyEmailPage.tsx`.
- **Browser Extension (`/extension`):** Manifest V3 extension (`esbuild` bundle output in `extension/dist/`) with **12 form adapters** (`greenhouse`, `lever`, `workday`, `smartrecruiters`, `linkedin`, `cornerstone`, `google`, `microsoft`, `google-forms`, `microsoft-forms`, `generic`) and **35/35** passing unit tests in `extension/tests/test-runner.mjs`.

---

## 2. Completed & Committed Milestones

### Configuration, Policy & Zero-Hardcoded-Values Enforcement
- **Commits:** `758392e`, `146add2`, `5a16620`
- **Implemented:**
  - Typed Pydantic configuration in `api/config.py` and technical invariants in `api/constants.py`.
  - Policy modules under `api/policy/` and DB-backed business data/seeding under `api/seed/` & `api/repositories/`.
  - Enforced single API port (`8100`/`PORT`) and parameterized web/marketing ports.
  - AST/inventory hardcoded-value auditing via `scripts/scan_hardcoded.py --strict` and `docs/hardcoded_allowlist.json`.

### Security, Authentication & Account Privacy Lifecycle (P1–P4)
- **Commits:** `e04855d`, `938ac2d`, `f62b63d`, `4bf5b9c`
- **Implemented (`docs/AUDIT_P4_ACCOUNT_PRIVACY_REPORT.md`):**
  - **Ownership & Isolation (P1–P3):** IDOR ownership checks (`api/ownership.py`), DB-backed rate limiting & distributed sync leases, and scheduled maintenance purge.
  - **Password Reset & Email Verification:** `auth_tokens` table (SHA-256 `token_hash`), rate-limited and enumeration-safe `POST /api/auth/password-reset/{request,confirm}`, `users.email_verified_at`, `POST /api/auth/email-verification/{request,confirm}`, and configurable `REQUIRE_EMAIL_VERIFICATION` gate (`require_verified_email`).
  - **Session & Token Revocation:** `sessions.{revoked_at, user_agent, ip_address}`, `extension_tokens.revoked_at`, `GET /api/auth/sessions`, `DELETE /api/auth/sessions/{id}`, `POST /api/auth/sessions/revoke-others`, and `POST /api/auth/change-password` revoking other sessions & extension tokens.
  - **GDPR / India DPDP Export & Account Deletion:** Rate-limited, bounded streaming ZIP export (`GET /api/account/export`) omitting secrets, and atomic reverse-FK account deletion (`POST /api/account/delete`) with post-commit disk cleanup and backup scrubbing.
  - **AI Consent & PII Minimization:** `users.{ai_consent_at, ai_consent_version}`, `ai_usage_logs`, `GET`/`PUT /api/account/ai-consent`, `require_ai_consent`, `minimize_ledger_for_llm`, and `strip_pii_from_text`.
  - **OAuth & Constant-Time Secrets:** DB-backed `oauth_states` table replacing process-local state, and `hmac.compare_digest` on UTF-8 bytes across tokens and state comparisons.

### Extension Security & Store Readiness (P5)
- **Commit:** `69ff69c`
- **Implemented (`docs/AUDIT_P5_EXTENSION_REPORT.md`):**
  - Pairing brute-force lockout/backoff (`RATE_LIMIT_EXT_PAIR_IP`, `EXTENSION_PAIRING_LOCKOUT_THRESHOLD`, `EXTENSION_PAIRING_MAX_ATTEMPTS_PER_CODE`) and `X-Forwarded-For` proxy validation (`TRUSTED_PROXIES`).
  - Extension token expiry, `device_label`, throttled `last_used_at`, `/token/refresh` rotation, and web-side `/devices` revoke controls.
  - `chrome.storage.local` minimization with TTL expiry (`buildMinimalStorageCache`) and full clearing on disconnect.
  - Strict cookie-vs-Bearer auth separation and explicit `EXTENSION_CSRF_EXEMPT_PATHS`.
  - Strict fill-only invariant enforced via `extension/src/content/submit-guard.ts` (`safeHighlightSubmitTarget`, zero auto-submit).

### Billing, Infrastructure & Code Hygiene
- **Commits:** `288f8ba`, `a226f7f`, `5eef78f`, `b119055`, `d7837c0`, `31da97d`
- **Implemented:**
  - Stripe webhook DB idempotency, timestamp tolerance check, and event handling.
  - Job source display names and clickable attribution back-links (`SOURCE_DISPLAY_NAMES`, `ROOT_LINK_SOURCE_SLUGS`).
  - Non-root Dockerfiles with healthchecks and unified Compose stacks.
  - FastAPI `lifespan` migration (replacing deprecated `on_event` hooks) and unified `api/timeutil.py` UTC helper.

---

## 3. Latest Uncommitted Changes (In Working Tree)

*(23 modified files + 1 new file: `api/jobs_engine/connectors/linkedin.py`)*

1. **Extension Form Detection, Field Classification & Pairing Sync:**
   - **Field Rules & Labels (`extension/src/shared/constants.ts`, `extension/src/content/field-classifier.ts`):** Added `sirname`/`second_name`, `forename`, `legal_name`/`preferred_name`/`display_name`, `educational_institution`, `qualification`/`course`/`major`/`branch`/`specialization`/`stream`, standalone `"Name"` fallback, `aria-labelledby`/`data-label`/`title`/`<tr>` label extraction, and rule priority before adapter fallback selectors.
   - **Shadow DOM & Modals (`field-classifier.ts`, `form-filler.ts`, `generic-adapter.ts`):** Added recursive Open Shadow DOM (`shadowRoot`) traversal and replaced `offsetParent === null` filtering with `aria-hidden` and `getComputedStyle` checks so `position: fixed` modals/drawers are not dropped.
   - **ATS Coverage (`extension/ats_hosts.json`, `extension/manifest.json`):** Added 16 enterprise ATS host patterns (`oraclecloud.com`, `successfactors.com/.eu`, `rippling.com`, `pinpointhq.com`, `recruitee.com`, `breezy.hr`, `applytojob.com`, `zohorecruit.com`, `darwinbox.in/.com`, `keka.com`, `fountain.com`, `jobs.jobvite.com`, `ultipro.com`, `paylocity.com`).
   - **SmartRecruiters & SPA Re-Scanning (`smartrecruiters-adapter.ts`, `index.ts`):** Selected the `<form>` with the most inputs (instead of the first dropzone/avatar `<form>`), fell back to `document.body` when 0 fields are found, and updated `MutationObserver` + `STATE_UPDATED` to re-scan/re-map dynamically rendered SPA fields.
   - **No Fabricated Candidate Fallbacks (`evidence-mapper.ts`):** Removed hardcoded fallback strings (`'JD College of Engineering, Nagpur'`, `'2026'`, `'26016042'`, `'Premium Membership Group'`, `"Bachelor's Degree"`), mapping only real `profile`/`facts` values and flagging missing fields with `requiresUserInput = true`.
   - **Auto-Pairing & MV3 Wake-Up Fix (`api-client.ts`, `service-worker.ts`, `index.ts`, `review-overlay.ts`):** Updated `quickPair()` to `GET` with `credentials: 'include'`, added `ensureInitialized()` promise in `service-worker.ts` so `GET_STATE` awaits storage/sync, cleared `401`/`403` stale tokens, fixed `cachedState.isConnected` check, added a **"Connect"** banner when unpaired, and rebuilt `extension/dist/` targeting `http://127.0.0.1:8100`.
   - **Verification:** `npm --prefix extension test` (**35 passed, 0 failed**).

2. **LinkedIn Public Job Connector:**
   - **Files:** `api/jobs_engine/connectors/linkedin.py` (new), `api/config.py`, `.env.example`, `api/constants.py`, `api/jobs_engine/service.py`, `api/jobs_engine/scheduler.py`, `api/jobs.py`, `api/tests/test_jobs_real.py`.
   - **Implemented:** `LinkedInConnector(BaseJobConnector)` fetching public job cards via `LINKEDIN_JOBS_BASE_URL`, normalizing into `JobListingModel`, scheduled in `_run_sync_cycle()`, and triggerable via `POST /api/jobs/sync` (`{"source": "linkedin"}`).
   - **Verification:** `pytest api/tests/test_jobs_real.py -v` (**11 passed, 0 failed**), `python scripts/scan_hardcoded.py --strict` (**PASS**), and live fetch verified (**10** live Indian listings returned).

3. **Startup DB Schema Compatibility (`api/db.py`):**
   - Added backward-compatible startup `ALTER TABLE` checks for `sessions.revoked_at` / `extension_tokens.revoked_at` on older local SQLite databases.

---

## 4. Known Gaps, Blockers & Next Steps

1. **Commit Working Tree:** Stage and commit the 24 modified/new files after confirming the reloaded extension works on live forms.
2. **Naukri.com Job Sourcing:** Direct API probing (`https://www.naukri.com/jobapi/v3/search`) returned **HTTP 406 `{"message":"recaptcha required"}`**. Needs an authorized partner/RSS feed or `ADZUNA_APP_ID` / `ADZUNA_APP_KEY` (`ADZUNA_DEFAULT_COUNTRY=in`) for Indian job aggregator coverage.
3. **Chrome Web Store Readiness (Pre-Publish):** Replace placeholder 1x1 PNG icons in `extension/scripts/build.js` with real brand icons, review `optional_host_permissions: ["https://*/*"]`, and complete legal/ToS review for third-party ATS portals (`docs/AUDIT_P5_EXTENSION_REPORT.md`).
4. **Local Extension Build Note:** Running `api/tests/test_extension_security_p5.py` (`test_extension_dev_vs_prod_manifest_build`) overwrites `extension/dist/` with a production test build (`https://api.example.com`). Always run `npm --prefix extension run build` afterward before loading `extension/dist/` locally.
