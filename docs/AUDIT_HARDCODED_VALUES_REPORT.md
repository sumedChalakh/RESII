# Rezifi Hardcoded Values Audit & Architecture Overhaul Report

**Date:** 2026-12-03  
**Repository:** `E:\SUMED_DATA\Rezifi` (`audit-wip` branch; unmerged)  
**Scope:** Backend (`/api`), Web SPA (`/web`), Marketing (`/marketing`), Browser Extension (`/extension`), Infrastructure (`/infra`, `docker-compose.yml`), Scripts (`/scripts`)

---

## 1. Executive Summary & Remediation Scope

This report documents both the initial six-step overhaul and the ten-point follow-up remediation pass verifying runtime migration evidence, database-backed business configuration, versioned domain policies, legacy credential compatibility, Alembic schema drift reconciliation, and strict scanner enforcement.

All verification commands ran exclusively against isolated temporary databases (`RESII_TEST_ISOLATION_BOOTSTRAPPED`) and isolated copies of `.env` and `data/resii.db`. Production data files (`data/resii.db`, root `rezifi.db`, `.env`, `data/uploads/`) were not modified.

---

## 2. Test Baseline & Multi-Process Pairing Regression Investigation

### 2.1 `test_multi_process_atomic_pairing_concurrency` Root Cause & Fix
- **Pre-Step-1 Commit (`96a512a`)**: Verified on an isolated git worktree at `96a512a` — `test_multi_process_atomic_pairing_concurrency` **PASSED** (`1 passed in 9.83s`).
- **`audit-wip` (`758392e`) Failure Root Cause**: In full-suite runs, `api/tests/test_isolation_guard.py` executed `from api.tests.conftest import ...`, causing Python to import `conftest.py` a second time under the package name `api.tests.conftest` (distinct from pytest's top-level `conftest` module). The second execution created a new `_TEST_TEMP_DIR` and overwrote `os.environ["DATABASE_URL"]` while the already-imported `api.db.engine` remained bound to the first temporary DB. Spawned worker processes read the updated `DATABASE_URL` (an empty DB) and returned `[401, 401, 401, 401]`.
- **Remediation (`api/tests/conftest.py:8-30`)**: Guarded isolation initialization with `RESII_TEST_ISOLATION_BOOTSTRAPPED` so `conftest.py` cannot overwrite `DATABASE_URL`, `RESII_DATA_DIR`, `RESII_STORAGE_DIR`, or `RESII_BACKUP_DIR` on re-import. `test_multi_process_atomic_pairing_concurrency` now passes in both standalone and full-suite runs.

### 2.2 Baseline Comparison: `test_feed_api_with_real_database_records`
- `test_feed_api_with_real_database_records` now **PASSES** (`10/10` tests in `api/tests/test_jobs_real.py`) because `api/tests/conftest.py` seeds sample active `JobListingModel` rows into the isolated test database so `/api/jobs/feed` has non-empty database records without relying on fabricated fallback lists.

---

## 3. Configuration Layer Migration Evidence & Old-to-New Mapping

Every configuration setting now lives in typed Pydantic v2 submodels inside `api/config.py` (`BrandingConfig`, `SecurityConfig`, `SessionConfig`, `RateLimitConfig`, `BillingConfig`, `UploadConfig`, `URLConfig`, `AIProviderConfig`, `JobSyncConfig`, plus core Google/DB fields), totaling **99 settings** (**98** environment-backed variables + **1** internal constant `MIN_SECRET_LENGTH`).

The full, auto-generated reference of all 99 keys lives in [`docs/CONFIGURATION.md`](file:///E:/SUMED_DATA/Rezifi/docs/CONFIGURATION.md) (`python scripts/generate_config_docs.py`), and `api/tests/test_config_layer.py::test_env_example_and_configuration_docs_cover_all_settings` introspects `Settings` dynamically to guarantee `.env.example` and `docs/CONFIGURATION.md` stay at 100% parity.

### 3.1 Call-Site Migration Evidence (Before `96a512a` / Initial Audit -> After `HEAD`)

| Config Group | Setting Key (`api/config.py`) | Before (`file:line` / Inline Pattern) | After (`file:line` -> `settings.*` Read) |
| :--- | :--- | :--- | :--- |
| **Rate Limits** | `RATE_LIMIT_REGISTER` | `api/auth.py` (`limit=5, window_seconds=60`) | `api/auth.py:190-191` (`settings.rate_limits.get_pair("RATE_LIMIT_REGISTER")`) |
| **Rate Limits** | `RATE_LIMIT_LOGIN` | `api/auth.py` (`limit=5, window_seconds=60`) | `api/auth.py:325-326` (`settings.rate_limits.get_pair("RATE_LIMIT_LOGIN")`) |
| **Rate Limits** | `RATE_LIMIT_DEMO_LOGIN` | `api/auth.py` (`limit=10, window_seconds=60`) | `api/auth.py:380-381` (`settings.rate_limits.get_pair("RATE_LIMIT_DEMO_LOGIN")`) |
| **Rate Limits** | `RATE_LIMIT_PUBLIC_CHECKS` | `api/public.py` (`limit=10, window_seconds=60`) | `api/public.py:32-33` (`settings.rate_limits.get_pair("RATE_LIMIT_PUBLIC_CHECKS")`) |
| **Rate Limits** | `RATE_LIMIT_EXT_PAIR_EMAIL` | `api/extension.py` (`limit=5, window_seconds=60`) | `api/extension.py:170-171` (`settings.rate_limits.get_pair("RATE_LIMIT_EXT_PAIR_EMAIL")`) |
| **Rate Limits** | `RATE_LIMIT_EXT_PAIR_IP` | `api/extension.py` (`limit=10, window_seconds=60`) | `api/extension.py:180-181` (`settings.rate_limits.get_pair("RATE_LIMIT_EXT_PAIR_IP")`) |
| **Rate Limits** | `RATE_LIMIT_BILLING_PROMO` | Previously unthrottled | `api/billing.py:183` (`settings.rate_limits.BILLING_PROMO_MAX` / `BILLING_PROMO_WINDOW_SECONDS`) |
| **Rate Limits (GC)** | `RATE_LIMIT_GC_INTERVAL_SECONDS`, `RATE_LIMIT_GC_MAX_AGE_SECONDS` | `api/rate_limiter.py:34, 39` (`300`, `600`) | `api/rate_limiter.py:37, 40` (`settings.rate_limits.RATE_LIMIT_GC_*`) |
| **Session & OAuth TTLs** | `SESSION_MAX_AGE_SECONDS`, `SESSION_IDLE_TIMEOUT_SECONDS`, `SESSION_PURGE_RETENTION_SECONDS` | `api/auth.py` (`7 * 86400` in `purge_expired_sessions`) | `api/auth.py:37, 48, 88, 422` (`settings.SESSION_MAX_AGE_SECONDS`, `SESSION_PURGE_RETENTION_SECONDS`) |
| **OAuth State TTL** | `OAUTH_STATE_TTL_SECONDS`, `OAUTH_HTTP_TIMEOUT_SECONDS`, `GOOGLE_ID_TOKEN_CLOCK_SKEW_SECONDS` | `api/google_auth.py:35, 218, 253` (`600`, `15.0`, `10`) | `api/google_auth.py:39, 133, 145, 218, 253` (`settings.session.OAUTH_STATE_TTL_SECONDS`, `settings.urls.*`) |
| **Pairing & Ext Token TTLs** | `PAIRING_CODE_TTL_SECONDS`, `EXTENSION_TOKEN_TTL_SECONDS` | `api/extension.py:68, 95, 112, 239, 342` (`300.0`, `30.0 * 86400.0`) | `api/extension.py:68, 113, 242, 345` (`settings.session.PAIRING_CODE_TTL_SECONDS`, `EXTENSION_TOKEN_TTL_SECONDS`) |
| **Cookies & CORS** | `SESSION_COOKIE_NAME`, `CSRF_COOKIE_NAME`, `COOKIE_SECURE`, `COOKIE_SAMESITE` | `api/auth.py:43, 158, 414` (`"resii_csrf"`, `"lax"`) | `api/auth.py:32, 43, 158, 414`, `api/main.py:63, 146-147` |
| **CORS Origins** | `CORS_ORIGINS` | `api/main.py:38-50` (`localhost:8100/5173/3000`, `resii.com`) | `api/main.py:38` (`allow_origins=settings.urls.CORS_ORIGINS`) |
| **Trusted Proxies & Hosts** | `TRUSTED_PROXIES`, `API_HOST`, `PORT`, `API_URL`, `FRONTEND_URL`, `MARKETING_URL` | `api/rate_limiter.py`, `api/main.py`, `api/billing.py`, `api/account.py` | `api/rate_limiter.py:204`, `api/main.py:148-150, 180, 193`, `api/billing.py:119, 145-146` |
| **Uploads & DOCX Defense** | `MAX_UPLOAD_SIZE_BYTES`, `DOCX_MAX_UNCOMPRESSED_SIZE_BYTES`, `DOCX_MAX_COMPRESSION_RATIO` | `api/public.py:20` (`10`), `api/security.py:15, 18` (`50MB`, `100.0`) | `api/public.py:21`, `api/security.py:163, 171` (`settings.uploads.*`) |
| **AI Models, URLs & Timeouts** | `LLM_PROVIDER`, `LLM_MODEL`, `OPENROUTER_MODEL`, `GEMINI_MODEL`, `OLLAMA_MODEL`, `OPENAI_MODEL`, `LLM_TIMEOUT_SECONDS`, `LLM_DEFAULT_MAX_TOKENS` | `api/ai/providers/factory.py` (`os.getenv`, `gemini-1.5-flash`, `gpt-4o-mini`, `timeout=30.0`), `api/ai/providers/openrouter.py` (`deepseek/deepseek-r1:free`), `api/llm_service.py` | `api/ai/providers/factory.py:18-56`, `gemini.py:27-29, 80-82`, `openrouter.py:37-41, 127, 143`, `freeflow.py:34-35, 51`, `ollama.py:32-33, 39, 93`, `huggingface.py:36-40, 68`, `base.py:73`, `llm_service.py:14-19` |
| **Job Sync & Feed Pools** | `JOB_SYNC_INTERVAL_HOURS`, `REMOTIVE_SYNC_LIMIT`, `ARBEITNOW_SYNC_PAGES`, `JOBICY_SYNC_COUNT`, `ADZUNA_*`, `CONNECTOR_*`, `JOB_FEED_*`, `TOP_MATCHES_PREVIEW_LIMIT` | `api/jobs_engine/scheduler.py:101-120` (`100`, `1`, `50`, `"in"`), `api/db.py:504` (`24`), `api/jobs_engine/registry.py:87`, `api/jobs.py:288, 290`, `api/resumes.py:491, 496` | `api/jobs_engine/scheduler.py:101-119`, `api/db.py:308`, `api/jobs_engine/registry.py:88`, `api/jobs_engine/connectors/base.py:90-91, 192`, `api/jobs.py:288, 290`, `api/resumes.py:491, 496` |
| **Google OAuth & Billing Secrets** | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_ID_*`, `PLAN_CACHE_TTL_SECONDS` | Direct `os.getenv(...)` calls in `api/account.py`, `api/google_docs.py`, `api/billing.py` | `api/account.py:217-218, 231-232`, `api/google_docs.py:25-26, 59-60`, `api/billing.py:105, 184, 222-223`, `api/repositories/business_data.py:38` |
| **Frontend / Extension Build Env** | `API_BASE_URL`, `FRONTEND_URL`, `NEXT_PUBLIC_APP_URL` | `extension/src/content/review-overlay.ts:330, 984`, `web/src/pages/AccountPage.tsx:412`, `TailorPage.tsx:59-61, 101-102, 291`, `marketing/src/app/page.tsx:6` | Build-time `--define:__RESII_API_URL__` & `__RESII_APP_URL__` in `extension/scripts/build.js`, `NEXT_PUBLIC_APP_URL` (`/` fallback), `gemini-2.5-flash` & dynamic inference state in Web UI |

---

## 4. Database-Backed Business Data

Moved business pricing, quotas, season gamification rules, badge definitions, resume templates, and demo seed fixtures out of application logic into normalized SQLite/SQLAlchemy tables seeded idempotently from versioned JSON files:

- **Schema (`api/models.py:575-670`)**: Added `plans`, `plan_quotas` (unique `(plan_id, quota_key)`), `season_rules`, `badge_definitions`, `template_catalog`, and `seed_versions`. Stripe price IDs remain env-configured via `plans.stripe_price_env_key -> settings.billing.*` (no price literals duplicated in DB rows).
- **Seed Data (`api/seed/`)**:
  - `plans.json` (Free, Pro, Unlimited + quotas), `season_rules.json`, `badges.json`, `templates.json`, `demo_account.json` (extracted Alex Rivera dev fixture out of `api/db.py`).
  - `api/seed/loader.py`: Idempotent `seed_business_data(db)` upserts tables and records versions in `seed_versions`, invoked automatically inside `api/db.py:init_db`.
- **TTL-Cached Repository (`api/repositories/business_data.py`)**: Thread-safe cache respecting `settings.PLAN_CACHE_TTL_SECONDS` (`300s` default) with `invalidate_business_cache()` (`get_plans`, `get_plan`, `get_active_season_rule`, `get_badge_definitions`, `get_template_catalog`, `get_template_spec`, `get_default_template_id`).
- **Call Sites Migrated**: `api/billing.py`, `api/season.py`, `api/google_auth.py`, `api/templates.py`, `api/main.py` (`/api/config/public`), `api/resumes.py`, `api/repositories/resumes.py`, `api/in_place_tailor.py`, `api/pdf_engine.py`, and `api/docx_engine.py`.
- **Verification**: `api/tests/test_business_data.py` (**5/5 passed** — idempotent seeding, live DB quota update after cache invalidation, DB template default switch without code edits, `/api/config/public`, and season/badge queries).

---

## 5. Versioned Domain Policy Modules

- **`api/policy/ats.py` (`POLICY_VERSION = "2026.1"`)**:
  - `ATSRubricPolicy` / `DEFAULT_ATS_POLICY`: `writing_weight=0.55`, `format_weight=0.45`, contact points (`8+8+8+6=30`), section points (`25+15+15+15=70`), layout pagination thresholds (`36`, `46`, `40` lines), fallback skills floors (`14`, `6`), and recruiter commentary tone cutoffs (`85`, `3`, `70`). Consumed by `api/layout_engine.py`.
  - `PublicChecksPolicy` / `DEFAULT_PUBLIC_CHECKS_POLICY`: `scoring_model_version="v3.8-resii-ats"`, allowed extensions, supported features, finding thresholds (`75`, `4`, `80`), and rewrite scan bounds. Consumed by `api/public.py`.
- **`api/policy/matching.py` (`POLICY_VERSION = "2026.1"`)**:
  - `CANONICAL_SKILL_MAP`, `ROLE_TAXONOMIES`, `JobMatchPolicy` (`0.30` role, `0.40` skill, `0.15` exp, `0.05` edu, `0.10` pref; aligned boost `80`, unrelated cap `35`, bounds `10..98`, match bands `80/65/50`). Consumed by `api/jobs_engine/service.py`.
  - `HeuristicAIMatchPolicy` (`0.40/0.25/0.15/0.10/0.10`, bounds `20..98`, `confidence=0.92`). Consumed by `api/ai/matcher.py`.
- **`api/policy/layout.py` (`POLICY_VERSION = "2026.1"`)**:
  - `PDFLayoutPolicy` (A4 `595.28 x 841.89` pt, margins `28.0` pt, font sizes `18.0/9.0/10.2/8.5`, spacing tokens) and `DOCXLayoutPolicy` (font sizes `20.0/11.0/9.5/11.5/10.0/9.0`, margins & spacing). Per-template colors, fonts, and margins are read dynamically from DB `template_catalog` (`api/pdf_engine.py`, `api/docx_engine.py`).
- **Verification**: `api/tests/test_matching_and_layout_policy.py` (**5/5 passed** golden fixture & custom policy tests).

---

## 6. Promo Code Audit, AI Model Deprecation Docs & Billing/Rate-Limit Proofs

### 6.1 Pre-Change Promo Code Behavior (`git show 96a512a:api/billing.py`)
Inspecting commit `96a512a` confirmed that the pre-change promo codes `RESIIFREE`, `LAUNCH50`, and `CAREER2026` returned a static informational JSON response (`{"valid": True, "discount_percentage": 50, ...}`) and did **not** mutate `UserBillingModel` rows or grant free subscriptions. All hardcoded promo strings were removed; `POST /api/billing/code` validates codes exclusively via Stripe's `PromotionCode.list` API when `STRIPE_SECRET_KEY` is configured (`503` if unconfigured, `400` if invalid).

### 6.2 AI Model Identifier Verification (Official Provider Documentation)
- **Google Gemini 1.5 Deprecation (`gemini-1.5-flash`, `gemini-1.5-pro`)**: Deprecated and retired by Google (`gemini-1.5-flash-002` / `gemini-1.5-pro-002` shut down **September 24, 2025**; requests fail with `404` / unavailable). References:
  - Google AI Gemini API Deprecations: https://ai.google.dev/gemini-api/docs/deprecations
  - Google AI Developers Forum Flash-8B EOL Notice: https://discuss.ai.google.dev/t/flash-8b-end-of-life/64779
  - Action: Removed stale `gemini-1.5-flash` defaults in `api/ai/providers/factory.py`, `api/ai/providers/gemini.py`, `.env.example`, and `web/src/pages/AccountPage.tsx` (replaced with `gemini-2.5-flash`). `validate_production_config()` emits startup deprecation warnings if `gemini-1.5-*` is configured.
- **OpenRouter Free Tier (`openrouter/free`, `:free` variants)**: Active official zero-cost router (`openrouter/free`) and community/provider `:free` endpoints (`deepseek/deepseek-r1-0528:free`), subject to **20 RPM** and **50 RPD** (< \$10 lifetime credits) or **1,000 RPD** (>= \$10 credits) with upstream capacity variability. References:
  - OpenRouter Free Models Router: https://openrouter.ai/docs/guides/routing/routers/free-router
  - OpenRouter DeepSeek R1 Free Model Page: https://openrouter.ai/deepseek/deepseek-r1-0528:free
  - OpenRouter API Rate Limits: https://openrouter.ai/docs/api_reference/limits
  - Action: Removed hardcoded `deepseek/deepseek-r1:free` fallbacks in `api/ai/providers/openrouter.py:127, 143` (now uses `settings.OPENROUTER_MODEL`) and `validate_production_config()` logs a startup warning in production if `:free` or `openrouter/free` is selected.

### 6.3 Rate-Limit & Billing Security Verification
- Verified all **7** named rate-limit policies read dynamically from `settings.rate_limits` and reject requests past threshold with HTTP `429` in `api/tests/test_rate_limits_and_billing.py` (**7/7 passed**):
  - `RATE_LIMIT_LOGIN` (`5/60s`) on `POST /api/auth/login`
  - `RATE_LIMIT_REGISTER` (`5/60s`) on `POST /api/auth/register`
  - `RATE_LIMIT_DEMO_LOGIN` (`10/60s`) on `POST /api/auth/demo-login`
  - `RATE_LIMIT_PUBLIC_CHECKS` (`10/60s`) on `POST /public/checks`
  - `RATE_LIMIT_EXT_PAIR_EMAIL` (`5/60s`) on `POST /api/v3/extension/pair`
  - `RATE_LIMIT_EXT_PAIR_IP` (`10/60s`) on `POST /api/v3/extension/pair`
  - `RATE_LIMIT_BILLING_PROMO` (`10/60s`) on `POST /api/billing/code`
- Confirmed `POST /api/billing/code` enforces `Depends(get_current_user_required)` (HTTP `401` unauthenticated) and rejects legacy fake codes.
- Confirmed `POST /api/billing/webhook` (`stripe_webhook`) had zero functional diffs during Steps 1–6 (`git diff 96a512a HEAD`), continues cryptographic `stripe.Webhook.construct_event` signature validation using `settings.STRIPE_WEBHOOK_SECRET`, and passes `test_billing_webhook_rejects_unconfigured_or_bad_signature`.

---

## 7. Production Environment Compatibility & Legacy Credential Migration

Inspected isolated **copies** of the local `.env` and `data/resii.db` (originals untouched):

### 7.1 `.env` Compatibility Audit (vs. 98 Env-Backed `Settings` Keys)
- **Present (`30`)**, **Missing (`68`)**: Missing keys fall back to typed development defaults except required secrets. Notably, the local copy of `.env` contains a known default `SECRET_KEY` (length `66` matching `KNOWN_DEFAULT_SECRETS`), so `validate_production_config()` intentionally raises `RuntimeError` at boot until replaced with a random secret (`CREDENTIAL_ENCRYPTION_KEY` is present, length `49`).
- **Missing `.env` Keys**: `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `ADZUNA_DEFAULT_COUNTRY`, `ADZUNA_DEFAULT_QUERY`, `ANTHROPIC_API_KEY`, `ARBEITNOW_SYNC_PAGES`, `BRAND_DOMAIN`, `CONNECTOR_HEAD_TIMEOUT_SECONDS`, `CONNECTOR_MAX_RETRIES`, `CONNECTOR_REQUEST_TIMEOUT_SECONDS`, `COOKIE_SAMESITE`, `CORS_ORIGINS`, `CSRF_COOKIE_NAME`, `DEMO_USER_EMAIL`, `DEMO_USER_ID`, `DEMO_USER_PASSWORD`, `DOCX_MAX_COMPRESSION_RATIO`, `DOCX_MAX_UNCOMPRESSED_SIZE_BYTES`, `EXTENSION_TOKEN_TTL_SECONDS`, `GEMINI_MODEL`, `GOOGLE_ID_TOKEN_CLOCK_SKEW_SECONDS`, `GOOGLE_REDIRECT_URI`, `HUGGINGFACE_BASE_URL`, `HUGGINGFACE_MODEL`, `JOBICY_SYNC_COUNT`, `JOB_FEED_FILTERED_POOL_LIMIT`, `JOB_FEED_UNFILTERED_POOL_LIMIT`, `JOB_SYNC_INTERVAL_HOURS`, `JOB_SYNC_LEASE_DURATION_SECONDS`, `LLM_DEFAULT_MAX_TOKENS`, `LLM_HEALTH_TIMEOUT_SECONDS`, `LLM_LOCAL_HEALTH_TIMEOUT_SECONDS`, `LLM_TIMEOUT_SECONDS`, `LOGO_PROVIDER_URL_TEMPLATE`, `MAINTENANCE_AUTO_DELETE_ORPHANS`, `MAINTENANCE_LEASE_DURATION_SECONDS`, `MAX_UPLOAD_SIZE_BYTES`, `OAUTH_HTTP_TIMEOUT_SECONDS`, `OAUTH_STATE_TTL_SECONDS`, `OLLAMA_MODEL`, `OPENAI_BASE_URL`, `OPENAI_MODEL`, `PAIRING_CODE_PURGE_RETENTION_SECONDS`, `PAIRING_CODE_TTL_SECONDS`, `PLAN_CACHE_TTL_SECONDS`, `RATE_LIMIT_BACKEND`, `RATE_LIMIT_BILLING_PROMO`, `RATE_LIMIT_DEMO_LOGIN`, `RATE_LIMIT_EXT_PAIR_EMAIL`, `RATE_LIMIT_EXT_PAIR_IP`, `RATE_LIMIT_FAIL_CLOSED`, `RATE_LIMIT_GC_INTERVAL_SECONDS`, `RATE_LIMIT_GC_MAX_AGE_SECONDS`, `RATE_LIMIT_LOGIN`, `RATE_LIMIT_PUBLIC_CHECKS`, `RATE_LIMIT_REGISTER`, `REDIS_URL`, `REMOTIVE_SYNC_LIMIT`, `SESSION_COOKIE_NAME`, `SESSION_IDLE_TIMEOUT_SECONDS`, `SESSION_MAX_AGE_SECONDS`, `SESSION_PURGE_RETENTION_SECONDS`, `STRIPE_PRICE_ID_PRO`, `STRIPE_PRICE_ID_UNLIMITED`, `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `SUPPORT_EMAIL`, `TOP_MATCHES_PREVIEW_LIMIT`.

### 7.2 `ai_provider_settings` Legacy Credential Decryption & Re-Encryption Path
- **Copy of `data/resii.db` Inspection (`93` rows)**:
  - `29` rows: empty (`api_key_encrypted` unset)
  - `29` rows: decrypt cleanly with the copied `.env`'s `CREDENTIAL_ENCRYPTION_KEY`
  - `35` rows: encrypted with the legacy `SECRET_KEY`-derived Fernet key (`SHA256("<legacy_secret>:resii_credential_aes256_enc_v1")`)
  - `0` unreadable rows
- **Tested Migration Path (`scripts/rotate_secret_key.py`)**: Added `derive_legacy_key()` and `--old-secret` flag so operators can re-encrypt those `35` legacy rows onto the active/new `CREDENTIAL_ENCRYPTION_KEY`:
  ```bash
  # Dry run first
  python scripts/rotate_secret_key.py --old-secret "<LEGACY_SECRET_KEY>" --new-key "<NEW_CREDENTIAL_ENCRYPTION_KEY>" --dry-run
  # Apply transactional re-encryption
  python scripts/rotate_secret_key.py --old-secret "<LEGACY_SECRET_KEY>" --new-key "<NEW_CREDENTIAL_ENCRYPTION_KEY>" --apply
  ```
  Verified by `api/tests/test_config_layer.py::test_rotate_legacy_secret_derived_credentials` (passed).

---

## 8. Alembic Drift Analysis & Upgrade Verification

- **Drift Found on Copy of `data/resii.db`**:
  1. `alembic_version` table existed but contained **0 rows** (`[]`).
  2. `managed_files.is_immutable` had `nullable=True` in SQLite vs `nullable=False` in SQLAlchemy model.
  3. `resumes.original_page_count` had `nullable=True` in SQLite vs `nullable=False` in SQLAlchemy model.
  4. Missing composite index `ix_sessions_revoked_last_active` on `sessions(revoked, last_active)`.
- **Migration Added (`api/migrations/versions/3808f90d8109_add_business_data_tables_and_align_.py`)**:
  - Backfills `NULL` values (`is_immutable = 0`, `original_page_count = 1`) and reconciles constraints/index via SQLite `batch_alter_table` + `create_index` when missing.
  - Creates the 6 business tables (`plans`, `plan_quotas`, `season_rules`, `badge_definitions`, `template_catalog`, `seed_versions`).
- **Verification**:
  - Fresh temp DB: `alembic upgrade head` -> `alembic check` -> **`No new upgrade operations detected.` (exit 0)**.
  - Copy of `data/resii.db`: `alembic stamp 87ebdf484586` -> `alembic upgrade head` -> `alembic check` -> **`No new upgrade operations detected.` (exit 0)**.

---

## 9. Hardcoded Values Scanner Results (Before vs. After)

- `scripts/scan_hardcoded.py` was refined to distinguish authoritative architectural layers (`CONFIG_SSOT` for `api/config.py`, `POLICY` for `api/policy/*`, `SEED_DATA` for `api/seed/*` and `api/db.py`, `ENV_TEMPLATE` for `.env.example` / `scripts/init_env.py`, `INFRA_CONFIG` for Docker/Caddy/Nginx/Vite/esbuild manifests, `MIGRATION` for Alembic revisions, and `TEST-ONLY`) from unmigrated inline literals.
- **Allowlist Size Reduction**:
  - **BEFORE:** **`641`** entries in `docs/hardcoded_allowlist.json`
  - **AFTER:** **`139`** entries in `docs/hardcoded_allowlist.json` (each with a one-line `justification`; zero business values, zero service URLs of our own, zero secrets, and zero TTLs)
- **Strict Verification (`python scripts/scan_hardcoded.py --strict`)**:
  `[PASS] Strict check passed: All hardcoded findings are cataloged in allowlist.` (Exit code `0`, `613` total scanned findings).

---

## 10. Final Automated Verification Summary (After All Final Edits)

1. **Backend Test Suite (`python -m pytest api/tests -q`)**:
   - **`327 passed, 4 failed`** (`331` total tests in `373.35s`).
   - All newly added and security/config suites pass completely: `test_pairing_hardening.py` (6/6), `test_config_layer.py` (5/5), `test_business_data.py` (5/5), `test_matching_and_layout_policy.py` (5/5), `test_rate_limits_and_billing.py` (7/7), `test_google_oauth.py` (11/11), `test_production_transformation.py` (14/14), `test_jobs_real.py` (10/10), `test_resume_ownership.py` (19/19).
   - **Exact 4 Pre-Existing Failures** (unchanged baseline issues; zero new regressions):
     - `api/tests/test_phase2.py::test_get_resume_document_and_headers`
     - `api/tests/test_phase2_stage1_config.py::test_settings_openrouter_and_huggingface_attributes`
     - `api/tests/test_phase3.py::test_tailor_read_words_and_plan`
     - `api/tests/test_phase6e3_acceptance.py::TestFailurePaths::test_corrupted_tailoring_apply_does_not_corrupt_source`
2. **Browser Extension Tests (`npm --prefix extension test`)**:
   - **`30 passed, 0 failed`**, `0 skipped` (`node tests/test-runner.mjs`).
3. **Browser Extension Build (`npm --prefix extension run build`)**:
   - Built `extension/dist/background/service-worker.js`, `extension/dist/content/index.js`, `extension/dist/popup/popup.js`, and `extension/dist/manifest.json` cleanly.
4. **Web SPA Build (`npm --prefix web run build`)**:
   - `tsc && vite build` succeeded cleanly in **`3.33s`**.

---

## 11. Operator Upgrade Runbook (Existing Deployments)

1. Back up the live database and uploads: `python scripts/verify_backup_restore.py`.
2. Re-encrypt legacy `SECRET_KEY`-derived AI credentials onto your explicit `CREDENTIAL_ENCRYPTION_KEY`:
   `python scripts/rotate_secret_key.py --old-secret "<LEGACY_SECRET_KEY>" --new-key "<CREDENTIAL_ENCRYPTION_KEY>" --dry-run` -> `--apply`.
3. Update `.env` with strong non-default `SECRET_KEY`, `CREDENTIAL_ENCRYPTION_KEY`, `BRAND_DOMAIN`, `SUPPORT_EMAIL`, `APP_NAME`, and review the missing keys listed in Section 7.1 and [`docs/CONFIGURATION.md`](file:///E:/SUMED_DATA/Rezifi/docs/CONFIGURATION.md).
4. Revoke pre-audit extension tokens & pairing codes: `python scripts/revoke_extension_tokens.py --dry-run` -> `--apply`.
5. Stamp pre-Alembic databases at baseline, apply the drift + business-data migration, and verify zero remaining drift:
   `python -m alembic stamp 87ebdf484586 && python -m alembic upgrade head && python -m alembic check`.
6. Build extension bundle for production with explicit origins:
   `NODE_ENV=production API_BASE_URL=https://api.<your-domain> FRONTEND_URL=https://app.<your-domain> npm --prefix extension run build`.
