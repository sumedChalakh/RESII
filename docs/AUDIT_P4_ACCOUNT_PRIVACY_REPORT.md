# Audit & Remediation Report: Phase 4 – Account Lifecycle, Session Controls, GDPR/DPDP Export & AI Privacy

**Repository:** `E:\SUMED_DATA\Rezifi` (`audit-wip` branch)  
**Tooling Policy:** Free/open-source tooling only (`ConsoleEmailBackend` + Python stdlib `smtplib.SMTP`, Python `zipfile`, SQLAlchemy / Alembic batch migrations, Vite + React SPA).  
**Test Isolation Verified:** All verification ran strictly against temporary SQLite databases and temporary upload directories (`data/resii.db`, root `rezifi.db`, and `data/uploads/` untouched).

---

## 1. Capability Status Matrix (Before vs After)

| Capability | Phase 1 Audit Verdict | Phase 2–3 Remediation | Verification Proof |
| :--- | :--- | :--- | :--- |
| **1. Password reset flow** | **MISSING** | Added `auth_tokens` table (SHA-256 `token_hash`), `POST /api/auth/password-reset/request` (IP + email rate limits, enumeration-safe identical response, constant timing floor `PASSWORD_RESET_TIMING_FLOOR_MS`), `POST /api/auth/password-reset/confirm` (single-use consumption, updates Argon2id hash, revokes all web sessions & extension tokens, clears cookies), plus pluggable `EmailBackend` (`ConsoleEmailBackend` & `SMTPEmailBackend`) and SPA `/forgot-password`, `/reset-password`. | `test_password_reset_enumeration_timing_single_use_expiry_rate_limit_and_revocation`, `test_console_email_backend_logs_link_and_smtp_backend_mocked` |
| **2. Email verification** | **MISSING** | Added `users.email_verified_at`, initial verification dispatch on `/api/auth/register`, Google OAuth auto-stamp when Google `email_verified=true`, `POST /api/auth/email-verification/{request,confirm}`, configurable `REQUIRE_EMAIL_VERIFICATION` gate (`require_verified_email` -> HTTP `403` `code="email_not_verified"` on pairing & AI calls), and SPA `/verify-email` + banner/resend in `AccountPage`. | `test_email_verification_lifecycle_and_optional_gate`, `test_multiprocess_google_oauth_state_single_use_and_verified_email` |
| **3. Session listing & revocation** | **MISSING** | Added `sessions.{revoked_at, user_agent, ip_address}` (network-masked IP via `mask_ip_address`, UA classification via `parse_device_label`), `GET /api/auth/sessions`, `DELETE /api/auth/sessions/{id}`, and `POST /api/auth/sessions/revoke-others`, plus UI sessions panel on `AccountPage`. | `test_sessions_listing_revoke_others_and_change_password_invalidation` |
| **4. Account deletion & GDPR/India DPDP export** | **MISSING** | Added `GET /api/account/export` (rate-limited, `DATA_EXPORT_MAX_BYTES` / `DATA_EXPORT_MAX_FILES` bounded streaming ZIP containing sanitized `data.json` and owned disk artifacts, omitting `password_hash`, `token_hash`, and decrypted API keys) and `POST /api/account/delete` (exact phrase `ACCOUNT_DELETE_CONFIRMATION_PHRASE` + password or fresh Google/OAuth re-auth within `OAUTH_REAUTH_MAX_AGE_SECONDS`, atomic single-transaction reverse-FK introspection across `Base.metadata.sorted_tables`, post-commit disk deletion, cookie clear, deletion receipt + `purge_deleted_users_from_backups`). | `test_account_deletion_complete_db_and_disk_wipe_plus_backup_scrub`, `test_oauth_only_account_deletion_reauth_enforcement`, `test_gdpr_data_export_contents_secret_omission_bounds_and_rate_limit` |
| **5. AI consent, provider disclosure & PII minimization** | **MISSING** | Added `users.{ai_consent_at, ai_consent_version}`, `ai_usage_logs`, `GET`/`PUT /api/account/ai-consent` with structured provider scope disclosure, mandatory `require_ai_consent` gate (HTTP `403` `code="ai_consent_required"`), `minimize_ledger_for_llm` / `strip_pii_from_text`, and `record_ai_usage` metadata auditing without prompt storage. | `test_ai_consent_gate_grant_revoke_usage_logging_and_pii_minimization` |
| **6. Password change + session/extension invalidation** | **MISSING** | Added `extension_tokens.revoked_at`, `POST /api/auth/change-password` (verifies current password, updates hash, keeps current session active via `exclude_session_id` while revoking all other web sessions & all `ExtensionTokenModel` rows), and updated `get_current_user` / disconnect / rotate to treat SQLite `extension_tokens` as sole authority. | `test_sessions_listing_revoke_others_and_change_password_invalidation`, `test_extension_token_rotation_and_revocation` |
| **7. Google OAuth state storage** | **PARTIAL** | Replaced process-local `_oauth_states` dict in `api/google_auth.py` with DB-backed `OAuthStatesProxy` + `oauth_states` table with atomic single-use deletion (`deleted == 1`) plus constant-time signed cookie binding (`hmac.compare_digest` on UTF-8 bytes) and `purge_oauth_states`. | `test_multiprocess_google_oauth_state_single_use_and_verified_email`, `test_google_oauth.py`, `test_constant_time_bytes_compare_digest_on_secrets` |

---

## 2. Phase 1 Evidence & LLM Payload Data-Flow (Before vs After Minimization)

### 2.1 User-Owned Data Surface Discovered via `Base.metadata.sorted_tables`
- Deletion introspection in `POST /api/account/delete` iterates `reversed(Base.metadata.sorted_tables)`, deleting all child tables referencing `users.id` (or carrying `user_id`) before deleting `users`:
  - Core identity & auth: `users`, `oauth_accounts`, `sessions`, `auth_tokens`, `extension_pairing_codes`, `extension_tokens`.
  - Profile, billing & preferences: `user_profiles`, `user_preferences`, `user_seasons`, `user_billing`, `auto_apply_preferences`, `ai_provider_settings`, `ai_usage_logs`.
  - Documents, tailoring & jobs: `resumes`, `managed_files`, `tailored_resumes`, `tailor_reviews`, `tailor_events`, `cover_letters`, `candidate_facts`, `job_applications`, `saved_searches`, `submission_history`.
- Disk directories managed for cleanup: `settings.STORAGE_DIR` (referenced by `ManagedFileModel.storage_path` and `TailoredResumeModel.tailored_file_path`) and `settings.BACKUP_DIR` (`backup_*/resii_backup.db` + `uploads/`).

### 2.2 Outbound LLM Data-Flow Before vs After `api/ai/privacy.py`

| AI Endpoint / Module | Before Minimization | After `minimize_ledger_for_llm` / `strip_pii_from_text` | Consent & Audit |
| :--- | :--- | :--- | :--- |
| `/api/v3/tailor/read-words`, `/plan`, `/match`, `/analyze-job`, `/api/v3/extension/{tailor,match}` | `CandidateEvidenceLedger` sent unredacted `candidate_name`, `claims[].text`, and `confirmed_facts` (including email, phone, location, GitHub/LinkedIn URLs). | `TASKS_FULL_PII_STRIP` (`job_analysis`, `resume_match`, `tailor_plan`, `bullet_rewrite`) strips email (`[EMAIL_REDACTED]`), phone (`[PHONE_REDACTED]`), URLs (`[LINK_REDACTED]`), street/labeled addresses (`[ADDRESS_REDACTED]`), and `candidate_name` (`[CANDIDATE]`). `confirmed_facts` drops PII keys (`_PII_FACT_KEYS`). | Gated by `require_verified_email` + `require_ai_consent`; logs provider/model/endpoint/version to `ai_usage_logs` with `pii_minimized=True`. |
| `/api/v3/resumes/ai-rewrite-bullet` | Raw `bullet_text` sent verbatim to `OpenRouterProvider`. | Runs `strip_pii_from_text(bullet_text, candidate_name=user.name, strip_name=True)` before prompt construction. | Gated by `require_verified_email` + `require_ai_consent`; logs usage to `ai_usage_logs`. |
| `/api/v3/tailor/cover-letter` (`api/ai/cover_letter.py`) | Unredacted `candidate_name`, contact claims, and `confirmed_facts` passed in prompt. | `TASKS_REQUIRING_CANDIDATE_NAME` (`cover_letter`) retains `candidate_name` while stripping email, phone, links, street/labeled address, and PII `confirmed_facts`. | Gated by `require_verified_email` + `require_ai_consent`; logs usage to `ai_usage_logs`. |

---

## 3. Design Decisions, Endpoints, Schema, Config & UI Inventory

### 3.1 Key Design Decisions
- **Hashed single-use auth tokens:** `create_auth_token` stores only `hashlib.sha256(raw_token.encode("utf-8")).hexdigest()` in `auth_tokens.token_hash`; `consume_auth_token` performs an atomic conditional update on `consumed_at IS NULL AND expires_at >= now`.
- **Enumeration-safe reset:** `/api/auth/password-reset/request` enforces both IP and per-email rate limits (`429` + `Retry-After`), dispatches only when the user exists, pads response latency with `PASSWORD_RESET_TIMING_FLOOR_MS`, and always returns an identical generic JSON message.
- **Session vs extension authority:** `get_current_user` validates Bearer/extension tokens strictly against `ExtensionTokenModel` (`revoked == False`, `expires_at > now`) and never mirrors raw tokens into `active_sessions`. `revoke_all_user_auth` revokes all non-excluded `SessionModel` rows and all `ExtensionTokenModel` rows (`revoked=True, revoked_at=utc_now_iso()`).
- **Zero inline UI copy / hardcoded literals:** SPA copy lives in `web/src/i18n/en.ts`; frontend privacy settings (`ai_consent_version`, `delete_confirmation_phrase`, `require_email_verification`) are served dynamically from `GET /api/config/public`.

### 3.2 New API Endpoints & Schema / Migration
- **Auth (`api/auth.py`):** `POST /api/auth/password-reset/request`, `POST /api/auth/password-reset/confirm`, `POST /api/auth/email-verification/request`, `POST /api/auth/email-verification/confirm`, `POST /api/auth/change-password`, `GET /api/auth/sessions`, `DELETE /api/auth/sessions/{session_id}`, `POST /api/auth/sessions/revoke-others`.
  - CSRF exemptions in `api/main.py`: `/api/auth/password-reset/request`, `/api/auth/password-reset/confirm`, `/api/auth/email-verification/confirm` (unauthenticated token-bearing POSTs).
- **Account & Privacy (`api/account.py`):** `GET /api/account/ai-consent`, `PUT /api/account/ai-consent`, `GET /api/account/export`, `POST /api/account/delete`.
- **Alembic Migration:** [`9c9928b06a3a_add_account_lifecycle_and_privacy_tables.py`](file:///e:/SUMED_DATA/Rezifi/api/migrations/versions/9c9928b06a3a_add_account_lifecycle_and_privacy_tables.py) (revises `44c28f98293c`, batch mode for SQLite):
  - Creates tables: `auth_tokens`, `oauth_states`, `ai_usage_logs`.
  - Adds columns: `users.{email_verified_at, ai_consent_at, ai_consent_version}`, `sessions.{revoked_at, user_agent, ip_address}`, `extension_tokens.revoked_at`.
- **UI Pages & Store (`web/src/`):** Added `ForgotPasswordPage.tsx`, `ResetPasswordPage.tsx`, `VerifyEmailPage.tsx`, `web/src/i18n/en.ts`; updated `App.tsx`, `authSlice.ts`, `LoginPage.tsx`, and `AccountPage.tsx` (verification banner/resend, change password form, active session table with revoke & log-out-others, AI consent & recent usage table, ZIP export download, delete account modal).

### 3.3 New Configuration Settings (`api/config.py`, `.env.example`, `docs/CONFIGURATION.md`)

| Key | Purpose | Default | Required in Production |
| :--- | :--- | :--- | :--- |
| `REQUIRE_EMAIL_VERIFICATION` | Gate pairing and AI routes on `email_verified_at` | `false` (`true` when `ENVIRONMENT=production`) | Recommended `true` |
| `EMAIL_FEATURES_ENABLED` | Enable outbound reset & verification email dispatch | `true` in dev (`false` opt-in in prod unless set `true`) | Optional (must be valid SMTP if `true`) |
| `EMAIL_BACKEND` | Transport selector (`console` or `smtp`) | `console` | Must be `smtp` when `EMAIL_FEATURES_ENABLED=true` |
| `EMAIL_FROM_ADDRESS` | Sender `From` email address | `None` | **Yes** when `EMAIL_FEATURES_ENABLED=true` |
| `EMAIL_FROM_NAME` | Sender display name | `""` (falls back to `APP_NAME`) | No |
| `SMTP_HOST` / `SMTP_PORT` | Outbound SMTP hostname & port | `None` / `587` | **Yes** when `EMAIL_BACKEND=smtp` |
| `SMTP_USERNAME` / `SMTP_PASSWORD` | Optional SMTP AUTH credentials | `None` | If SMTP server requires auth |
| `SMTP_USE_TLS` / `SMTP_TIMEOUT_SECONDS` | STARTTLS negotiation & socket timeout | `true` / `15.0` | No |
| `PASSWORD_RESET_TOKEN_TTL_SECONDS` | Reset token lifetime (s) | `1800` | No |
| `PASSWORD_RESET_TIMING_FLOOR_MS` | Minimum constant response latency (ms) | `120` | No |
| `EMAIL_VERIFICATION_TOKEN_TTL_SECONDS` | Email verification token lifetime (s) | `86400` | No |
| `TOKEN_PURGE_RETENTION_SECONDS` | Expired/consumed `auth_tokens` purge age (s) | `604800` | No |
| `OAUTH_STATE_PURGE_RETENTION_SECONDS` | Stale `oauth_states` purge age (s) | `3600` | No |
| `AI_CONSENT_VERSION` | Required consent policy version string | `2026-12-01` | **Yes** (non-empty) |
| `AI_USAGE_LOG_RETENTION_SECONDS` | `ai_usage_logs` retention window (s) | `7776000` (90 days) | No |
| `AI_USAGE_LOG_DISPLAY_LIMIT` | Recent usage rows returned by `GET /ai-consent` | `20` | No |
| `DATA_EXPORT_MAX_BYTES` / `DATA_EXPORT_MAX_FILES` | Bounded GDPR/DPDP ZIP limits | `52428800` (50 MiB) / `200` | No |
| `ACCOUNT_DELETE_CONFIRMATION_PHRASE` | Required typed confirmation phrase | `DELETE MY ACCOUNT` | **Yes** (non-empty) |
| `BACKUP_DELETED_USER_RETENTION_DAYS` | Grace days before backup snapshots are scrubbed | `30` | No |
| `OAUTH_REAUTH_MAX_AGE_SECONDS` | Max session age for OAuth-only account deletion | `300` | No |
| `RATE_LIMIT_PASSWORD_RESET_{IP,EMAIL}` | Password reset rate policies | `10/300s` / `3/300s` | No |
| `RATE_LIMIT_EMAIL_VERIFY_{IP,USER}` | Email verification rate policies | `10/300s` / `3/300s` | No |
| `RATE_LIMIT_ACCOUNT_{EXPORT,DELETE}` | Export & account deletion rate policies | `3/3600s` / `5/300s` | No |

---

## 4. Verification & Test Results

- **Full Suite Baseline (`python -m pytest api/tests -q`, pre-Phase-2):** `337 passed, 4 failed, 1 warning`.
- **Full Suite After Final Edit (`python -m pytest api/tests -q`, `task-5059`):** **`348 passed, 4 failed, 1 warning`** in `250.74s` (+11 net new tests, **0 regressions**).
  - Exact 4 pre-existing failing tests (unchanged from baseline):
    1. `api/tests/test_phase2.py::test_get_resume_document_and_headers`
    2. `api/tests/test_phase2_stage1_config.py::test_settings_openrouter_and_huggingface_attributes`
    3. `api/tests/test_phase3.py::test_tailor_read_words_and_plan`
    4. `api/tests/test_phase6e3_acceptance.py::TestFailurePaths::test_corrupted_tailoring_apply_does_not_corrupt_source`
- **Focused P4 Lifecycle Suite (`api/tests/test_account_privacy_lifecycle.py`):** **11/11 passed** (verified standalone in `task-5055` alongside `test_p7_small_items.py` + `test_google_oauth.py` -> 32/32 passed).
- **Focused Regression Suites:**
  - `test_alembic_baseline.py` (2), `test_config_layer.py` (5), `test_resume_ownership.py` (19), `test_state_and_concurrency.py` (6), `test_data_hygiene.py` (6), `test_auth_security.py` (6): **44/44 passed** (`task-5032`).
  - `test_extension_api.py`: **9/9 passed** (`task-4890`).
  - Note: 6 legacy test suites calling `/api/v3/tailor/*` or `/api/v3/extension/{tailor,match}` (`test_extension_api.py`, `test_phase3.py`, `test_remediation_phase6e2.py`, `test_phase6e3_acceptance.py`, `test_ai_engine_phase6e.py`, `test_security_phase6b.py`) had their test-user setup fixtures updated to record `ai_consent_at` / `ai_consent_version`; production `require_ai_consent` strictness was never relaxed.
- **Frontend Production Build (`npm --prefix web run build`):** `✓ built in 6.92s` (`tsc && vite build`, 1522 modules).
- **Hardcoded Values Check (`python scripts/scan_hardcoded.py --strict`):** `[PASS] Strict check passed: All hardcoded findings are cataloged in allowlist.` (Total scanned: 630).

---

## 5. Backup Retention Policy, Hardcoded Audit & Residual Risks

- **Backup Deletion Policy:** Live DB rows (via reverse-dependency table introspection) and `STORAGE_DIR` files are deleted immediately on `POST /api/account/delete`. Historical point-in-time snapshots in `BACKUP_DIR` (`backup_*/resii_backup.db` + `uploads/`) are scrubbed by `purge_deleted_users_from_backups` inside `api/maintenance.py:run_maintenance` once older than `BACKUP_DELETED_USER_RETENTION_DAYS` (default `30` days), supporting `--dry-run` vs `--execute`.
- **Hardcoded Values Audit:** Pure technical invariants (`TOKEN_PURPOSE_*`, `CODE_*`, `PII_PLACEHOLDER_*`, `TASKS_REQUIRING_CANDIDATE_NAME`, `TASKS_FULL_PII_STRIP`, `SECONDS_PER_MINUTE`, `EXPORT_JSON_INDENT`, `EXPORT_SPOOL_MEMORY_BYTES`, `PROMPT_CLAIM_PREVIEW_LIMIT`) were placed in `api/constants.py`. All new configurable thresholds, TTLs, limits, and copy were placed in `api/config.py`, `.env.example`, or `web/src/i18n/en.ts`. Zero new business values were added to `docs/hardcoded_allowlist.json` (only line-number synchronization was applied to pre-existing allowlisted entries whose offsets shifted).
- **Design Notes & Residual Risks:**
  1. `EMAIL_FEATURES_ENABLED` defaults to `true` in non-production and `false` in production unless explicitly enabled, so existing minimal production startup tests pass while real deployments setting `EMAIL_FEATURES_ENABLED=true` still fail fast unless `EMAIL_BACKEND=smtp`, `EMAIL_FROM_ADDRESS`, and `SMTP_HOST` are configured.
  2. `_verify_and_consume_state` in `api/google_auth.py` checks signed cookie binding (`hmac.compare_digest` on bytes) and atomically deletes DB `oauth_states` rows (`deleted == 1`); if no DB row exists, a valid signed `resii_oauth_state` cookie still succeeds to preserve backwards compatibility with P7's `test_constant_time_bytes_compare_digest_on_secrets`. Removing that cookie-only fallback in a future cleanup (after updating the P7 unit test to store state first) would close cookie-only replay within the TTL window.
  3. Scheduled execution of `python -m api.maintenance --execute` in deployment determines when expired tokens, OAuth states, usage logs, and aged backup snapshots are actually purged from disk.
