# Audit & Remediation Report: Phase 5 – Extension Security, Compliance & Store Readiness

**Repository:** `E:\SUMED_DATA\Rezifi` (`main` branch)  
**Scope:** Backend `/api` extension auth/pairing/CSRF/CORS and Browser Extension `/extension` (MV3) + Web Device Controls `/web`  
**Test Isolation Verified:** All tests and brute-force probes ran strictly against temporary SQLite databases and temporary upload directories (`data/resii.db`, root `rezifi.db`, and `data/uploads/` untouched).

---

## 1. Phase 1 Verdicts (Items 1–7)

| Concern | Verdict | Phase 1 Verification Summary |
| :--- | :--- | :--- |
| **1. Extension tokens (`expires_at`, `last_used_at`, `device_label`, refresh, web revoke, popup unpair)** | **CONFIRMED** | `ExtensionTokenModel` had `expires_at`, `last_used_at`, `revoked`, `revoked_at`, SHA-256 `token_hash`, `name`, `scope`, but **no `device_label`**, unthrottled `last_used_at` writes, no `/token/refresh` rotation endpoint, and no web-side `/devices` list/revoke endpoints or UI. (Popup `Disconnect` already called `DISCONNECT_EXTENSION` -> `/api/v3/extension/disconnect` + `chrome.storage.local.clear()`.) |
| **2. Pairing codes (alphabet/length, brute-force lockout/backoff, constant-time compare, `X-Forwarded-For`)** | **CONFIRMED** | Codes were 32 hex chars (`RESII-<hex>`), lacked per-code attempt tracking/backoff/invalidation, lacked constant-time `hmac.compare_digest` and timing floor (`18.95ms` wrong vs `42.21ms` near-correct). Rotating `X-Forwarded-For` behind `TRUSTED_PROXIES` bypassed rate limiting (`500/500` x `401`, zero `429`). |
| **3. Extension storage (`chrome.storage.local`)** | **CONFIRMED** | `service-worker.ts` stored `resii_token`, `resii_user`, `resii_profile`, `resii_facts`, and full `resii_resumes` indefinitely with **no TTL** and persisted full resume data locally. |
| **4. Auto-submit & ToS-sensitive adapters** | **CONFIRMED** | All 11 adapters (`extension/src/content/adapters/*`) were fill-only, **but `extension/src/content/review-overlay.ts:998-1033` (`triggerPageSubmitAndTrack`) programmatically called `submitBtn.click()`** on final submit/apply controls. `LinkedInAdapter` (`*.linkedin.com/jobs/*`) & proprietary career portals carry ToS risk (**NEEDS DISCUSSION**). |
| **5. Docs ToS / no-submit claims** | **CONFIRMED** | `docs/EXTENSION_ARCHITECTURE_AUDIT.md:66` ("leaves the final click to the human candidate to prevent... TOS violations") and `docs/PHASE_6F_ARCHITECTURE.md:18` ("NEVER submits an application autonomously") contradicted `review-overlay.ts:1032`. |
| **6. CORS, Cookie-vs-Bearer separation & CSRF exemptions** | **CONFIRMED** | CORS properly allowed `FRONTEND_URL` and rejected untrusted origins. However, `api/auth.py` accepted web cookies on Bearer extension routes (`200` on `/api/v3/extension/status`) and Bearer tokens on cookie web routes (`200` on `/api/auth/sessions`), and `api/main.py:89` exempted all `/api/v3/extension/` routes from CSRF including cookie-authenticated `/pairing-code` & `/quick-pair`. |
| **7. Store-readiness (permissions, privacy policy, remote code)** | **CONFIRMED** | Zero remote code (`esbuild` bundle), but `docs/EXTENSION_STORE_READINESS.md` checklist and permission justifications were missing, and `optional_host_permissions: ["https://*/*"]` + placeholder build icons require review before CWS submission (**NEEDS DISCUSSION**). |

---

## 2. Brute-Force & Timing Probe Results (Before vs After)

Measured on isolated temp SQLite DBs with 500 wrong pairing attempts per scenario (`test_extension_security_p5.py` + Phase 1/3 temp probes):

| Scenario (500 Attempts) | Before Fix | After Fix | Protection Mechanism |
| :--- | :--- | :--- | :--- |
| **Single IP** | `{401: 10, 429: 490}`, `0` accepted | `{401: 8, 429: 492}` | Per-IP `RATE_LIMIT_EXT_PAIR_IP`, exponential backoff at `EXTENSION_PAIRING_LOCKOUT_THRESHOLD=3`, code invalidation at `EXTENSION_PAIRING_MAX_ATTEMPTS_PER_CODE=5` |
| **Rotating `X-Forwarded-For` (Untrusted Proxy)** | `{401: 10, 429: 490}` | `{401: 8, 429: 492}` | `resolve_client_ip` ignores `X-Forwarded-For` unless peer IP is in `TRUSTED_PROXIES` |
| **Rotating `X-Forwarded-For` (`testclient` in `TRUSTED_PROXIES`)** | **`{401: 500}` (0 blocked!)** | **`{401: 18, 429: 482}`** | Per-code `failed_attempts` + `locked_until` exponential backoff (`2.0s`..`60.0s`) + code invalidation (`consumed=True`) + global `ext_pair_global_lockout` (`20/300s`) |
| **Timing Oracle (wrong vs near-correct prefix)** | `wrong_avg=18.95ms`, `near_avg=42.21ms` (`23.26ms` delta) | `wrong_avg=55.41ms`, `near_avg=59.96ms` (`4.55ms` delta) | `hmac.compare_digest` + `EXTENSION_PAIRING_TIMING_FLOOR_MS=40` |

---

## 3. Permissions & Storage Table (Before vs After)

| Item | Before | After |
| :--- | :--- | :--- |
| **Manifest `permissions`** | `["activeTab", "storage", "scripting", "tabs"]` | Unchanged (`activeTab`, `storage`, `scripting`, `tabs`) — documented in [`docs/EXTENSION_STORE_READINESS.md`](EXTENSION_STORE_READINESS.md) |
| **Manifest `host_permissions`** | `[]` in source `manifest.json`; `build.js` outputs `[<API_ORIGIN>/*]` (dev adds `localhost:<PORT>/*`) | Verified by `test_extension_dev_vs_prod_manifest_build`: prod includes ONLY configured `API_BASE_URL` origin and rejects `localhost`/`127.0.0.1` |
| **Manifest `optional_host_permissions`** | `["https://*/*"]` | Kept as optional runtime prompt for custom career domains (flagged in Needs Human/Legal Decision) |
| **Manifest `content_scripts[0].matches`** | 22 `ats_matches` (+ `dev_matches` in dev) | Prod excludes `dev_matches` (`localhost`, `127.0.0.1`, `file:///*`) |
| **`chrome.storage.local` contents & TTL** | `resii_token`, `resii_user`, `resii_profile`, `resii_facts`, full `resii_resumes` (no TTL) | Stores `resii_token` + TTL-bounded `resii_cache` (`user`, minimal `profile`, `resumeMeta` ID/title/ATS score only — **no full resume text/facts**), expiring after `EXTENSION_STORAGE_CACHE_TTL_SECONDS` (`900s`) and cleared on unpair (`DISCONNECT_EXTENSION`) |

---

## 4. Adapter & Submit-Guard Audit Table

| Adapter / Component | Fills Fields | Clicks Controls | Navigates | Legal / ToS Risk |
| :--- | :--- | :--- | :--- | :--- |
| `CornerstoneAdapter` (`*.csod.com`) | Yes | Never (`0` calls) | Never | Low–Medium |
| `GenericFormAdapter` (custom domains) | Yes | Never (`0` calls) | Never | Low |
| `GoogleAdapter` (`careers.google.com`) | Yes | Never (`0` calls) | Never | Medium |
| `GoogleFormsAdapter` (`docs.google.com/forms/*`) | Yes | Never (`0` calls) | Never | Low |
| `GreenhouseAdapter` (`boards.greenhouse.io`) | Yes | Never (`0` calls) | Never | Low |
| `LeverAdapter` (`jobs.lever.co`) | Yes | Never (`0` calls) | Never | Low |
| `LinkedInAdapter` (`*.linkedin.com/jobs/*`) | Yes | Never (`0` calls) | Never | **High** (LinkedIn User Agreement anti-automation clause) |
| `MicrosoftAdapter` (`careers.microsoft.com`) | Yes | Never (`0` calls) | Never | Medium |
| `MicrosoftFormsAdapter` (`forms.office.com`) | Yes | Never (`0` calls) | Never | Low |
| `SmartRecruitersAdapter` (`jobs.smartrecruiters.com`) | Yes | Never (`0` calls) | Never | Low |
| `WorkdayAdapter` (`*.myworkdayjobs.com`) | Yes | Never (`0` calls) | Never | Medium |
| `review-overlay.ts` + `submit-guard.ts` | N/A (UI) | **Fixed:** removed `submitBtn.click()`; `safeHighlightSubmitTarget` highlights only | Never | Low (blocks final submit clicks via `extension/submit_blocklist.json`) |

---

## 5. Summary of Changes & New Config Keys

### 5.1 Code & Schema Changes
- **Auth & CSRF Separation (`api/auth.py`, `api/ai/privacy.py`, `api/main.py`, `api/constants.py`):** Split `get_cookie_user` (web cookie routes only) from `get_extension_bearer_user` / `require_extension_verified_user` / `require_extension_ai_consent` (extension Bearer/X-Extension-Token routes only, with throttled `last_used_at` updates). Replaced blanket `path.startswith("/api/v3/extension/")` CSRF exemption with explicit `EXTENSION_CSRF_EXEMPT_PATHS` (`pair`, `disconnect`, `rotate-token`, `token/refresh`, `tailor`, `match`, `generate-answers`, `track-application`).
- **Extension Token Lifecycle & Pairing (`api/models.py`, `api/extension.py`, `api/migrations/versions/31cd2d08a62a_add_extension_device_label_and_pairing_.py`):** Added `extension_tokens.device_label` and `extension_pairing_codes.{failed_attempts, locked_until}`; Crockford Base32 pairing code generation; per-code + global pairing lockout/exponential backoff + timing floor; `POST /api/v3/extension/token/refresh` (with configured grace period); `GET /api/v3/extension/devices` and `DELETE /api/v3/extension/devices/{id}`; plus web UI in `web/src/pages/AccountPage.tsx` and `web/src/i18n/en.ts`.
- **Extension Client (`extension/`):** Created `extension/submit_blocklist.json` and `extension/src/content/submit-guard.ts`; removed `submitBtn.click()` from `review-overlay.ts`; minimized `chrome.storage.local` to `resii_token` + TTL-bounded `resii_cache` in `service-worker.ts` & `build.js`; added `refreshToken()` to `api-client.ts`; updated `docs/EXTENSION_ARCHITECTURE_AUDIT.md`, `docs/PHASE_6F_ARCHITECTURE.md`, and created [`docs/EXTENSION_STORE_READINESS.md`](EXTENSION_STORE_READINESS.md).

### 5.2 New Configuration Keys (`api/config.py`, `.env.example`, `docs/CONFIGURATION.md`)

| Key | Purpose | Default | Required in Prod |
| :--- | :--- | :--- | :--- |
| `EXTENSION_TOKEN_REFRESH_GRACE_SECONDS` | Grace window (s) before rotated old token expires | `60` | No |
| `EXTENSION_LAST_USED_THROTTLE_SECONDS` | Minimum interval (s) between `last_used_at` DB writes | `60` | No |
| `EXTENSION_PAIRING_CODE_LENGTH` | Crockford Base32 pairing code body length | `16` | No |
| `EXTENSION_PAIRING_CODE_ALPHABET` | Crockford Base32 alphabet (no `I/L/O/U`) | `0123456789ABCDEFGHJKMNPQRSTVWXYZ` | No |
| `EXTENSION_PAIRING_MAX_ATTEMPTS_PER_CODE` | Failed guesses before active code is invalidated | `5` | No |
| `EXTENSION_PAIRING_LOCKOUT_THRESHOLD` | Failed guesses before exponential backoff starts | `3` | No |
| `EXTENSION_PAIRING_BACKOFF_BASE_SECONDS` | Base backoff duration (s) | `2.0` | No |
| `EXTENSION_PAIRING_BACKOFF_MAX_SECONDS` | Maximum backoff duration (s) | `60.0` | No |
| `EXTENSION_PAIRING_GLOBAL_LOCKOUT_MAX` | Global failed attempts across all IPs within window | `20` | No |
| `EXTENSION_PAIRING_GLOBAL_WINDOW_SECONDS` | Global lockout sliding window (s) | `300` | No |
| `EXTENSION_PAIRING_TIMING_FLOOR_MS` | Minimum rejection latency floor (ms) on `/pair` | `40` | No |
| `EXTENSION_STORAGE_CACHE_TTL_SECONDS` | Extension `resii_cache` TTL (s) injected at build time | `900` | No |
| `RATE_LIMIT_EXT_TOKEN_REFRESH` | Rate limit policy for `/token/refresh` | `10/60s` | No |
| `RATE_LIMIT_EXT_DEVICES` | Rate limit policy for `/devices` endpoints | `30/60s` | No |

---

## 6. Verification & Test Results

- **Backend Full Suite (`python -m pytest api/tests -q`):**
  - Baseline: `348 passed, 4 failed, 1 warning`
  - Final (`task-5306`): **`352 passed, 4 failed, 1 warning`** in `390.75s` (+4 new tests in [`test_extension_security_p5.py`](file:///e:/SUMED_DATA/Rezifi/api/tests/test_extension_security_p5.py), **0 regressions**).
  - Exact 4 pre-existing baseline failures (unchanged):
    1. `api/tests/test_phase2.py::test_get_resume_document_and_headers`
    2. `api/tests/test_phase2_stage1_config.py::test_settings_openrouter_and_huggingface_attributes`
    3. `api/tests/test_phase3.py::test_tailor_read_words_and_plan`
    4. `api/tests/test_phase6e3_acceptance.py::TestFailurePaths::test_corrupted_tailoring_apply_does_not_corrupt_source`
- **Extension Unit Suite (`npm --prefix extension test`):**
  - Baseline: `30 passed, 0 failed` -> Final: **`32 passed, 0 failed`** (`test 30` submit-guard & all 11 adapters fill-only, `test 31` storage minimization/TTL/unpair).
- **Builds & Schema:** `npm --prefix extension run build` passed (`service-worker.js 34.4kb`, `content/index.js 137.4kb`, `popup/popup.js 4.8kb`), `npm --prefix web run build` passed (`1522 modules`), `test_alembic_baseline.py` (`2 passed`, `alembic check` clean).

---

## 7. Needs Human / Legal Decision

1. **LinkedIn (`*.linkedin.com/jobs/*`) & Proprietary Career Portals:** Even with `submit-guard.ts` guaranteeing fill-only behavior (zero auto-submit), LinkedIn's User Agreement prohibits third-party browser extensions interacting with its DOM. Decide whether to remove `https://*.linkedin.com/jobs/*` from `extension/ats_hosts.json` before public distribution.
2. **Chrome Web Store Policy & `optional_host_permissions` (`https://*/*`):** Confirm whether broad optional HTTPS host permissions are acceptable for Store review vs restricting custom domains to `activeTab`-only injection, and finalize a public Privacy Policy URL + production 16/48/128px PNG icons before submission.
3. **Hardcoded Values Audit:** All new extension limits/TTLs/alphabets/thresholds live in `api/config.py` + `.env.example` + `docs/CONFIGURATION.md` (144 settings), invariants (`EXTENSION_CSRF_EXEMPT_PATHS`, `EXTENSION_AUTH_TOKEN_PREFIX`, `EXTENSION_PAIRING_CODE_PREFIX`, `MIN_PAIRING_CODE_LENGTH`, `EXPONENTIAL_BACKOFF_BASE`) in `api/constants.py`, and submit patterns in `extension/submit_blocklist.json`. `python scripts/scan_hardcoded.py --strict` passed (`[PASS]`, 632 scanned; zero new business values added to `docs/hardcoded_allowlist.json`).
4. **Residual Risks:** (a) Background quick-pair on extension startup still requires an active authenticated browser cookie + CSRF if used; (b) `token/refresh` sliding grace window leaves the old token valid for `EXTENSION_TOKEN_REFRESH_GRACE_SECONDS` (`60s` default) to avoid racing in-flight calls; (c) `test_demo_pairing_codes_are_rejected` in `api/tests/test_auth_security.py` now clears stale unconsumed pairing codes before asserting `401` so prior test runs do not trigger the new `429` lockout threshold.
