# Rezifi Hardcoded Values Audit & Architecture Overhaul Report

**Date:** 2026-12-03  
**Repository:** `E:\SUMED_DATA\Rezifi` (`audit-wip` branch)  
**Scope:** Backend (`/api`), Web SPA (`/web`), Marketing (`/marketing`), Browser Extension (`/extension`), Infrastructure (`/infra`, `docker-compose.yml`), Scripts (`/scripts`)

---

## 1. Executive Summary

This audit identified and systematically migrated environment configuration, secrets, domain invariants, ATS scoring policies, and fabricated/mocked behaviors across the Rezifi codebase into a structured four-layer configuration architecture:

1. **Typed Environment Configuration (`api/config.py`)**: Organized into validated Pydantic v2 sub-models (`BrandingConfig`, `SecurityConfig`, `SessionConfig`, `RateLimitConfig`, `BillingConfig`, `UploadConfig`, `URLConfig`, `AIProviderConfig`, `JobSyncConfig`) with backwards-compatible root `Settings` delegation and fail-fast validation.
2. **System Invariants (`api/constants.py`)**: Immutable HTTP headers, lease lock identifiers, standard status/error messages, and the full SSRF protection blocklist (`BLOCKED_IP_NETWORKS`, `ALLOWED_PORTS`, `ALLOWED_SCHEMES`, `MAX_REDIRECTS`, `SSRF_BLOCKED_HOSTNAMES`, `SSRF_BLOCKED_HOSTNAME_SUFFIXES`).
3. **Versioned Domain Policy (`api/policy/ats.py`)**: Extracted the real `compute_ats_detailed_analysis` mathematical rubric (`POLICY_VERSION = "2026.1"`, `0.55 * writing_score + 0.45 * format_score`, `30` contact pts + `70` section pts, `ACTION_VERBS`, `WEAK_PHRASES`) from inline logic in `api/layout_engine.py`.
4. **Database & Seeder Separation**: Removed fake leaderboards, fabricated ATS score boosts, canned preview endpoints, hardcoded job feeds, and silent password/owner fallbacks.

All changes were verified on isolated temporary databases (`data/resii.db` and root `rezifi.db` remained untouched per safety policy).

---

## 2. Critical Security Fixes (Step 1)

Prior to configuration refactoring, critical authentication and ownership vulnerabilities verified during Pre-Migration Verification (Item A) were eliminated and locked down with regression tests in `api/tests/test_auth_security.py`:

| Vulnerability | Location Before | Remediation Applied |
| :--- | :--- | :--- |
| Unauthenticated 1-click extension pairing & PII leak | `api/extension.py:quick_pair_extension` | Enforced `Depends(get_current_user_required)`; deleted hardcoded personal email (`sume***@gmail.com`) and newest non-demo user fallback. Unauthenticated requests return `401`. |
| Hardcoded demo pairing codes | `api/extension.py:pair_extension` | Removed `"DEMO"` / `"RESII-DEMO-2026"` bypasses; pairing requires single-use SHA-256 hashed codes in `extension_pairing_codes`. |
| Passwordless login fallback | `api/schemas.py`, `web/src/pages/LoginPage.tsx` | Made `LoginRequest.password: str` mandatory (returns `422` if omitted) and removed `password \|\| 'demo123'` in `LoginPage.tsx`. |
| Default owner fallback (`usr_demo_101`) | `api/resumes.py`, `api/repositories/resumes.py`, `api/database.py` | Required explicit `user_id` for resume persistence and `get_current_user_required` for `/api/v3/resumes/dashboard-overview`. |
| Token revocation tooling | New CLI | Added `scripts/revoke_extension_tokens.py` (`--dry-run` default, `--apply` to revoke all tokens and mark pairing codes consumed). |
| Leftover personal PII in templates/UI | `api/pdf_engine.py`, `extension/`, `web/`, `scripts/` | Replaced personal names/filenames with neutral candidate placeholders. |

### Git History Inspection (No History Rewrite Performed)
Inspecting git history (`git log`) confirmed historical commits (`08138ac`, `38c7123`, `caa8171`, `5d942fb`, `498e047`, `e3819ef`, `67d3757`, `14869c7`) contained the redacted personal email/resume strings, and `7a76fd9` referenced test credentials in docs. Per policy, git history was **not** rewritten. Production operators should rotate affected keys and run `python scripts/revoke_extension_tokens.py --apply`.

---

## 3. Configuration Architecture, Fail-Fast Validation & Key Rotation (Step 2)

- **Zero Default Secrets Rule**: `SECRET_KEY`, `CREDENTIAL_ENCRYPTION_KEY`, and `DEMO_USER_PASSWORD` have **no fallback defaults** in code. `validate_production_config()` runs at API startup (`api/main.py`) and raises `RuntimeError` in **all** environments if `SECRET_KEY` or `CREDENTIAL_ENCRYPTION_KEY` is missing, shorter than `32` chars, or matches `KNOWN_DEFAULT_SECRETS`.
- **Production Guards**: Production mode strictly enforces `COOKIE_SECURE=True`, `RESII_DEMO_MODE=False`, non-empty `BrandingConfig` (`APP_NAME`, `BRAND_DOMAIN`, `SUPPORT_EMAIL`), non-localhost `BRAND_DOMAIN`, no `"testclient"` in `TRUSTED_PROXIES`, and logs deprecation warnings for `:free` or `gemini-1.5-*` model identifiers.
- **Stripe Configuration Authority (`api/billing.py`)**: `STRIPE_PRICE_ID_PRO` and `STRIPE_PRICE_ID_UNLIMITED` default to `None`; checkout returns `503 Service Unavailable` when Stripe keys or price IDs are unconfigured. Checkout enables `allow_promotion_codes=True` and `/api/billing/code` validates against Stripe's `PromotionCode.list` API when Stripe is configured.
- **Environment Bootstrap & Rotation Scripts**:
  - `scripts/init_env.py`: Generates `.env` with `secrets.token_urlsafe` cryptographic `SECRET_KEY`, `CREDENTIAL_ENCRYPTION_KEY`, and `DEMO_USER_PASSWORD`.
  - `scripts/rotate_secret_key.py`: Re-encrypts `AIProviderSettingModel` credentials using `--old-key` / `--new-key` with `--dry-run` and `--apply`.

---

## 4. Invariants, SSRF Protection & ATS Domain Policy (Step 3)

- **SSRF Blocklist Migration (`api/constants.py` & `api/jobs_engine/connectors/base.py`)**: Moved `ALLOWED_PORTS = {80, 443}`, `ALLOWED_SCHEMES = {"http", "https"}`, `MAX_REDIRECTS = 5`, all 16 IPv4 reserved/private CIDRs, all 11 IPv6 reserved/mapped CIDRs, and blocked hostnames/suffixes into `api/constants.py`. Added `api/tests/test_ssrf_constants.py` to fail CI if any entry is ever removed.
- **Versioned ATS Policy (`api/policy/ats.py` & `api/layout_engine.py`)**: Extracted rubric parameters under `POLICY_VERSION = "2026.1"` (`ATSRubricPolicy` dataclass) reflecting the real AST evaluation weights (`0.55` writing / `0.45` format, `30` contact pts, `70` section pts) and layout pagination rules (`36` / `46` / `40` lines). Verified with golden fixtures in `api/tests/test_ats_policy.py`.

---

## 5. Elimination of Fabricated Values & Honest Empty States (Step 4)

| Module | Previously Fabricated / Boosted Logic | Truthful Replacement & Empty State |
| :--- | :--- | :--- |
| `api/in_place_tailor.py` | `min(99, max(85, compute_ats_score(...) + 12))` | Direct `compute_ats_score(tailored_doc_tree)` without boost or floor. |
| `api/tailor.py` | `min(98, source_resume.get("ats_score", 85) + 6)` | Real `compute_ats_score(new_doc)`. |
| `api/resumes.py` | `max(70, ...)` floor clamp and `75` fallback | Raw `ats_score` or `compute_ats_score(doc)`; scores `< 70` propagate honestly. |
| `api/ai/tailor_engine.py` | `max(35, min(96, match_rate + 20))` | Exact keyword overlap ratio (`0` when 0 keywords match). |
| `api/llm_service.py` | Hardcoded base score `80` with heuristic increments | Parses input into Document AST and invokes `compute_ats_detailed_analysis`. |
| `api/public.py` | Canned score `78`, static findings `[68, 82, 94]`, hardcoded fallback on `GET` | Real AST score when text is present; `ats_score: 0`, `findings: []` on empty input; `404` on unknown ID. |
| `api/season.py` | Synthetic leaderboard milestone bots (`950 XP`, `450 XP`) and `max(1, ...)` streak | Empty list `[]` if unauthenticated; authenticated user's real rank only; streak `0` on zero activity. |
| `api/google_auth.py` | Seeded `100 XP`, `500` threshold, `50` auto-applies | Initializes at `0 XP`, `400` threshold, and free-tier quotas (`3` tailoring runs, `5` weekly auto-applies). |
| `api/jobs.py` | `JOBS_FEED_DB`, `JOB_APPLICATIONS_DB`, `SAVED_SEARCHES_DB`, `logo.clearbit.com` | Removed unused mock globals; empty DB returns `{"jobs": [], "total": 0}`; logos use `settings.urls.LOGO_PROVIDER_URL_TEMPLATE`. |
| `web/src/pages/*` | Static `"Diamond / Top tier"` card (`DashboardPage.tsx`), fallback score `78` (`PublicCheckPage.tsx`), `demo@resii.com` email (`AccountPage.tsx`) | Real dynamic ATS score bar & status labels even `< 70`, clean 404/not-found view, leaderboard empty state (`SeasonPage.tsx`). |

---

## 6. Alembic Database Migration Baseline (Step 5)

- Initialized `alembic.ini` (cleared placeholder URL; resolves dynamically via `DATABASE_URL` / `settings.DATABASE_URL`).
- Configured `api/migrations/env.py` with `target_metadata = Base.metadata` and `render_as_batch=True` when targeting SQLite.
- Generated baseline schema migration `api/migrations/versions/87ebdf484586_baseline_schema.py` covering all SQLAlchemy tables and indexes.
- Verified both `alembic upgrade head` -> `alembic check` and `Base.metadata.create_all` -> `alembic stamp head` -> `alembic check` via `api/tests/test_alembic_baseline.py`.

---

## 7. Extension, Web Config & Docker Compose Hardening (Step 6)

- **Browser Extension (`/extension`)**:
  - Added `extension/ats_hosts.json` as the single source of truth for ATS URL match patterns (`ats_matches`) and dev-only patterns (`dev_matches`).
  - Removed `"https://*/*"`, `"http://localhost/*"`, `"http://127.0.0.1/*"`, `"file:///*"` from `extension/manifest.json` static `content_scripts` and `host_permissions`; added `"optional_host_permissions": ["https://*/*"]`.
  - Updated `extension/scripts/build.js` to fail fast in `NODE_ENV=production` if `API_BASE_URL` / `API_URL` is unset or local, inject only the configured API origin into `host_permissions`, and inject `__RESII_API_URL__` via esbuild `--define`.
  - Added `registerOptionalHostContentScripts()` + `chrome.permissions.onAdded` listener in `extension/src/background/service-worker.ts` using `chrome.scripting.registerContentScripts`.
- **Public Runtime Config (`GET /api/config/public`)**: Exposed branding, environment, demo flag, session/CSRF cookie names, public URLs, and billing capability summary with zero secret exposure (`api/main.py`, `web/src/utils/csrf.ts`).
- **Container Environment Hygiene**: Replaced literal credentials (`postgres:postgres`, `minioadmin`, default `SECRET_KEY`) in `infra/docker-compose.yml`, `infra/.env.example`, and `docker-compose.yml` with explicit `${VAR:?...}` interpolation.

---

## 8. Guardrails, Scanner Results & Verification

### Hardcoded Values Scanner (`scripts/scan_hardcoded.py --strict`)
- **Total findings scanned**: `740` (`CONFIG: 633`, `CONSTANT: 36`, `DB: 63`, `DEMO/SEED: 8`).
- **Audited allowlist**: `docs/hardcoded_allowlist.json` (`641` reviewed `CONFIG` and `DEMO/SEED` entries). Zero real API keys or personal PII appear in the allowlist.
- **Strict verification**:
  `python scripts/scan_hardcoded.py --strict --output docs/hardcoded_inventory.json --allowlist docs/hardcoded_allowlist.json`
  Result: **`[PASS] Strict check passed: All hardcoded findings are cataloged in allowlist.`** (Exit code `0`).

### Automated Test & Build Results
1. **Backend Test Suite (`python -m pytest api/tests -q`)**:
   - **307 passed**, **5 pre-existing failures** (identical to pre-migration baseline; zero regressions).
   - New & security-critical suites passing: `test_isolation_guard.py`, `test_auth_security.py`, `test_config_layer.py`, `test_data_hygiene.py`, `test_ssrf_constants.py`, `test_ats_policy.py`, `test_no_fabrication.py`, `test_alembic_baseline.py`, `test_public_config_and_extension.py`, `test_resume_ownership.py`, `test_state_and_concurrency.py`, `test_security_phase6b.py`, `test_ai_engine_phase6e.py`.
   - Known pre-existing failures (unchanged): `test_multi_process_atomic_pairing_concurrency`, `test_get_resume_document_and_headers`, `test_settings_openrouter_and_huggingface_attributes`, `test_tailor_read_words_and_plan`, `TestFailurePaths::test_corrupted_tailoring_apply_does_not_corrupt_source`.
2. **Browser Extension (`npm --prefix extension run build && npm --prefix extension test`)**:
   - **30 passed / 0 failed** (`node tests/test-runner.mjs`).
3. **Web Frontend (`npm --prefix web run build`)**:
   - `tsc && vite build` succeeded cleanly with 0 TypeScript/bundle errors.

---

## 9. Commit Log & Production Deployment Runbook

### Commit Sequence (`audit-wip`)
- `67a024a` — `fix(security): resolve auth bypasses, remove demo code fallbacks, purge personal email, and add token revoker`
- `ae0b9f2` — `feat(config): implement structured settings submodels, init_env, and secret rotation`
- `8bce87d` — `feat(policy): migrate SSRF blocklist to constants and implement versioned ATS domain policy`
- `09b2a40` — `refactor(engine): eliminate fabricated ATS boosts and mock fallbacks`
- `8dac9bb` — `chore(db): configure alembic baseline with sqlite batch mode`
- `4f1ec40` — `feat(extension): tighten host permissions and expose public config endpoint`
- Step 7 commit — Final PII/config cleanup, strict scanner allowlist, and this report.

### Operator Runbook for Existing Deployments
1. Back up the live database before maintenance: `python scripts/verify_backup_restore.py`.
2. Generate strong environment keys if migrating from legacy defaults: `python scripts/init_env.py` (or set `SECRET_KEY`, `CREDENTIAL_ENCRYPTION_KEY`, `BRAND_DOMAIN`, `SUPPORT_EMAIL`, `APP_NAME` in deployment secrets).
3. If rotating `CREDENTIAL_ENCRYPTION_KEY`, re-encrypt stored provider keys first:
   `python scripts/rotate_secret_key.py --old-key <OLD> --new-key <NEW> --dry-run` then `--apply`.
4. Revoke any pre-audit extension tokens and unconsumed pairing codes:
   `python scripts/revoke_extension_tokens.py --dry-run` then `--apply`.
5. Stamp existing production schema at the Alembic baseline before future schema changes:
   `python -m alembic stamp head && python -m alembic check`.
6. Build production extension bundle with explicit API origin:
   `NODE_ENV=production API_BASE_URL=https://api.<your-domain> npm --prefix extension run build`.
