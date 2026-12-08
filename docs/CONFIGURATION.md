# Rezifi Configuration Reference

> Auto-generated from `api/config.py` by `scripts/generate_config_docs.py`. Do not edit manually.

Total configuration fields: **150**

## Group: `branding`

| Field Path | Env Variable | Type | Default | Required in Prod |
| --- | --- | --- | --- | --- |
| `branding.APP_NAME` | `APP_NAME` | `str` | `RESII API` | Yes (prod) |
| `branding.BRAND_DOMAIN` | `BRAND_DOMAIN` | `str` | `rezifi.com` | Yes (prod) |
| `branding.SUPPORT_EMAIL` | `SUPPORT_EMAIL` | `str` | `support@rezifi.com` | Yes (prod) |

## Group: `security`

| Field Path | Env Variable | Type | Default | Required in Prod |
| --- | --- | --- | --- | --- |
| `security.ENVIRONMENT` | `ENVIRONMENT` | `str` | `development` | No |
| `security.SECRET_KEY` | `SECRET_KEY` | `Optional[str]` | `(masked)` | Yes (prod) |
| `security.CREDENTIAL_ENCRYPTION_KEY` | `CREDENTIAL_ENCRYPTION_KEY` | `Optional[str]` | `(masked)` | Yes (prod) |
| `security.SESSION_COOKIE_NAME` | `SESSION_COOKIE_NAME` | `str` | `resii_session` | No |
| `security.CSRF_COOKIE_NAME` | `CSRF_COOKIE_NAME` | `str` | `resii_csrf` | No |
| `security.COOKIE_SECURE` | `COOKIE_SECURE` | `Optional[bool]` | `None` | Yes (prod) |
| `security.COOKIE_SAMESITE` | `COOKIE_SAMESITE` | `str` | `lax` | No |
| `security.DEMO_MODE_ENABLED` | `RESII_DEMO_MODE` | `bool` | `False` | No |
| `security.DEMO_USER_ID` | `DEMO_USER_ID` | `str` | `usr_demo_101` | No |
| `security.DEMO_USER_EMAIL` | `DEMO_USER_EMAIL` | `str` | `demo@resii.com` | No |
| `security.DEMO_USER_PASSWORD` | `DEMO_USER_PASSWORD` | `Optional[str]` | `(secret / unset by default)` | No |
| `security.REQUIRE_EMAIL_VERIFICATION` | `REQUIRE_EMAIL_VERIFICATION` | `bool` | `False` | No |
| `security.MIN_SECRET_LENGTH` | (internal invariant) | `int` | `(masked)` | No |

## Group: `session`

| Field Path | Env Variable | Type | Default | Required in Prod |
| --- | --- | --- | --- | --- |
| `session.SESSION_MAX_AGE_SECONDS` | `SESSION_MAX_AGE_SECONDS` | `int` | `604800` | No |
| `session.SESSION_IDLE_TIMEOUT_SECONDS` | `SESSION_IDLE_TIMEOUT_SECONDS` | `int` | `86400` | No |
| `session.SESSION_PURGE_RETENTION_SECONDS` | `SESSION_PURGE_RETENTION_SECONDS` | `int` | `604800` | No |
| `session.PAIRING_CODE_TTL_SECONDS` | `PAIRING_CODE_TTL_SECONDS` | `int` | `300` | No |
| `session.PAIRING_CODE_PURGE_RETENTION_SECONDS` | `PAIRING_CODE_PURGE_RETENTION_SECONDS` | `int` | `86400` | No |
| `session.EXTENSION_TOKEN_TTL_SECONDS` | `EXTENSION_TOKEN_TTL_SECONDS` | `int` | `(masked)` | No |
| `session.OAUTH_STATE_TTL_SECONDS` | `OAUTH_STATE_TTL_SECONDS` | `int` | `600` | No |

## Group: `rate_limits`

| Field Path | Env Variable | Type | Default | Required in Prod |
| --- | --- | --- | --- | --- |
| `rate_limits.RATE_LIMIT_LOGIN` | `RATE_LIMIT_LOGIN` | `str` | `5/60s` | No |
| `rate_limits.RATE_LIMIT_REGISTER` | `RATE_LIMIT_REGISTER` | `str` | `5/60s` | No |
| `rate_limits.RATE_LIMIT_DEMO_LOGIN` | `RATE_LIMIT_DEMO_LOGIN` | `str` | `10/60s` | No |
| `rate_limits.RATE_LIMIT_PUBLIC_CHECKS` | `RATE_LIMIT_PUBLIC_CHECKS` | `str` | `10/60s` | No |
| `rate_limits.RATE_LIMIT_EXT_PAIR_EMAIL` | `RATE_LIMIT_EXT_PAIR_EMAIL` | `str` | `5/60s` | No |
| `rate_limits.RATE_LIMIT_EXT_PAIR_IP` | `RATE_LIMIT_EXT_PAIR_IP` | `str` | `10/60s` | No |
| `rate_limits.RATE_LIMIT_BILLING_PROMO` | `RATE_LIMIT_BILLING_PROMO` | `str` | `10/60s` | No |
| `rate_limits.RATE_LIMIT_PASSWORD_RESET_IP` | `RATE_LIMIT_PASSWORD_RESET_IP` | `str` | `(masked)` | No |
| `rate_limits.RATE_LIMIT_PASSWORD_RESET_EMAIL` | `RATE_LIMIT_PASSWORD_RESET_EMAIL` | `str` | `(masked)` | No |
| `rate_limits.RATE_LIMIT_EMAIL_VERIFY_IP` | `RATE_LIMIT_EMAIL_VERIFY_IP` | `str` | `10/300s` | No |
| `rate_limits.RATE_LIMIT_EMAIL_VERIFY_USER` | `RATE_LIMIT_EMAIL_VERIFY_USER` | `str` | `3/300s` | No |
| `rate_limits.RATE_LIMIT_ACCOUNT_EXPORT` | `RATE_LIMIT_ACCOUNT_EXPORT` | `str` | `3/3600s` | No |
| `rate_limits.RATE_LIMIT_ACCOUNT_DELETE` | `RATE_LIMIT_ACCOUNT_DELETE` | `str` | `5/300s` | No |
| `rate_limits.RATE_LIMIT_EXT_TOKEN_REFRESH` | `RATE_LIMIT_EXT_TOKEN_REFRESH` | `str` | `(masked)` | No |
| `rate_limits.RATE_LIMIT_EXT_DEVICES` | `RATE_LIMIT_EXT_DEVICES` | `str` | `30/60s` | No |
| `rate_limits.RATE_LIMIT_BACKEND` | `RATE_LIMIT_BACKEND` | `str` | `memory` | No |
| `rate_limits.RATE_LIMIT_FAIL_CLOSED` | `RATE_LIMIT_FAIL_CLOSED` | `bool` | `True` | No |
| `rate_limits.RATE_LIMIT_GC_INTERVAL_SECONDS` | `RATE_LIMIT_GC_INTERVAL_SECONDS` | `int` | `300` | No |
| `rate_limits.RATE_LIMIT_GC_MAX_AGE_SECONDS` | `RATE_LIMIT_GC_MAX_AGE_SECONDS` | `float` | `600.0` | No |
| `rate_limits.REDIS_URL` | `REDIS_URL` | `Optional[str]` | `None` | No |

## Group: `billing`

| Field Path | Env Variable | Type | Default | Required in Prod |
| --- | --- | --- | --- | --- |
| `billing.STRIPE_SECRET_KEY` | `STRIPE_SECRET_KEY` | `Optional[str]` | `(secret / unset by default)` | No |
| `billing.STRIPE_WEBHOOK_SECRET` | `STRIPE_WEBHOOK_SECRET` | `Optional[str]` | `(secret / unset by default)` | No |
| `billing.STRIPE_WEBHOOK_TOLERANCE_SECONDS` | `STRIPE_WEBHOOK_TOLERANCE_SECONDS` | `int` | `300` | No |
| `billing.STRIPE_PRICE_ID_PRO` | `STRIPE_PRICE_ID_PRO` | `Optional[str]` | `None` | No |
| `billing.STRIPE_PRICE_ID_UNLIMITED` | `STRIPE_PRICE_ID_UNLIMITED` | `Optional[str]` | `None` | No |
| `billing.PLAN_CACHE_TTL_SECONDS` | `PLAN_CACHE_TTL_SECONDS` | `int` | `300` | No |

## Group: `uploads`

| Field Path | Env Variable | Type | Default | Required in Prod |
| --- | --- | --- | --- | --- |
| `uploads.MAX_UPLOAD_SIZE_BYTES` | `MAX_UPLOAD_SIZE_BYTES` | `int` | `10485760` | No |
| `uploads.DOCX_MAX_UNCOMPRESSED_SIZE_BYTES` | `DOCX_MAX_UNCOMPRESSED_SIZE_BYTES` | `int` | `52428800` | No |
| `uploads.DOCX_MAX_COMPRESSION_RATIO` | `DOCX_MAX_COMPRESSION_RATIO` | `float` | `100.0` | No |
| `uploads.DATA_DIR` | `RESII_DATA_DIR` | `str` | `./data` | No |
| `uploads.STORAGE_DIR` | `RESII_STORAGE_DIR` | `Optional[str]` | `./data/uploads` | No |
| `uploads.BACKUP_DIR` | `RESII_BACKUP_DIR` | `Optional[str]` | `./data/backups` | No |

## Group: `urls`

| Field Path | Env Variable | Type | Default | Required in Prod |
| --- | --- | --- | --- | --- |
| `urls.API_HOST` | `API_HOST` | `str` | `0.0.0.0` | No |
| `urls.PORT` | `PORT` | `int` | `8100` | No |
| `urls.API_URL` | `API_URL` | `str` | `http://localhost:8100` | No |
| `urls.FRONTEND_URL` | `FRONTEND_URL` | `str` | `http://localhost:5173` | No |
| `urls.MARKETING_URL` | `MARKETING_URL` | `str` | `http://localhost:3000` | No |
| `urls.CORS_ORIGINS` | `CORS_ORIGINS` | `list[str]` | `http://localhost:5173, http://localhost:3000, http://localhost:8100, https://app.rezifi.com, https://rezifi.com, http://127.0.0.1:5173, http://127.0.0.1:3000, http://127.0.0.1:8100` | No |
| `urls.TRUSTED_PROXIES` | `TRUSTED_PROXIES` | `list[str]` | `127.0.0.1, ::1, localhost` | No |
| `urls.LOGO_PROVIDER_URL_TEMPLATE` | `LOGO_PROVIDER_URL_TEMPLATE` | `Optional[str]` | `None` | No |
| `urls.OAUTH_HTTP_TIMEOUT_SECONDS` | `OAUTH_HTTP_TIMEOUT_SECONDS` | `float` | `15.0` | No |
| `urls.GOOGLE_ID_TOKEN_CLOCK_SKEW_SECONDS` | `GOOGLE_ID_TOKEN_CLOCK_SKEW_SECONDS` | `int` | `(masked)` | No |

## Group: `ai`

| Field Path | Env Variable | Type | Default | Required in Prod |
| --- | --- | --- | --- | --- |
| `ai.LLM_PROVIDER` | `LLM_PROVIDER` | `str` | `freeflow` | No |
| `ai.LLM_MODEL` | `LLM_MODEL` | `Optional[str]` | `` | No |
| `ai.OPENROUTER_API_KEY` | `OPENROUTER_API_KEY` | `Optional[str]` | `(masked)` | No |
| `ai.OPENROUTER_API_KEY_BACKUP` | `OPENROUTER_API_KEY_BACKUP` | `Optional[str]` | `(masked)` | No |
| `ai.OPENROUTER_MODEL` | `OPENROUTER_MODEL` | `str` | `openrouter/free` | No |
| `ai.OPENROUTER_BASE_URL` | `OPENROUTER_BASE_URL` | `str` | `https://openrouter.ai/api/v1` | No |
| `ai.HUGGINGFACE_API_KEY` | `HUGGINGFACE_API_KEY` | `Optional[str]` | `(masked)` | No |
| `ai.HUGGINGFACE_API_KEY_BACKUP` | `HUGGINGFACE_API_KEY_BACKUP` | `Optional[str]` | `(masked)` | No |
| `ai.HUGGINGFACE_MODEL` | `HUGGINGFACE_MODEL` | `str` | `meta-llama/Llama-3.2-3B-Instruct` | No |
| `ai.HUGGINGFACE_BASE_URL` | `HUGGINGFACE_BASE_URL` | `str` | `https://api-inference.huggingface.co/models` | No |
| `ai.GEMINI_API_KEY` | `GEMINI_API_KEY` | `Optional[str]` | `(secret / unset by default)` | No |
| `ai.GEMINI_MODEL` | `GEMINI_MODEL` | `str` | `gemini-2.5-flash` | No |
| `ai.OPENAI_API_KEY` | `OPENAI_API_KEY` | `Optional[str]` | `(secret / unset by default)` | No |
| `ai.OPENAI_BASE_URL` | `OPENAI_BASE_URL` | `str` | `https://api.openai.com/v1` | No |
| `ai.OPENAI_MODEL` | `OPENAI_MODEL` | `str` | `gpt-4o-mini` | No |
| `ai.ANTHROPIC_API_KEY` | `ANTHROPIC_API_KEY` | `Optional[str]` | `(secret / unset by default)` | No |
| `ai.FREEFLOW_API_URL` | `FREEFLOW_API_URL` | `str` | `http://127.0.0.1:8000/v1` | No |
| `ai.OLLAMA_API_URL` | `OLLAMA_API_URL` | `str` | `http://127.0.0.1:11434` | No |
| `ai.OLLAMA_MODEL` | `OLLAMA_MODEL` | `str` | `llama3.2` | No |
| `ai.LLM_TIMEOUT_SECONDS` | `LLM_TIMEOUT_SECONDS` | `float` | `60.0` | No |
| `ai.LLM_HEALTH_TIMEOUT_SECONDS` | `LLM_HEALTH_TIMEOUT_SECONDS` | `float` | `5.0` | No |
| `ai.LLM_LOCAL_HEALTH_TIMEOUT_SECONDS` | `LLM_LOCAL_HEALTH_TIMEOUT_SECONDS` | `float` | `3.0` | No |
| `ai.LLM_DEFAULT_MAX_TOKENS` | `LLM_DEFAULT_MAX_TOKENS` | `int` | `(masked)` | No |

## Group: `jobs`

| Field Path | Env Variable | Type | Default | Required in Prod |
| --- | --- | --- | --- | --- |
| `jobs.JOB_SYNC_INTERVAL_HOURS` | `JOB_SYNC_INTERVAL_HOURS` | `int` | `24` | No |
| `jobs.JOB_SYNC_LEASE_DURATION_SECONDS` | `JOB_SYNC_LEASE_DURATION_SECONDS` | `float` | `600.0` | No |
| `jobs.MAINTENANCE_LEASE_DURATION_SECONDS` | `MAINTENANCE_LEASE_DURATION_SECONDS` | `float` | `3600.0` | No |
| `jobs.MAINTENANCE_AUTO_DELETE_ORPHANS` | `MAINTENANCE_AUTO_DELETE_ORPHANS` | `bool` | `False` | No |
| `jobs.ADZUNA_APP_ID` | `ADZUNA_APP_ID` | `Optional[str]` | `None` | No |
| `jobs.ADZUNA_APP_KEY` | `ADZUNA_APP_KEY` | `Optional[str]` | `(secret / unset by default)` | No |
| `jobs.ADZUNA_DEFAULT_COUNTRY` | `ADZUNA_DEFAULT_COUNTRY` | `str` | `in` | No |
| `jobs.ADZUNA_DEFAULT_QUERY` | `ADZUNA_DEFAULT_QUERY` | `str` | `software engineer` | No |
| `jobs.REMOTIVE_SYNC_LIMIT` | `REMOTIVE_SYNC_LIMIT` | `int` | `100` | No |
| `jobs.ARBEITNOW_SYNC_PAGES` | `ARBEITNOW_SYNC_PAGES` | `int` | `1` | No |
| `jobs.JOBICY_SYNC_COUNT` | `JOBICY_SYNC_COUNT` | `int` | `50` | No |
| `jobs.LINKEDIN_CONNECTOR_ENABLED` | `LINKEDIN_CONNECTOR_ENABLED` | `bool` | `False` | No |
| `jobs.LINKEDIN_JOBS_BASE_URL` | `LINKEDIN_JOBS_BASE_URL` | `str` | `https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search` | No |
| `jobs.LINKEDIN_DEFAULT_QUERY` | `LINKEDIN_DEFAULT_QUERY` | `str` | `software engineer` | No |
| `jobs.LINKEDIN_DEFAULT_LOCATION` | `LINKEDIN_DEFAULT_LOCATION` | `str` | `India` | No |
| `jobs.LINKEDIN_SYNC_PAGES` | `LINKEDIN_SYNC_PAGES` | `int` | `2` | No |
| `jobs.LINKEDIN_PAGE_SIZE` | `LINKEDIN_PAGE_SIZE` | `int` | `25` | No |
| `jobs.CONNECTOR_HEAD_TIMEOUT_SECONDS` | `CONNECTOR_HEAD_TIMEOUT_SECONDS` | `float` | `8.0` | No |
| `jobs.CONNECTOR_REQUEST_TIMEOUT_SECONDS` | `CONNECTOR_REQUEST_TIMEOUT_SECONDS` | `float` | `12.0` | No |
| `jobs.CONNECTOR_MAX_RETRIES` | `CONNECTOR_MAX_RETRIES` | `int` | `2` | No |
| `jobs.JOB_FEED_UNFILTERED_POOL_LIMIT` | `JOB_FEED_UNFILTERED_POOL_LIMIT` | `int` | `200` | No |
| `jobs.JOB_FEED_FILTERED_POOL_LIMIT` | `JOB_FEED_FILTERED_POOL_LIMIT` | `int` | `100` | No |
| `jobs.TOP_MATCHES_PREVIEW_LIMIT` | `TOP_MATCHES_PREVIEW_LIMIT` | `int` | `5` | No |

## Group: `email`

| Field Path | Env Variable | Type | Default | Required in Prod |
| --- | --- | --- | --- | --- |
| `email.EMAIL_FEATURES_ENABLED` | `EMAIL_FEATURES_ENABLED` | `Optional[bool]` | `None` | No |
| `email.EMAIL_BACKEND` | `EMAIL_BACKEND` | `str` | `console` | No |
| `email.EMAIL_FROM_ADDRESS` | `EMAIL_FROM_ADDRESS` | `Optional[str]` | `None` | No |
| `email.EMAIL_FROM_NAME` | `EMAIL_FROM_NAME` | `str` | `` | No |
| `email.SMTP_HOST` | `SMTP_HOST` | `Optional[str]` | `None` | No |
| `email.SMTP_PORT` | `SMTP_PORT` | `int` | `587` | No |
| `email.SMTP_USERNAME` | `SMTP_USERNAME` | `Optional[str]` | `None` | No |
| `email.SMTP_PASSWORD` | `SMTP_PASSWORD` | `Optional[str]` | `(secret / unset by default)` | No |
| `email.SMTP_USE_TLS` | `SMTP_USE_TLS` | `bool` | `True` | No |
| `email.SMTP_TIMEOUT_SECONDS` | `SMTP_TIMEOUT_SECONDS` | `float` | `15.0` | No |

## Group: `privacy`

| Field Path | Env Variable | Type | Default | Required in Prod |
| --- | --- | --- | --- | --- |
| `privacy.PASSWORD_RESET_TOKEN_TTL_SECONDS` | `PASSWORD_RESET_TOKEN_TTL_SECONDS` | `int` | `(masked)` | No |
| `privacy.PASSWORD_RESET_TIMING_FLOOR_MS` | `PASSWORD_RESET_TIMING_FLOOR_MS` | `int` | `(masked)` | No |
| `privacy.EMAIL_VERIFICATION_TOKEN_TTL_SECONDS` | `EMAIL_VERIFICATION_TOKEN_TTL_SECONDS` | `int` | `(masked)` | No |
| `privacy.TOKEN_PURGE_RETENTION_SECONDS` | `TOKEN_PURGE_RETENTION_SECONDS` | `int` | `(masked)` | No |
| `privacy.OAUTH_STATE_PURGE_RETENTION_SECONDS` | `OAUTH_STATE_PURGE_RETENTION_SECONDS` | `int` | `3600` | No |
| `privacy.AI_CONSENT_VERSION` | `AI_CONSENT_VERSION` | `str` | `2026-12-01` | No |
| `privacy.AI_USAGE_LOG_RETENTION_SECONDS` | `AI_USAGE_LOG_RETENTION_SECONDS` | `int` | `7776000` | No |
| `privacy.AI_USAGE_LOG_DISPLAY_LIMIT` | `AI_USAGE_LOG_DISPLAY_LIMIT` | `int` | `20` | No |
| `privacy.DATA_EXPORT_MAX_BYTES` | `DATA_EXPORT_MAX_BYTES` | `int` | `52428800` | No |
| `privacy.DATA_EXPORT_MAX_FILES` | `DATA_EXPORT_MAX_FILES` | `int` | `200` | No |
| `privacy.ACCOUNT_DELETE_CONFIRMATION_PHRASE` | `ACCOUNT_DELETE_CONFIRMATION_PHRASE` | `str` | `DELETE MY ACCOUNT` | No |
| `privacy.BACKUP_DELETED_USER_RETENTION_DAYS` | `BACKUP_DELETED_USER_RETENTION_DAYS` | `int` | `30` | No |
| `privacy.OAUTH_REAUTH_MAX_AGE_SECONDS` | `OAUTH_REAUTH_MAX_AGE_SECONDS` | `int` | `300` | No |

## Group: `extension`

| Field Path | Env Variable | Type | Default | Required in Prod |
| --- | --- | --- | --- | --- |
| `extension.EXTENSION_TOKEN_REFRESH_GRACE_SECONDS` | `EXTENSION_TOKEN_REFRESH_GRACE_SECONDS` | `int` | `(masked)` | No |
| `extension.EXTENSION_LAST_USED_THROTTLE_SECONDS` | `EXTENSION_LAST_USED_THROTTLE_SECONDS` | `int` | `60` | No |
| `extension.EXTENSION_PAIRING_CODE_LENGTH` | `EXTENSION_PAIRING_CODE_LENGTH` | `int` | `16` | No |
| `extension.EXTENSION_PAIRING_CODE_ALPHABET` | `EXTENSION_PAIRING_CODE_ALPHABET` | `str` | `0123456789ABCDEFGHJKMNPQRSTVWXYZ` | No |
| `extension.EXTENSION_PAIRING_MAX_ATTEMPTS_PER_CODE` | `EXTENSION_PAIRING_MAX_ATTEMPTS_PER_CODE` | `int` | `5` | No |
| `extension.EXTENSION_PAIRING_LOCKOUT_THRESHOLD` | `EXTENSION_PAIRING_LOCKOUT_THRESHOLD` | `int` | `3` | No |
| `extension.EXTENSION_PAIRING_BACKOFF_BASE_SECONDS` | `EXTENSION_PAIRING_BACKOFF_BASE_SECONDS` | `float` | `2.0` | No |
| `extension.EXTENSION_PAIRING_BACKOFF_MAX_SECONDS` | `EXTENSION_PAIRING_BACKOFF_MAX_SECONDS` | `float` | `60.0` | No |
| `extension.EXTENSION_PAIRING_GLOBAL_LOCKOUT_MAX` | `EXTENSION_PAIRING_GLOBAL_LOCKOUT_MAX` | `int` | `20` | No |
| `extension.EXTENSION_PAIRING_GLOBAL_WINDOW_SECONDS` | `EXTENSION_PAIRING_GLOBAL_WINDOW_SECONDS` | `int` | `300` | No |
| `extension.EXTENSION_PAIRING_TIMING_FLOOR_MS` | `EXTENSION_PAIRING_TIMING_FLOOR_MS` | `int` | `40` | No |
| `extension.EXTENSION_STORAGE_CACHE_TTL_SECONDS` | `EXTENSION_STORAGE_CACHE_TTL_SECONDS` | `int` | `900` | No |

## Group: `core`

| Field Path | Env Variable | Type | Default | Required in Prod |
| --- | --- | --- | --- | --- |
| `DATABASE_URL` | `DATABASE_URL` | `Optional[str]` | `None` | No |
| `GOOGLE_CLIENT_ID` | `GOOGLE_CLIENT_ID` | `Optional[str]` | `718739415039-4tqo8n20bmeqqt8dk18ij8vbgndd53mv.apps.googleusercontent.com` | No |
| `GOOGLE_CLIENT_SECRET` | `GOOGLE_CLIENT_SECRET` | `Optional[str]` | `(masked)` | No |
| `GOOGLE_REDIRECT_URI` | `GOOGLE_REDIRECT_URI` | `str` | `http://localhost:8100/api/v3/auth/google/callback` | No |
