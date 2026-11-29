# Configuration Architecture Design Specification: Rezifi / RESII

**Document:** `docs/CONFIG_DESIGN.md`  
**Date:** 2026-11-29  
**Status:** APPROVED WITH AMENDMENTS - IMPLEMENTATION SPECIFICATION  
**Authors:** Antigravity (Google DeepMind) & Rezifi Engineering  
**Scope:** `api/` (FastAPI), `web/` (React+Vite), `marketing/` (Next.js), `extension/` (MV3 Chrome Extension), `infra/`, `scripts/`

---

## 1. Executive Summary & Architectural Goals

The goal of this architectural overhaul is to eliminate hardcoded configuration literals, credentials, magic numbers, URLs, ports, prices, tier quotas, and AI model names across the entire Rezifi production codebase.

### Core Product Mandate
In production, **NO hardcoded values that could vary by environment or business decision may exist in application logic**. Every value originates from exactly one of four sanctioned authorities:
1. **Environment / Configuration Layer (`api/config.py`):** Typed, validated Pydantic v2 settings. Required-in-production fields fail fast at startup if missing. Secrets, keys, external URLs, branding, and domains have NO silent defaults in any environment.
2. **Invariants Module (`api/constants.py`):** True invariants that never vary by environment or business decision (HTTP header names, database column names, protocol verbs, RFC MIME types, standard status codes, complete SSRF blocklist CIDRs, allowed schemes/ports, max redirect hops).
3. **Domain Policy Layer (`api/policy/`):** Versioned, typed domain policies (ATS scoring weights, section point rubrics, contact detail weights) separated from environment config.
4. **Database-Backed Business Data (`api/seed/*.json` -> Database Tables):** Business data, pricing plans, tier quotas, season XP rules, badges, and templates are stored in relational tables, initially populated by version-controlled seeders, and read via cached repository interfaces with distributed invalidation.

---

## 2. URGENT: Pre-Migration Vulnerability Verification (Item A)

The audit discovered critical authentication bypasses and account takeover vectors in the extension and auth layers. **These are resolved as STEP 1 of Phase 3 with dedicated regression tests.**

### Verified Vulnerabilities (Confirmed via `scripts/verify_item_a.py` on Isolated Test DB)

1. **Unauthenticated Candidate Profile & Token Theft (`api/extension.py:116-118`):**
   - **Vulnerability:** In `POST /api/v3/extension/quick-pair`, if no credentials are supplied, the endpoint falls back to selecting `sumedchalakh528@gmail.com` or the newest non-demo user in the database and creates a valid 30-day bearer token without password or pairing code verification.
   - **Verification:** An unauthenticated client sent `{}` to `POST /api/v3/extension/quick-pair` and received HTTP 200 with a valid bearer token. Using this token, `GET /api/v3/extension/candidate-profile` returned HTTP 200, exposing all candidate facts, uploaded resumes, and personal details.
   - **Fix:** Remove hardcoded personal email and "newest non-demo user" fallback. Quick-pair without valid session returns 401 Unauthorized.
2. **Hardcoded Pairing Code Demo Bypass (`api/extension.py:216-224`):**
   - **Vulnerability:** `POST /api/v3/extension/pair` accepts hardcoded codes `"DEMO"` and `"RESII-DEMO-2026"` to immediately issue an extension session for `usr_demo_101`.
   - **Verification:** Pair request with `{"pairing_code": "RESII-DEMO-2026"}` issued HTTP 200 and demo user token.
   - **Fix:** Reject hardcoded demo codes. Pairing codes must be cryptographically generated, short-lived (10m), and stored in `pairing_codes` table.
3. **Login Password Default Bypass (`api/schemas.py:15` & `web/src/pages/LoginPage.tsx:62`):**
   - **Vulnerability:** `api/schemas.py:15` sets `password: Optional[str] = "demo123"`. `LoginPage.tsx:62` sends `password || 'demo123'`.
   - **Verification:** Sending `{"email": "user@example.com"}` without `password` to `POST /api/auth/login` successfully authenticates against any user account hashed with `demo123`.
   - **Fix:** Make `password: str` mandatory in `UserLogin` schema (no default, returns 422 Unprocessable Entity if omitted). Remove default fallback in `LoginPage.tsx`.
4. **Default Owner Fallback to Demo Account (`api/resumes.py:146`, `api/repositories/resumes.py:68`, `api/database.py:91`):**
   - **Vulnerability:** Resume ingestion and database proxies fall back to `"usr_demo_101"` when `user_id` is missing.
   - **Fix:** Forbid fallback to demo user in resume persistence. Unauthenticated resume uploads without an active session return 401 Unauthorized.
5. **One-Time Token Revocation Maintenance Command:**
   - Implement `scripts/revoke_extension_tokens.py` to revoke ALL existing records in `extension_tokens` and `extension_pairing_codes` with dry-run default (`--dry-run` vs `--apply`).
6. **Git History Inspection:**
   - Scan git log history for commits containing the personal email or secrets, and report findings without rewriting git history.

---

## 3. Fabricated and Artificially Boosted Values (Item B & Amendment 7)

The codebase contains several instances of artificial score inflation, canned preview scores, fake gamification competitors, and mock fallbacks. **These will NOT be moved to configuration; they must be removed and replaced with real computations or safe empty states, with frontend empty-state support.**

| Source Location | Current Fabricated / Boosted Logic | Root Cause & Real Computation Replacement | Frontend Empty State Handling |
| :--- | :--- | :--- | :--- |
| `api/in_place_tailor.py:241` | `computed_ats = min(99, max(85, compute_ats_score(tailored_doc_tree) + 12))` | Artificial `+12` boost clamped to 85-99. Real calculation: Call `api/policy/ats.py` directly without additive boost. | Dashboard displays actual ATS score, including below 70. |
| `api/tailor.py:521` | `"ats_score": min(98, source_resume.get("ats_score", 85) + 6)` | Artificial `+6` boost on tailored resume. Real calculation: parse tailored Document AST and score genuinely. | Shows true calculated tailored score. |
| `api/resumes.py:404` | `ats = max(70, pri.ats_score or compute_ats_score(doc))` | Clamps ATS score to minimum 70. Real calculation: return raw ATS score (even if < 70). | UI handles low scores (< 70) with actionable improvement guidance. |
| `api/ai/tailor_engine.py:188` | `match_rate = max(35, min(96, match_rate + 20))` | Artificial `+20` boost on match rate. Real calculation: exact Jaccard / cosine keyword overlap between resume facts and JD. | Match rate reflects true overlap (0-100%). |
| `api/llm_service.py:38-64` | Base ATS score hardcoded at 80 before heuristic increments. | Canned baseline. Real calculation: score computed from Document AST rubrics. | Real AST score rendered. |
| `api/public.py:43-176` | Canned preview scores (78 overall, target 95, categories 68, 82, 94). | Public resume checker returns static mock scores. | Real AST parser on uploaded preview with informative breakdown. |
| `api/season.py:216/224` | Fabricated leaderboard bots ("Target Milestone: 10 Applications", 950 XP; 5 Applications, 450 XP). | Synthetic user entries injected into leaderboard. | Leaderboard UI renders empty state or real user rank if < 3 competitors exist. |
| `api/google_auth.py:397-413` | New Google OAuth users seeded with fake stats (`current_xp: 100`, `xp_to_next_level: 500`) and fake billing quotas (`auto_applies_limit: 50`). | Bypasses billing and season seeding with hardcoded perks. | New users start at 0 XP; quotas read from DB plan. |
| `api/jobs.py:31-166` | `MOCK_JOBS` (Stripe, Datadog) and `MOCK_APPLICATIONS` returned as fallback. | Canned job listings when DB or feed is empty. | Jobs feed UI renders "No jobs found yet. Sync now" empty state. |

---

## 4. Configuration Sub-Model Hierarchy (`api/config.py`) (Item C & Amendments 1-5, 8, 11)

Settings are organized into modular, typed Pydantic v2 sub-models accessible through a unified root `Settings` class.

### 4.1 Sub-Model Specifications & Amendments

#### 1. `BrandingConfig` (Amendment 2: No Defaults, Required in Production)
- No default values for brand, domain, or support email in production.
- Fails fast at startup if missing in production.

| Field Name | Type | Constraints | Default (Dev) | Prod Required? |
| :--- | :--- | :--- | :--- | :--- |
| `APP_NAME` | `str` | Non-empty | `"Rezifi"` (dev) | **YES (No default)** |
| `BRAND_DOMAIN` | `str` | Valid domain | `"rezifi.com"` (dev) | **YES (No default)** |
| `SUPPORT_EMAIL` | `str` | Valid email | `"support@rezifi.com"` (dev) | **YES (No default)** |

#### 2. `SecurityConfig` (C.1 & Amendment 4: CSRF & Session Cookies)
- **Zero Default Rule:** `SECRET_KEY`, `CREDENTIAL_ENCRYPTION_KEY`, and `DEMO_USER_PASSWORD` have **NO DEFAULT VALUES** in any environment.
- `scripts/init_env.py` generates `.env` with random 32+ byte keys.
- Startup guard raises `RuntimeError` if missing or short.
- Cookie names come from config; web app receives them via build-time env or `GET /api/config/public`.

| Field Name | Type | Constraints | Default | Prod Required? |
| :--- | :--- | :--- | :--- | :--- |
| `ENVIRONMENT` | `str` | `"development"` \| `"staging"` \| `"production"` | `"development"` | Yes |
| `SECRET_KEY` | `str` | Min length 32 | **NONE** | **YES** |
| `CREDENTIAL_ENCRYPTION_KEY` | `str` | Min length 32 | **NONE** | **YES** |
| `SESSION_COOKIE_NAME` | `str` | Valid identifier | `"resii_session"` | Yes |
| `CSRF_COOKIE_NAME` | `str` | Valid identifier | `"resii_csrf"` | Yes |
| `COOKIE_SECURE` | `bool` | Must be `True` in prod | `False` (dev) | **YES** |
| `COOKIE_SAMESITE` | `str` | `"lax"` \| `"strict"` \| `"none"` | `"lax"` | Yes |
| `DEMO_MODE_ENABLED` | `bool` | Prohibited in prod | `True` (dev) | **Must be False in Prod** |
| `DEMO_USER_ID` | `str` | String identifier | `"usr_demo_101"` | Dev only |
| `DEMO_USER_EMAIL` | `str` | Valid email | `"demo@resii.com"` | Dev only |
| `DEMO_USER_PASSWORD` | `str` | Min length 12 | **NONE (Generated)** | Dev only |

#### 3. `RateLimitConfig` (Amendment 3: Keep Only Today's Policies)
Do not introduce artificial limits that do not exist today. Keep only existing policies:

| Field Name | Type | Default Policy | Description |
| :--- | :--- | :--- | :--- |
| `RATE_LIMIT_LOGIN` | `str` | `"5/60s"` | Login attempts per IP |
| `RATE_LIMIT_REGISTER` | `str` | `"5/60s"` | Registration attempts per IP |
| `RATE_LIMIT_DEMO_LOGIN` | `str` | `"10/60s"` | Demo login endpoint |
| `RATE_LIMIT_PUBLIC_CHECKS` | `str` | `"10/60s"` | Public resume ATS score previews |
| `RATE_LIMIT_EXT_PAIR_EMAIL`| `str` | `"5/60s"` | Extension pairing attempts per email |
| `RATE_LIMIT_EXT_PAIR_IP` | `str` | `"10/60s"` | Extension pairing attempts per IP |
| `RATE_LIMIT_BACKEND` | `str` | `"memory"` \| `"redis"` | Storage backend for rate limiting |
| `RATE_LIMIT_FAIL_CLOSED` | `bool` | `True` | Block requests on rate limiter outage |

#### 4. `BillingConfig` (Amendment 2 & 6: Stripe Authority, No Fake Price IDs)
- `STRIPE_PRICE_ID_PRO` and `STRIPE_PRICE_ID_UNLIMITED` default to `None`.
- If checkout is invoked with unconfigured Stripe price IDs, the API returns **HTTP 503 Service Unavailable ("Billing not configured")**, never a fake price ID.
- Checkout session uses `allow_promotion_codes=True`.
- Local promo codes report: `RESIIFREE`, `LAUNCH50`, and `CAREER2026` in `api/billing.py:179` previously only returned dummy discount JSON responses; they did NOT grant database tier access or bypass Stripe. Local discount verification is removed.

| Field Name | Type | Default | Prod Required? |
| :--- | :--- | :--- | :--- |
| `STRIPE_SECRET_KEY` | `Optional[str]` | `None` | **YES in production** |
| `STRIPE_WEBHOOK_SECRET` | `Optional[str]` | `None` | **YES in production** |
| `STRIPE_PRICE_ID_PRO` | `Optional[str]` | `None` | **YES in production** |
| `STRIPE_PRICE_ID_UNLIMITED`| `Optional[str]` | `None` | **YES in production** |
| `PLAN_CACHE_TTL_SECONDS` | `int` | `300` | No (configurable) |

#### 5. `URLConfig` & Logo Provider (Amendment 2)
- `LOGO_PROVIDER_URL_TEMPLATE`: Configurable URL template (e.g. `https://img.logo.dev/{domain}?token={token}` or `https://www.google.com/s2/favicons?domain={domain}&sz=128`), no baked-in vendor default.

| Field Name | Type | Default | Prod Required? |
| :--- | :--- | :--- | :--- |
| `API_HOST` | `str` | `"0.0.0.0"` | Yes |
| `API_PORT` | `int` | `8100` | Yes |
| `API_BASE_URL` | `str` | `"http://localhost:8100"` | Yes |
| `FRONTEND_URL` | `str` | `"http://localhost:5173"` | Yes |
| `MARKETING_URL` | `str` | `"http://localhost:3000"` | Yes |
| `LOGO_PROVIDER_URL_TEMPLATE`| `Optional[str]` | `None` | No |

#### 6. `AIProviderConfig` (Amendment 8: Explicit Model in Prod, Stale Check)
- Require an explicit model in production.
- `api/config.py` default in dev remains `openrouter/free`.
- Model deprecation check: Flag stale models (`gemini-1.5-*`, `:free` tiers) with warnings.

---

## 5. SSRF Constants & Invariants (`api/constants.py`) (Amendment 1)

Move the EXISTING blocklist from `api/jobs_engine/connectors/base.py` into `api/constants.py` unchanged:
- `ALLOWED_PORTS = {80, 443}`
- `ALLOWED_SCHEMES = {"http", "https"}`
- `MAX_REDIRECTS = 5`
- Complete `BLOCKED_IP_NETWORKS` list:
  - All IPv4 CIDRs: `0.0.0.0/8`, `10.0.0.0/8`, `100.64.0.0/10`, `127.0.0.0/8`, `169.254.0.0/16`, `172.16.0.0/12`, `192.0.0.0/24`, `192.0.2.0/24`, `192.88.99.0/24`, `192.168.0.0/16`, `198.18.0.0/15`, `198.51.100.0/24`, `203.0.113.0/24`, `224.0.0.0/4`, `240.0.0.0/4`, `255.255.255.255/32`.
  - All IPv6 CIDRs: `::/128`, `::1/128`, `::ffff:0:0/96`, `64:ff9b::/96`, `100::/64`, `2001::/23`, `2001:db8::/32`, `2002::/16`, `fc00::/7`, `fe80::/10`, `ff00::/8`.
- Blocked hostnames list: `localhost`, `127.0.0.1`, `0.0.0.0`, `::1`, `metadata.google.internal`, `.local`, `.internal`, `.arpa`, `.localhost`.
- **Anti-Regression Test:** Add `api/tests/test_ssrf_constants.py` that fails if ANY entry is removed from the blocklist.

---

## 6. ATS Domain Policy Module (`api/policy/ats.py`) (Amendment 10)

Document the ACTUAL formula implemented in `api/layout_engine.py` (not the erroneous 20/25/25/15/15 claim):
- **Blend Weights:** `0.55 * writing_score + 0.45 * format_score`
- **Format Score:**
  - Contact details (total 30 pts): email (8), phone (8), location (8), links (6). Scaled to 100.
  - Section presence (total 70 pts): Experience (25), Education (15), Skills (15), Projects/Summary (15). Scaled to 100.
  - Format Score = `0.30 * contact_score + 0.70 * section_score`.
- **Writing Score:** Action verbs, quantifiable metrics, weak phrase penalties.
- Include policy version string `POLICY_VERSION = "2026.1"`.
- Add golden fixture unit tests verifying scores against expected outputs.

---

## 7. Extension Architecture (Amendment 5)

- Move from broad permissions to `optional_host_permissions` in MV3 `manifest.json`.
- Generic job board adapter content script registered dynamically via `chrome.scripting.registerContentScripts` only after the user grants the host.
- Single source of truth `extension/ats_hosts.json` defines supported ATS domains.
- Production manifest contains only the configured API origin and ATS hosts from `ats_hosts.json`, strictly excluding `localhost` and `127.0.0.1`.

---

## 8. Database Migrations & Secret Rotation (Amendments 9 & 11)

### 8.1 Alembic Baseline Setup (Amendment 9)
- Initialize Alembic environment for SQLAlchemy models.
- Generate baseline migration from current models.
- Run `alembic check` to prove an empty autogenerate diff.
- Run `alembic stamp head` to mark the baseline without dropping existing data.
- Enforce `render_as_batch=True` for SQLite compatibility.

### 8.2 Secret Key Rotation Utility (Amendment 11)
- Provide `scripts/rotate_secret_key.py` to re-encrypt stored user credentials in `managed_credentials` when `SECRET_KEY` / `CREDENTIAL_ENCRYPTION_KEY` is rotated.
- Supports `--dry-run` and `--apply` flags with transaction safety.

---

## 9. Implementation Roadmap & Commit Sequence

```mermaid
flowchart TD
    PreStep["PRE-STEP: Verify Test DB Isolation Guard"] --> Step1["STEP 1: Security Fixes, Revoker, Git History Check & Tests"]
    Step1 --> Step2["STEP 2: Config Layer, init_env & Secret Rotation Script"]
    Step2 --> Step3["STEP 3: Invariants, SSRF Blocklist & policy/ats.py"]
    Step3 --> Step4["STEP 4: Remove Fabricated Values & Fix Empty States"]
    Step4 --> Step5["STEP 5: Alembic Baseline Setup & Batch Mode"]
    Step5 --> Step6["STEP 6: Extension & Web Config Integration"]
    Step6 --> Step7["STEP 7: Full Test Suite, Final Scanner & Audit Report"]
```

Each step will be committed cleanly to git upon completion.
