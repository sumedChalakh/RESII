# Audit Report: P7 Security, Reliability & Hygiene Items (A–I)

Branch: `audit-wip` (unmerged; isolated per-item commits from `4bf5b9c` through final docs commit).  
Test DB Isolation: Verified — all test runs executed against temporary/isolated SQLite databases (`data/resii.db`, root `rezifi.db`, `.env`, and `data/uploads/` untouched).  
Pre-Existing Baseline Failures (4 exact tests, unchanged before and after all commits):
1. `api/tests/test_phase2.py::test_get_resume_document_and_headers`
2. `api/tests/test_phase2_stage1_config.py::test_settings_openrouter_and_huggingface_attributes`
3. `api/tests/test_phase3.py::test_tailor_read_words_and_plan`
4. `api/tests/test_phase6e3_acceptance.py::TestFailurePaths::test_corrupted_tailoring_apply_does_not_corrupt_source`

---

## 1. Summary Table (Items A–I)

| Item | Verdict | Evidence Before Fix | Fix Applied (Commit) | Regression Test (`api/tests/test_p7_small_items.py`) | Status |
|---|---|---|---|---|---|
| **A. Constant-time comparison on secrets** | Confirmed | `api/google_auth.py:69` used `unsigned == state`; `api/security.py:58,76` and `api/main.py:80` passed `str` to `hmac.compare_digest` (fails on non-ASCII UTF-8 bytes). | `f62b63d`: Encoded inputs with `.encode("utf-8")` across `api/security.py`, `api/main.py`, and `api/google_auth.py:69` using `hmac.compare_digest`. | `test_constant_time_bytes_compare_digest_on_secrets` | Fixed & Verified |
| **B. Stripe webhook idempotency & hardening** | Confirmed | `api/billing.py:/webhook` had no `stripe_events` table (replays mutated `user_billing` twice), ignored `tolerance`, lacked `invoice.payment_failed` & unknown-event handling, ignored plan features/quotas on checkout, and had duplicate `@router.post("/touch")`. | `a226f7f`: Added `StripeEventModel` (`stripe_events`) + Alembic migration `44c28f98293c`, `STRIPE_WEBHOOK_TOLERANCE_SECONDS` config, atomic single-transaction dedup (`IntegrityError` -> HTTP 200 `duplicate`), plan hydration from DB `plans`, `invoice.payment_failed` -> `past_due`, HTTP 200 `ignored` for unhandled events, and removed duplicate `/touch`. | `test_stripe_webhook_idempotency_raw_body_and_events` + `api/tests/test_alembic_baseline.py` | Fixed & Verified |
| **C. Job source attribution & terms** | Confirmed | `api/jobs.py:_format_job_model` omitted `source_display_name` / `source_attribution_url`; `web/src/pages/JobsFeedPage.tsx:932,1253` rendered plain text `Source: ...` without clickable back-links; no attribution matrix existed. | `288f8ba`: Added `SOURCE_DISPLAY_NAMES` & `ROOT_LINK_SOURCE_SLUGS` invariants in `api/constants.py`, `_build_source_attribution` in `api/jobs.py`, clickable attribution links in `web/src/pages/JobsFeedPage.tsx` cards and modal, and `docs/SOURCES_ATTRIBUTION.md`. | `test_job_source_attribution_fields_and_url_safety` | Fixed & Verified |
| **D. Dockerfiles & Compose hardening** | Confirmed | Root `docker-compose.yml` omitted `marketing`/`caddy`, ran `web` via `npm install && npm run preview` as root, hardcoded `8100:8100`/`5173:5173`; `api/Dockerfile` ran as `root` with no `HEALTHCHECK` and copied `./api` to `/app` instead of `/app/api`; `infra/docker-compose.yml` omitted healthchecks, `env_file`, `resii_data`, and hardcoded `resii.local` URLs. | `d7837c0`: Added non-root `USER` + `HEALTHCHECK` to `api/Dockerfile`, `web/Dockerfile`, `marketing/Dockerfile`; fixed `/app/api` copy path; unified `docker-compose.yml` & `infra/docker-compose.yml` with `caddy`/`api`/`web`/`marketing`, `env_file`, `service_healthy` dependencies, `resii_data`, and parameterized ports. | `test_dockerfiles_and_compose_hardening` + `docker compose config --quiet` (both files exit 0) | Fixed & Verified |
| **E. Deprecated FastAPI `@app.on_event`** | Confirmed | `api/main.py:123-134` used `@app.on_event("startup"/"shutdown")`, raising `DeprecationWarning` under `-W error::DeprecationWarning`. | `b119055`: Replaced with `@asynccontextmanager async def lifespan(_app: FastAPI)` calling `start_scheduler_task()` and `await stop_scheduler_task()`. | `test_lifespan_starts_and_stops_scheduler` | Fixed & Verified |
| **F. `datetime.utcnow()` cleanup & UTC helper** | Confirmed | `api/tests/test_google_oauth.py:268,334` used deprecated `datetime.datetime.utcnow()`; codebase lacked one shared UTC helper. | `5eef78f`: Created `api/timeutil.py` (`utc_now`, `utc_now_iso`, `utc_days_ago_iso`), updated `test_google_oauth.py`, `api/google_auth.py:289`, and `api/seed/loader.py:32`. | `test_utc_helper_and_no_utcnow_in_repo` (AST repo scan) | Fixed & Verified |
| **G. Port consistency (single port source)** | Confirmed | Root `package.json:13` (`dev:api`) launched uvicorn on `--port 8000` while backend/Compose/Vite expected `8100` (`PORT`). | `5a16620`: Updated `package.json` `dev:api` to read `settings.urls.PORT`/`API_HOST` from `api/config.py`; parameterized `web/vite.config.ts` (`WEB_PORT`, `PORT`) and `marketing/package.json` (`MARKETING_PORT`); documented compose ports in `.env.example`. | `test_single_port_source_consistency` | Fixed & Verified |
| **H. `/api/health` missing `status` import** | Confirmed | `api/main.py:4` did not import `fastapi.status`, causing unhealthy `/api/health` responses (`api/main.py:188`) to raise `NameError` HTTP 500 instead of 503 JSON. | `4bf5b9c`: Added `status` import to `from fastapi import FastAPI, Request, Response, status`. | `test_health_unhealthy_storage_returns_503_json`, `test_health_unhealthy_db_returns_503_json` | Fixed & Verified |
| **I. HTTPX per-request `cookies=` warnings** | Confirmed | 116 per-request `cookies=...` calls across 12 `api/tests/*.py` files emitted 120 HTTPX `DeprecationWarning` messages. | `4cf885b`: Converted all 116 call sites across the 12 test files to client-level `TestClient(app, cookies=...)`. Warnings dropped from 121 to 1 (`SAWarning` only). | `test_no_per_request_cookies_in_tests` (AST guard across `api/tests/`) | Fixed & Verified |

---

## 2. Docker & Compose Changes Summary

- **`api/Dockerfile`**: Runs as non-root `appuser`, copies `./api` source into `/app/api`, creates writable `/app/data/{uploads,backups}`, includes Python HTTP `HEALTHCHECK` against `http://127.0.0.1:${PORT}/api/health`, and launches `uvicorn` using `${API_HOST:-0.0.0.0}` and `${PORT:-8100}`.
- **`web/Dockerfile`**: Builds production Vite bundle (`ARG VITE_API_URL`) and serves via `nginx:alpine` running as non-root `USER nginx` on unprivileged port `5173` (`web/nginx.conf`), with `wget` `HEALTHCHECK`.
- **`marketing/Dockerfile`**: Builds Next.js standalone/production server, drops root to `USER node`, adds `wget` `HEALTHCHECK`, and starts Next.js on `${PORT:-3000}`.
- **`docker-compose.yml` & `infra/docker-compose.yml`**: Removed obsolete `version: "3.8"`, added optional `env_file` references, replaced inline `resii.local` fallbacks with explicit required env checks (`:?Set ... in env`), added `healthcheck` and `restart: unless-stopped` on every service (`caddy`, `api`, `web`, `marketing`, plus `postgres` and `redis` in `infra/docker-compose.yml`), added `resii_data` named volume on `api`, gated startup ordering on `condition: service_healthy`, and parameterized exposed ports (`API_PORT`, `PORT`, `WEB_PORT`, `MARKETING_PORT`, `HTTP_PORT`, `HTTPS_PORT`). Both configurations passed `docker compose config --quiet` (Compose v5.3.1).

---

## 3. Job Source Attribution Matrix Summary

Detailed per-connector requirements are maintained in [`docs/SOURCES_ATTRIBUTION.md`](SOURCES_ATTRIBUTION.md):
- **Verified Aggregators/Feeds:**
  - `adzuna`: `https://developer.adzuna.com/docs/terms_of_service` — visible `"Adzuna"` label + local-domain hyperlink (`source_attribution_url` derived safely from `source_job_url` scheme+netloc).
  - `remotive`: `https://github.com/remotive-com/remote-jobs-api` — visible `"Remotive"` credit + direct job back-link (`source_job_url`); <= 4 calls/day, <= 2 req/min, 24h delay.
  - `jobicy`: `https://jobicy.com/jobs-rss-feed` — visible `"Jobicy"` credit + direct job back-link (`source_job_url`); <= 1 poll/hour.
  - `arbeitnow`: `https://www.arbeitnow.com/terms` — Section 11 requires hyperlink back to `https://www.arbeitnow.com`.
- **Unverified Public ATS Boards (`greenhouse`, `lever`, `ashby`, `smartrecruiters`, `workable`):** Marked **UNVERIFIED** for universal third-party aggregator terms; rendered as clickable `Source: <Provider>` links pointing to the validated employer ATS posting URL (`source_job_url`) and subject to per-employer career-site terms.

---

## 4. Hardcoded Values Audit & Allowlist Updates

### New Config Keys Documented in `api/config.py`, `.env.example`, and `docs/CONFIGURATION.md`

| Key | Location | Purpose | Default | Required in Prod? |
|---|---|---|---|---|
| `STRIPE_WEBHOOK_TOLERANCE_SECONDS` | `BillingConfig` (`api/config.py`) | Maximum Stripe webhook timestamp skew/replay window passed to `stripe.Webhook.construct_event(..., tolerance=...)` | `300` (`int`) | No (explicit non-secret operational default `300`; overrides via env; `STRIPE_SECRET_KEY` and `STRIPE_WEBHOOK_SECRET` remain required for Stripe billing). |
| `API_PORT`, `WEB_PORT`, `MARKETING_PORT`, `HTTP_PORT`, `HTTPS_PORT` | `.env.example`, Compose, Vite/Marketing scripts | Parameterize host/dev bind ports across monorepo services without editing code | `8100`, `5173`, `3000`, `80`, `443` | Optional override per deployment topology (`PORT` defaults `8100` for API). |

### Allowlist Updates (`docs/hardcoded_allowlist.json`)
- Updated 7 shifted line numbers caused by adding imports/helpers in Item F and Item C:
  - `api/google_auth.py`: lines `116`, `209`, `263` (external Google OAuth 2.0 protocol endpoints).
  - `api/jobs.py`: lines `208` (`15`, `100`), `444` (`4`), `571` (`3`) (pagination/query slice invariants).
- Added 2 container loopback probe entries:
  - `marketing/Dockerfile:21` (`http://127.0.0.1:${PORT:-3000}/`) and `web/Dockerfile:30` (`http://127.0.0.1:${WEB_PORT:-5173}/`) — in-container `HEALTHCHECK` loopback probes parameterized by env vars.
- `python scripts/scan_hardcoded.py --strict` exit status: **0 (`[PASS] Strict check passed: All hardcoded findings are cataloged in allowlist.`)**.

---

## 5. Verification Results (Final State)

- Full test suite (`python -m pytest api/tests -q`, run on final code commit `4cf885b`): **337 passed, 4 failed** (the exact 4 pre-existing baseline failures listed above; 0 regressions), **1 warning** (reduced from 121; 0 HTTPX `cookies=` deprecation warnings).
- Regression suite + Alembic + config layer (`pytest -W error::DeprecationWarning api/tests/test_p7_small_items.py api/tests/test_alembic_baseline.py api/tests/test_config_layer.py -v`): **17 passed** in 9.66s (10 P7 tests + 2 Alembic + 5 config tests).
- Strict hardcoded scanner (`python scripts/scan_hardcoded.py --strict`): **PASS** (611 scanned, 0 unallowed findings).
- Web TypeScript & Vite build (`npm --prefix web run build`): **PASS**.
- Docker Compose validation (`docker compose -f docker-compose.yml config --quiet` and `docker compose -f infra/docker-compose.yml config --quiet`): **PASS** (`rc=0` for both).

---

## 6. Unverified Items, Disagreements & Residual Risks

- **Unverified Items:**
  - ATS board terms for `greenhouse`, `lever`, `ashby`, `smartrecruiters`, and `workable` (no universal public aggregator license terms located; marked **UNVERIFIED** in [`docs/SOURCES_ATTRIBUTION.md`](SOURCES_ATTRIBUTION.md)).
  - Live Stripe webhook end-to-end verification with official `stripe-python` SDK (not installed in local Python environment; verified via signature/raw-body/tolerance/DB-idempotency contract fake matching `stripe.Webhook.construct_event`).
  - Live `docker compose build` / container runtime boot was not executed against Docker daemon (only `docker compose config --quiet` static schema validation ran).
- **Disagreements / Nuances:**
  - For `api/billing.py` webhook testing without external Stripe network calls or installed `stripe` package, `test_stripe_webhook_idempotency_raw_body_and_events` injects a strict `sys.modules["stripe"]` stub enforcing raw `bytes` payload and `tolerance == settings.billing.STRIPE_WEBHOOK_TOLERANCE_SECONDS`.
  - Root `docker-compose.yml` was upgraded to include `caddy`, `web` (production Vite/Nginx container build), and `marketing` instead of leaving `web` running `npm install && npm run preview` as root; local hot-reload development continues via `npm run dev:api` / `dev:web` / `dev:marketing`.
- **Residual Risks:**
  - `stripe` SDK should be installed in production container images (`api/requirements.txt` / Docker image build verification recommended before deploy).
  - Running `resii-caddy` on host ports `80`/`443` requires appropriate port permissions or overriding `HTTP_PORT`/`HTTPS_PORT` in `.env`.
  - `TestClient(app, cookies=...)` creates a lightweight client wrapper per cookie switch in migrated tests; while fast and warning-free, module-level unauthenticated calls remain isolated.
