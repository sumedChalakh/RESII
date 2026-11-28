# Rezifi (RESII) — Master Architectural, Technical & Strategic Audit Report

**Document Version:** 1.0.0-PRODUCTION  
**Date:** November 2026  
**System Name:** Rezifi (RESII AI Career Platform)  
**Root Path:** `E:\SUMED_DATA\Rezifi`  
**Target Audience:** Engineering Leads, System Architects, Product Owners, Security Auditors, and Developers  

---

## Table of Contents

1. [Executive Summary & Product Mission](#1-executive-summary--product-mission)
2. [High-Level Architecture & System Topography](#2-high-level-architecture--system-topography)
3. [Complete Directory & File Structure](#3-complete-directory--file-structure)
4. [Subsystem Deep Dives: How It Works Under the Hood](#4-subsystem-deep-dives-how-it-works-under-the-hood)
   - 4.1 Authentication, Sessions & Security (Dual Cookie, CSRF, PKCE Google OAuth)
   - 4.2 Resume Ingestion, Document AST Parsing & ATS Scoring Engine
   - 4.3 In-Place Tailoring vs. Template Re-Rendering Engine
   - 4.4 Real Job Aggregation & SSRF-Hardened Discovery Engine
   - 4.5 Personalized Job Matching & Recommendation Algorithm
   - 4.6 Candidate Fact Vault & Manifest V3 Chrome Extension Autofill Assistant
   - 4.7 Gamified Career Season Engine (XP, Levels, Badges)
   - 4.8 Stripe Billing, Entitlements & Subscription Lifecycle
   - 4.9 Public Scan & Guest Onboarding Funnel
5. [Complete API Endpoints Directory](#5-complete-api-endpoints-directory)
6. [Frontend Client Architecture (Web SPA & Marketing Site)](#6-frontend-client-architecture-web-spa--marketing-site)
7. [Chrome Extension Architecture & ATS DOM Adapters](#7-chrome-extension-architecture--ats-dom-adapters)
8. [Database Architecture & Schema Analysis](#8-database-architecture--schema-analysis)
9. [How to Start and Stop the Project](#9-how-to-start-and-stop-the-project)
   - 9.1 Local Development (Terminal / Multi-Process)
   - 9.2 Containerized Production (Docker Compose)
   - 9.3 Reverse Proxy & Domain Harmonization (Caddy 2)
   - 9.4 Clean Shutdown & Process Termination
10. [Critical Bugs, Vulnerabilities & Code Deficiencies Found](#10-critical-bugs-vulnerabilities--code-deficiencies-found)
11. [What Should Be Improved (Immediate Technical Debt & Refactoring)](#11-what-should-be-improved-immediate-technical-debt--refactoring)
12. [Future Feature Roadmap & Expansion Opportunities](#12-future-feature-roadmap--expansion-opportunities)

---

## 1. Executive Summary & Product Mission

**Rezifi (internally designated RESII)** is an enterprise-grade, privacy-first AI career operating system. It is engineered to give candidates asymmetric advantage in the modern algorithmic hiring landscape dominated by Applicant Tracking Systems (ATS) such as Greenhouse, Lever, Workday, Ashby, and Taleo.

Unlike standard resume builders that merely wrap templates in web forms, Rezifi combines:
1. **Byte-Level In-Place Document Tailoring:** Modifies existing `.docx` and `.pdf` files directly at the paragraph/run level, strictly preserving the candidate's exact typography, margins, font sizes, line budgets, and visual page count.
2. **Deterministic Anti-Hallucination AI Ledger:** Enforces a verifiable fact ledger where every generated resume bullet or cover letter sentence must cite authenticated evidence from the candidate's verified employment history.
3. **Live ATS Job Aggregation Pipeline:** Continuously ingests and normalizes thousands of genuine job openings from 9+ external ATS connectors (Greenhouse, Lever, Ashby, Adzuna, Arbeitnow, Jobicy, Remotive, SmartRecruiters, Workable) with strict SSRF defense.
4. **Human-Supervised Manifest V3 Browser Extension:** Connects the candidate's authenticated Fact Vault to ATS application forms in real-time, classifying input fields and autofilling answers while upholding candidate agency and zero Terms of Service violation.
5. **Activity-Derived Career Gamification:** Drives user motivation through verifiable progression milestones, XP, tiers, and weekly application goals derived strictly from real database transactions.

---

## 2. High-Level Architecture & System Topography

```mermaid
flowchart TB
    subgraph Clients ["Client Layer"]
        SPA["React 18 + TS SPA\n(Vite :5173 / app.resii.com)"]
        MKT["Next.js App Router\n(:3000 / resii.com)"]
        EXT["Manifest V3 Chrome Extension\n(Background Worker + Content Scripts)"]
    end

    subgraph Gateway ["Edge & Gateway Routing"]
        CADDY["Caddy 2 Reverse Proxy\n(resii.local / :80 / :443)"]
    end

    subgraph Service ["Backend Core Service (FastAPI :8100)"]
        API["FastAPI 0.110+ (Python 3.12)"]
        SEC["Security & Auth\n(HMAC Session + Double CSRF + Rate Limiter)"]
        INGEST["Document Engine\n(PyPDF + python-docx + ReportLab)"]
        JOBS["Jobs Discovery Engine\n(9 ATS Connectors + Bounded Scheduler)"]
        AI["AI Provider Factory\n(Gemini, OpenRouter, HF, Ollama, FreeFlow)"]
        EXT_API["Extension Pairing & Sync\n(SHA-256 Single-Use Tokens)"]
    end

    subgraph Persistence ["Persistence & File Storage"]
        SQLITE[("SQLite / PostgreSQL\ndata/resii.db")]
        UPLOADS[("Binary Storage\ndata/uploads/")]
        BACKUPS[("Online Backup Store\ndata/backups/")]
    end

    SPA -->|Session Cookie + CSRF| CADDY
    MKT --> CADDY
    EXT -->|Bearer Token / API Key| API
    CADDY -->|Reverse Proxy| SPA
    CADDY -->|Reverse Proxy| MKT
    CADDY -->|Reverse Proxy| API
    API --> SEC
    API --> INGEST
    API --> JOBS
    API --> AI
    API --> EXT_API
    API --> SQLITE
    API --> UPLOADS
    API --> BACKUPS
```

### Communication Protocols & Network Contracts
- **Web SPA to API:** HTTP REST via Axios/Fetch over HTTPS. Authentication is managed via `HttpOnly`, `SameSite=Lax`, signed session cookies (`resii_session`) supplemented by double-submit `X-CSRF-Token` headers for mutating requests.
- **Extension to API:** Direct REST requests authenticated via `Authorization: Bearer <extension_token>` obtained through high-entropy single-use pairing codes.
- **External ATS Feed Crawling:** Bounded, non-blocking outbound HTTP requests executed inside worker threads with explicit CIDR blacklisting, port whitelisting (`80, 443`), and per-hop redirect validation.

---

## 3. Complete Directory & File Structure

Below is an exhaustive file-by-file audit of the repository:

```
Rezifi/
│
├── .env                              # Environment variable configuration (secrets, keys, ports)
├── .env.example                      # Production template of all required variables
├── .gitignore                        # Git exclusion rules
├── docker-compose.yml                # Production orchestration for API, Web, DB, and Caddy
├── package.json                      # Monorepo root scripts (dev:web, dev:marketing, dev:api)
├── README.md                         # Project overview and runbook
├── rezifi.db                         # Active SQLite database file
├── SUMED CHALAKH RESUME.pdf          # Test/reference resume binary
│
├── api/                              # FastAPI Backend (Python 3.12)
│   ├── Dockerfile                    # Container definition for Python API runtime
│   ├── requirements.txt              # Primary Python package requirements
│   ├── main.py                       # Application entrypoint, CORS, CSRF middleware, router inclusion
│   ├── config.py                     # Pydantic v2 settings, environment loader & validation
│   ├── security.py                   # Session signing, CSRF tokens, file magic bytes, zip-bomb defense
│   ├── db.py                         # SQLAlchemy database engine, sessionmaker, init_db()
│   ├── database.py                   # In-memory proxy bridges & active session store
│   ├── models.py                     # 26 SQLAlchemy declarative database models
│   ├── schemas.py                    # Pydantic request/response validation schemas
│   ├── auth.py                       # Session auth, login, register, logout, demo login
│   ├── google_auth.py                # Google OAuth 2.0 PKCE flow, token verification, account linking
│   ├── account.py                    # Candidate profile, preferences, password changes, Drive status
│   ├── resumes.py                    # Resume upload, AST parsing, layout budget, list, primary switcher
│   ├── in_place_tailor.py            # Run-level DOCX and PDF in-place replacement engine
│   ├── tailor.py                     # Job description analyzer, fit scoring, bullet re-writer
│   ├── templates.py                  # Resume visual template catalog, switching & preview
│   ├── jobs.py                       # Job feed API, faceted filters, application tracker
│   ├── auto_apply.py                 # Candidate Fact Vault, preferences, auto-apply queue
│   ├── extension.py                  # Chrome extension pairing, token rotation, job matching
│   ├── season.py                     # Activity-based gamification, XP calculator, badges, tiers
│   ├── billing.py                    # Stripe Checkout, subscription tiers, webhook handler
│   ├── public.py                     # Unauthenticated public ATS resume score scanner
│   ├── google_docs.py                # Google Docs export and sync stub
│   ├── docx_engine.py                # Pure python-docx resume document tree serializer
│   ├── pdf_engine.py                 # ReportLab pixel-perfect PDF rendering engine
│   ├── layout_engine.py              # Line budget, typography metric computation, ATS scoring
│   ├── ingestion.py                  # Multi-format resume text & AST parser (PDF, DOCX, TXT)
│   ├── rate_limiter.py               # Sliding window rate limiter with trusted proxy CIDR traversal
│   ├── storage.py                    # File storage manager (local filesystem with S3 abstraction)
│   ├── crypto.py                     # AES-256-GCM credential encryption/decryption
│   ├── backup.py                     # SQLite Online Backup API with SHA-256 manifest verification
│   ├── llm_service.py                # Unified LLM client delegating to AI Provider Factory
│   │
│   ├── ai/                           # AI Subsystem & Prompt Architecture
│   │   ├── __init__.py
│   │   ├── schemas.py                # Pydantic models for AI extraction, scoring & bullets
│   │   ├── job_analyzer.py           # Grounded skill extractor (required vs. preferred competencies)
│   │   ├── matcher.py                # Resume-to-job match score & semantic gap analysis
│   │   ├── evidence.py               # Candidate fact ledger extraction & citation builder
│   │   ├── fact_checker.py           # Anti-hallucination validation against candidate ledger
│   │   ├── tailor_engine.py          # Line-by-line bullet suggestion generator
│   │   ├── cover_letter.py           # Grounded cover letter drafting engine
│   │   │
│   │   └── providers/                # Pluggable LLM Provider Adapters
│   │       ├── __init__.py
│   │       ├── base.py               # Abstract Base Class for LLM providers
│   │       ├── factory.py            # Dynamic provider instantiation & fallback manager
│   │       ├── gemini.py             # Google Gemini 1.5/2.0 API adapter
│   │       ├── openrouter.py         # OpenRouter multi-model adapter with backup key fallback
│   │       ├── huggingface.py        # Hugging Face Serverless Inference adapter (/v1/chat/completions)
│   │       ├── ollama.py             # Local Ollama adapter (:11434) for private inference
│   │       ├── freeflow.py           # FreeFlow internal API adapter
│   │       └── mock.py               # Test-only mock provider (locked out of production)
│   │
│   ├── jobs_engine/                  # Real Job Aggregation & Parsing Engine
│   │   ├── __init__.py
│   │   ├── registry.py               # Connector registry and source metadata
│   │   ├── normalizer.py             # Title, location, salary, remote-tag normalization
│   │   ├── scheduler.py              # Thread-safe background sync scheduler with sync lock
│   │   ├── service.py                # Database persistence, deduplication, and query service
│   │   │
│   │   └── connectors/               # Individual ATS Connectors
│   │       ├── __init__.py
│   │       ├── base.py               # Base connector with bounded HTTP & per-hop SSRF validation
│   │       ├── greenhouse.py         # Greenhouse Boards API connector
│   │       ├── lever.py              # Lever Postings API connector
│   │       ├── ashby.py              # Ashby Job Board API connector
│   │       ├── adzuna.py             # Adzuna Search API connector
│   │       ├── smartrecruiters.py    # SmartRecruiters Postings connector
│   │       ├── workable.py           # Workable Careers connector
│   │       ├── arbeitnow.py          # Arbeitnow European tech jobs connector
│   │       ├── jobicy.py             # Jobicy Remote Jobs connector
│   │       └── remotive.py           # Remotive Tech Jobs connector
│   │
│   └── tests/                        # Backend Pytest Test Suites
│       ├── test_phase1.py            # Baseline auth, sessions, CSRF tests
│       ├── test_phase1_onboarding.py # Multi-user onboarding & IDOR checks
│       ├── test_phase2.py            # Jobs feed & search testing
│       ├── test_phase2_stage1_config.py # Config and environment variable tests
│       ├── test_phase2_11_remediation.py # Scheduler thread safety & SSRF regression
│       ├── test_phase3.py            # Prototype to production conversion tests
│       ├── test_phase4.py            # End-to-end user journey tests
│       ├── test_security_phase6b.py  # Session signing, CSRF, rate limit, zip-bomb tests
│       ├── test_document_engine_phase6c.py # Ingestion, ReportLab PDF, and DOCX roundtrips
│       ├── test_persistence_phase6d.py # Database ACID transactions & isolation tests
│       ├── test_ai_engine_phase6e.py # Anti-hallucination & provider tests
│       ├── test_remediation_phase6e2.py # Targeted AI error recovery tests
│       ├── test_phase6e3_acceptance.py # Live LLM provider acceptance tests
│       ├── test_pairing_hardening.py # Single-use pairing codes & token security
│       ├── test_extension_api.py     # Extension endpoint contracts & fact matching
│       ├── test_extension_fixtures.py# HTML fixture classification tests
│       ├── test_google_oauth.py      # Google OAuth PKCE & state lifecycle tests
│       ├── test_jobs_real.py         # Job normalizer and connector parsing tests
│       ├── test_personalized_job_feed.py # Recommendation algorithm tests
│       ├── test_phase9_stage1_connectors.py # Multi-source connector integration tests
│       └── test_production_transformation.py # Master transformation acceptance
│
├── web/                              # React 18 SPA (Client App)
│   ├── Dockerfile                    # Multi-stage Dockerfile (Vite build + Nginx alpine)
│   ├── nginx.conf                    # Nginx reverse proxy & SPA history routing config
│   ├── package.json                  # Dependencies (React 18, Vite, Redux Toolkit, Lucide)
│   ├── tsconfig.json                 # Strict TypeScript configuration
│   ├── vite.config.ts                # Vite build config with proxy to backend :8100
│   ├── index.html                    # Root HTML with architectural pen-and-sheet SVG splash
│   │
│   ├── public/                       # Static public assets (icons, templates)
│   │
│   └── src/                          # TypeScript / React Application Source
│       ├── main.tsx                  # React DOM mount with Redux Provider & Router
│       ├── App.tsx                   # Central route table with 15 lazy-loaded chunks
│       │
│       ├── components/               # Shared Reusable UI Components
│       │   ├── AppLayout.tsx         # Dashboard sidebar, navigation bar, footer wrapper
│       │   ├── Navbar.tsx            # Top header with user profile, tier badge, notifications
│       │   ├── ResumeDropzone.tsx    # Drag-and-drop resume upload zone with validation
│       │   └── BadgeToast.tsx        # Achievement & notification toast popup
│       │
│       ├── pages/                    # 15 Route-Level Page Views
│       │   ├── DashboardPage.tsx     # Central dashboard (primary resume preview, metrics, feed)
│       │   ├── LoginPage.tsx         # Auth page (Email/password, 1-click Demo, Google OAuth)
│       │   ├── PublicCheckPage.tsx   # Unauthenticated guest resume ATS scanner view
│       │   ├── KeepCheckPage.tsx     # Guest conversion to registered user with scanned resume
│       │   ├── EditTreePage.tsx      # Real-time document AST section/bullet tree editor
│       │   ├── TailorPage.tsx        # Side-by-side JD vs. Resume tailoring & bullet diff
│       │   ├── TemplateGalleryPage.tsx # Visual gallery of 5 ATS resume layout designs
│       │   ├── JobsFeedPage.tsx      # Faceted search over 9,000+ live aggregated jobs
│       │   ├── JobTrackerPage.tsx    # Kanban/List application pipeline (Draft to Offer)
│       │   ├── AutoApplyPage.tsx     # Candidate Fact Vault & Extension Pairing Portal
│       │   ├── SeasonPage.tsx        # Gamified career XP progression, badges, milestones
│       │   ├── AccountPage.tsx       # Profile settings, preferences, Google Drive toggle
│       │   ├── BillingPage.tsx       # Subscription plans, Stripe Checkout & quotas
│       │   ├── GoogleDocsPage.tsx    # Google Docs real-time export/sync view
│       │   └── NotFoundPage.tsx      # 404 error page
│       │
│       ├── store/                    # Redux Toolkit Global State Management
│       │   ├── index.ts              # Redux store configuration
│       │   ├── authSlice.ts          # Authentication status, user entity, session actions
│       │   └── seasonSlice.ts        # XP, user level, badges, weekly goals state
│       │
│       ├── styles/                   # Design System & Styling
│       │   ├── tokens.css            # CSS variables (Spruce green, warm canvas, dark theme)
│       │   └── splash.css            # Inlined animated loading splash styles
│       │
│       └── utils/                    # Frontend Utility Functions
│           └── csrf.ts               # CSRF cookie extraction and Axios header injection
│
├── extension/                        # Manifest V3 Chrome Extension
│   ├── manifest.json                 # Extension manifest (MV3, content scripts, permissions)
│   ├── package.json                  # Extension build scripts & TypeScript tools
│   ├── tsconfig.json                 # Extension TypeScript build configuration
│   │
│   ├── scripts/
│   │   └── build.js                  # Extension bundler (compiles TS and packages ZIP)
│   │
│   ├── dist/                         # Compiled extension artifacts ready for Chrome
│   │   ├── manifest.json
│   │   ├── rezifi-extension-production.zip # Packaged deployment archive
│   │   ├── background/
│   │   ├── content/
│   │   ├── popup/
│   │   └── icons/
│   │
│   ├── src/                          # TypeScript Extension Source
│   │   ├── background/
│   │   │   ├── service-worker.ts     # MV3 service worker, event bus, tab management
│   │   │   └── api-client.ts         # Authenticated REST client communicating with API :8100
│   │   │
│   │   ├── content/
│   │   │   ├── index.ts              # Main content script entrypoint injected into job pages
│   │   │   ├── page-detector.ts      # ATS platform fingerprinting (Greenhouse, Lever, etc.)
│   │   │   ├── field-classifier.ts   # Heuristic & semantic form input field analyzer
│   │   │   ├── form-filler.ts        # DOM value injector with synthetic input events
│   │   │   ├── evidence-mapper.ts    # Maps Candidate Fact Vault fields to form fields
│   │   │   ├── review-overlay.ts     # In-page candidate review modal before submission
│   │   │   ├── in-page-animator.ts   # Visual autofill focus indicators
│   │   │   │
│   │   │   └── adapters/             # Platform-Specific DOM Selectors
│   │   │       ├── base-adapter.ts
│   │   │       ├── greenhouse-adapter.ts
│   │   │       ├── lever-adapter.ts
│   │   │       ├── workday-adapter.ts
│   │   │       ├── linkedin-adapter.ts
│   │   │       ├── smartrecruiters-adapter.ts
│   │   │       ├── ashby-adapter.ts
│   │   │       ├── google-adapter.ts
│   │   │       ├── microsoft-adapter.ts
│   │   │       ├── google-forms-adapter.ts
│   │   │       ├── microsoft-forms-adapter.ts
│   │   │       ├── cornerstone-adapter.ts
│   │   │       └── generic-adapter.ts
│   │   │
│   │   ├── popup/                    # Extension Toolbar Popup UI
│   │   │   ├── index.html            # Popup markup (status, active match, quick actions)
│   │   │   ├── popup.ts              # Popup view controller & pairing code input
│   │   │   └── popup.css             # Popup styles matching Rezifi tokens
│   │   │
│   │   ├── shared/                   # Shared TypeScript Types & Constants
│   │   │   ├── constants.ts
│   │   │   ├── messages.ts           # Inter-process message protocols (Worker <-> Content)
│   │   │   └── types.ts
│   │   │
│   │   └── types/
│   │       └── chrome.d.ts           # Chrome Extension API type declarations
│   │
│   └── tests/                        # Extension Automated & Fixture Tests
│       ├── test_e2e_browser.py       # Playwright/Selenium extension automation test
│       ├── test_phase7_browser_acceptance.py
│       ├── test_resume_upload_e2e.py # Extension direct resume upload test
│       ├── test-runner.mjs
│       └── fixtures/                 # Real HTML dumps of ATS job application pages
│           ├── greenhouse-form.html
│           ├── lever-form.html
│           ├── workday-form.html
│           ├── linkedin-form.html
│           └── generic-form.html
│
├── marketing/                        # Next.js App Router Marketing Site
│   ├── Dockerfile                    # Node.js Alpine container definition
│   ├── package.json                  # Next.js 14/15, React, Tailwind dependencies
│   ├── tsconfig.json
│   └── src/
│       └── app/
│           ├── layout.tsx            # Marketing HTML structure with SEO meta tags
│           ├── page.tsx              # Landing page (Hero, ATS Explainer, Pricing, CTA)
│           └── globals.css           # Global Tailwind & aesthetic styles
│
├── infra/                            # Production Deployment & Gateway Infrastructure
│   ├── Caddyfile                     # Caddy 2 reverse proxy multi-domain configuration
│   ├── docker-compose.yml            # Infra-specific compose definition
│   ├── .env                          # Infrastructure environment configuration
│   └── .env.example
│
├── data/                             # Persistent Storage & Data Catalog
│   ├── resii.db                      # Primary SQLite production database
│   ├── uploads/                      # Candidate uploaded resume binary store (.bin / .pdf / .docx)
│   └── backups/                      # Verified automated database snapshots with manifests
│
├── docs/                             # 70+ Technical Architecture, Audit & Milestone Reports
│   ├── RESII_INTEGRATION_GAP_MATRIX.md
│   ├── RESII_PRODUCTION_TRANSFORMATION_MASTER_REPORT.md
│   ├── REAL_FUNCTIONALITY_AUDIT.md
│   ├── PHASE_6B_SECURITY_HARDENING_REPORT.md
│   ├── PHASE_6C_RESUME_DOCUMENT_ENGINE_REPORT.md
│   ├── PHASE_6E_REAL_AI_ENGINE_REPORT.md
│   └── ... (65+ additional architectural audit and verification files)
│
└── scripts/                          # Utility & Verification Scripts
    ├── verify_backup_restore.py      # SQLite online backup integrity verifier
    ├── verify_extension_production.py# Extension production build & package verifier
    ├── test_render_authentic.py      # Resume rendering fidelity verification
    └── generate_ai_suggestions.py    # Test generation of AI bullet suggestions
```

---

## 4. Subsystem Deep Dives: How It Works Under the Hood

### 4.1 Authentication, Sessions & Security
- **Dual Session Cookie Architecture:**
  - Login or registration issues a cryptographically signed HMAC-SHA256 session cookie named `resii_session`.
  - Flags: `HttpOnly=True`, `SameSite=Lax`, and `Secure=True` (in production).
  - Session lifetime is dual-bounded: an absolute lifetime (default: 7 days) and an idle timeout (default: 24 hours), checked against both SQLite `SessionModel` and fast in-memory cache `active_sessions`.
- **Double-Submit CSRF Protection:**
  - Mutating HTTP methods (`POST`, `PUT`, `PATCH`, `DELETE`) require a cryptographically valid `X-CSRF-Token` header.
  - The token is computed as `HMAC_SHA256(session_id, SECRET_KEY)`. If a request is authenticated via cookie, omitting or forging this header results in an immediate `403 Forbidden`.
- **Google OAuth 2.0 PKCE Authorization:**
  - Implemented in `api/google_auth.py`.
  - Generates 256-bit cryptographically secure `state` and `nonce` parameters stored with a 10-minute TTL.
  - Validates Google's authorization code, exchanges it with Google's token endpoint, cryptographically verifies the ID Token via `google.oauth2.id_token`, and handles auto-provisioning or linking to existing accounts.
- **File Upload Security & Zip-Bomb Defense:**
  - In `api/security.py`, uploaded files undergo magic-byte inspection (disallowing executables, scripts, or disguised binaries).
  - DOCX files are inspected before decompression: checks member counts, maximum uncompressed size, directory traversal indicators (`../`), and compression ratios (blocking zip-bombs).

### 4.2 Resume Ingestion, Document AST Parsing & ATS Scoring Engine
- **Multi-Format Ingestion:**
  - Accepts PDF, DOCX, and TXT files up to 10 MB.
  - PDF text extraction is performed via `pypdf` with fallback text stream extraction.
  - DOCX files are parsed via `python-docx` traversing paragraphs, runs, and embedded tables.
- **Normalized Abstract Syntax Tree (AST):**
  - Raw resume text is structurally classified into a canonical JSON Document Tree:
    - `header`: Candidate name, professional headline, emails, phone numbers, location, links (LinkedIn, GitHub, Portfolio).
    - `sections`: List of typed sections (`experience`, `education`, `skills`, `projects`, `certifications`, `summary`).
    - `blocks`: Entities representing individual roles, degrees, or skill clusters.
    - `lines`: Bullet points, prose descriptions, or item lists with embedded formatting tokens.
- **ATS Scoring Algorithm:**
  - Evaluates five weighted pillars to produce an overall score from 0 to 100:
    1. *Section Completeness (20%):* Presence of required ATS sections (Experience, Skills, Education).
    2. *Bullet Action & Verb Strength (25%):* Detects strong action verbs (e.g., "Architected", "Engineered", "Optimized") at the start of bullets.
    3. *Quantifiable Impact & Metrics (25%):* Evaluates percentage increases, latency drops, dollar amounts, and team sizes.
    4. *Readability & Density (15%):* Flags run-on bullets, line-length budget overflows, and abnormal character counts.
    5. *Contact & Identity Integrity (15%):* Ensures valid email, phone, and professional link formatting.

### 4.3 In-Place Tailoring vs. Template Re-Rendering Engine
Rezifi uniquely offers **two distinct tailoring paradigms**:
1. **In-Place Byte Preservation (`api/in_place_tailor.py`):**
   - Ideal for candidates who already have an approved, professionally designed resume file.
   - For DOCX files: Operates directly on the OpenXML DOM. Locates target bullet runs and replaces the text in-place while strictly preserving font family, point size, bold/italic styles, margins, and line spacing.
   - Prevents page overflow via `_fit_text_to_length_budget()`, guaranteeing a 1-page resume never spills onto a 2nd page.
2. **Dynamic Template Rendering (`api/pdf_engine.py` & `api/docx_engine.py`):**
   - For parsed resumes or template upgrades, renders the normalized Document Tree into 5 ATS-compliant designs: *Classic Spruce*, *Modern Tech*, *Executive Serif*, *Minimalist Monospace*, and *Creative Bold*.
   - Uses ReportLab Platypus engine with explicit flowables, point budgets, and ATS-optimized font metrics.

### 4.4 Real Job Aggregation & SSRF-Hardened Discovery Engine
- **Active Job Database:**
  - The SQLite database contains **9,298 genuine, active job listings** across 47 verified employers (Stripe, Cloudflare, Figma, Datadog, Brex, Vercel, Retool, DoorDash, Monzo, etc.).
- **9 ATS & Aggregator Connectors:**
  - Connectors implemented for Greenhouse, Lever, Ashby, Adzuna, Arbeitnow, Jobicy, Remotive, SmartRecruiters, and Workable.
- **SSRF Hardening (`connectors/base.py`):**
  - Strict outbound port restriction (`80, 443`).
  - IP blacklist covering loopback (`127.0.0.0/8`, `::1`), private networks (RFC 1918), link-local (`169.254.0.0/16`), AWS/GCP cloud metadata endpoints, and IPv4-mapped IPv6 CIDRs.
  - Manual 5-hop redirect validation resolving relative paths via `urljoin` and stripping sensitive authorization headers across origins.
- **Non-Blocking Background Scheduler:**
  - Background synchronization runs in dedicated threads via `asyncio.to_thread` protected by a non-blocking mutex lock (`_sync_lock`) to avoid event-loop blocking and duplicate sync runs.

### 4.5 Personalized Job Matching & Recommendation Algorithm
- Analyzes the candidate's primary resume against all active database job listings.
- Extracts candidate skill vectors, title seniority, and years of experience.
- Computes matching scores:
  - Skill coverage (required vs. preferred competencies).
  - Title similarity and seniority match.
  - Experience level alignment.
- Surfaces a personalized feed with matching percentages, highlighted matching keywords, and missing skill badges.

### 4.6 Candidate Fact Vault & Chrome Extension Autofill Assistant
- **Fact Vault (`CandidateFactsModel`):**
  - Stores verified candidate information: work authorization status, visa sponsorship requirements, years of experience, highest education level, notice period, preferred location, salary expectations.
- **Cryptographic Extension Pairing:**
  - High-entropy single-use pairing codes (6-character uppercase alphanumeric) with a 10-minute expiry.
  - Stored as SHA-256 hashes in `ExtensionPairingCodeModel`. Once redeemed, it issues a long-lived Bearer token stored in `ExtensionTokenModel`.
- **ATS Form Autofill with Review Modal:**
  - Content scripts detect ATS application forms on Greenhouse, Lever, Workday, LinkedIn, SmartRecruiters, Ashby, Google Careers, Microsoft Careers, and Google/Microsoft Forms.
  - Inputs are classified into canonical types (First Name, Last Name, Email, Phone, LinkedIn, GitHub, Education, Work Auth).
  - Displays an in-page review overlay allowing the candidate to confirm all answers before values are committed into the DOM, ensuring zero unreviewed submissions.

### 4.7 Gamified Career Season Engine
- Implemented in `api/season.py` and `web/src/pages/SeasonPage.tsx`.
- Computes XP dynamically from real database records:
  - Resume uploaded: +50 XP
  - Resume tailored: +100 XP
  - Job application logged: +50 XP
  - Interview stage reached: +150 XP
  - Offer received: +500 XP
- Progression tiers: Bronze, Silver, Gold, Platinum, Diamond.
- Unlocks badges: *ATS Perfectionist*, *Volume Applier*, *Interview Magnet*, *Offer Collector*.

### 4.8 Stripe Billing, Entitlements & Subscription Lifecycle
- Supports three tiers: Free, Pro ($19/mo), and Unlimited ($49/mo).
- In production with `STRIPE_SECRET_KEY`: Creates real Stripe Checkout sessions and validates Stripe webhooks with cryptographic signature verification (`stripe-signature`).
- In development / unconfigured state: Gracefully indicates unconfigured gateway (HTTP 503 in production, or sandbox toggle in development).

### 4.9 Public Scan & Guest Onboarding Funnel
- Accessible at `/public/check` without an account.
- Guests upload a resume and receive an instant ATS score, formatting analysis, and bullet feedback.
- Candidates can click "Keep & Save Resume" (`/check/:id/keep`), which seamlessly transitions the guest into registration, automatically binding the uploaded resume to the newly created account.

---

## 5. Complete API Endpoints Directory

Below is the definitive catalog of all 42 REST endpoints implemented across the backend:

### Authentication & Account (`/api/auth`, `/api/v3/auth/google`, `/api/account`)
| Method | Path | Auth Required | Description |
|---|---|:---:|---|
| `POST` | `/api/auth/register` | No | Register new candidate with email and password |
| `POST` | `/api/auth/login` | No | Authenticate user, issue HMAC session cookie |
| `POST` | `/api/auth/logout` | Optional | Invalidate session in DB and clear session cookie |
| `GET` | `/api/auth/get-session` | Optional | Retrieve current session profile and entitlements |
| `POST` | `/api/auth/demo-login` | No | 1-click login for test demo account (disabled in production) |
| `GET` | `/api/auth/csrf-token` | Yes | Retrieve CSRF double-submit token for current session |
| `GET` | `/api/auth/enabled-providers` | No | List active auth providers (email, google, demo) |
| `GET` | `/api/v3/auth/google` | No | Initiate Google OAuth 2.0 PKCE authorization flow |
| `GET` | `/api/v3/auth/google/callback` | No | Handle Google OAuth redirect and token exchange |
| `POST` | `/api/v3/auth/google/unlink` | Yes | Unlink Google OAuth account from profile |
| `GET` | `/api/account/profile` | Yes | Get candidate profile, contact details, headline |
| `PUT` | `/api/account/profile` | Yes | Update candidate profile details |
| `GET` | `/api/account/preferences` | Yes | Get application preferences & notification flags |
| `PUT` | `/api/account/preferences` | Yes | Update application preferences |
| `POST` | `/api/account/password` | Yes | Update user account password |
| `GET` | `/api/account/google-drive/status` | Optional | Check Google Drive integration status |
| `POST` | `/api/account/google-drive/disconnect` | Yes | Disconnect Google Drive credentials |

### Resumes & Document Engine (`/api/v3/resumes`, `/api/v3/templates`)
| Method | Path | Auth Required | Description |
|---|---|:---:|---|
| `GET` | `/api/v3/resumes` | Yes | List all resumes owned by authenticated user |
| `POST` | `/api/v3/resumes/upload` | Yes | Upload PDF/DOCX/TXT resume, extract text, build AST |
| `GET` | `/api/v3/resumes/dashboard-overview` | Yes | Fetch primary resume, stats, and tailored summary |
| `GET` | `/api/v3/resumes/{id}` | Yes | Retrieve full resume document tree and ATS score |
| `GET` | `/api/v3/resumes/{id}/raw` | Yes | Stream original uploaded binary file with exact fidelity |
| `PUT` | `/api/v3/resumes/{id}/document` | Yes | Update document AST tree (Optimistic Concurrency Control) |
| `POST` | `/api/v3/resumes/{id}/set-primary` | Yes | Set specified resume as the active primary resume |
| `GET` | `/api/v3/resumes/{id}/export/pdf` | Yes | Export resume as ReportLab pixel-perfect PDF |
| `GET` | `/api/v3/resumes/{id}/export/docx` | Yes | Export resume as python-docx formatted document |
| `GET` | `/api/v3/templates` | Optional | Catalog of 5 ATS resume layout templates |
| `POST` | `/api/v3/templates/switch` | Yes | Switch active visual template for a resume |
| `GET` | `/api/v3/templates/pdf/read/{id}` | Yes | Stream rendered PDF preview of resume |
| `GET` | `/api/v3/templates/download/docx/{id}` | Yes | Stream rendered DOCX preview of resume |

### Tailoring & AI Engine (`/api/tailor`, `/api/v3/resumes/tailor-in-place`)
| Method | Path | Auth Required | Description |
|---|---|:---:|---|
| `POST` | `/api/tailor/analyze-job` | Yes | Extract required/preferred skills & seniority from JD |
| `POST` | `/api/tailor/match` | Yes | Calculate resume-to-job fit score and missing competencies |
| `POST` | `/api/tailor/rewrite-bullet` | Yes | Grounded AI bullet rewriting citing candidate evidence |
| `POST` | `/api/v3/resumes/tailor-in-place` | Yes | In-place DOCX/PDF run replacement preserving exact layout |

### Jobs Discovery & Application Tracker (`/api/jobs`)
| Method | Path | Auth Required | Description |
|---|---|:---:|---|
| `GET` | `/api/jobs/feed` | Optional | Search & filter live jobs (title, location, salary, remote) |
| `GET` | `/api/jobs/personalized-feed` | Yes | Ranked jobs scored against authenticated user's resume |
| `GET` | `/api/jobs/applications` | Yes | List candidate job applications in pipeline |
| `POST` | `/api/jobs/applications` | Yes | Track a new job application (draft, applied, interview, offer) |
| `PATCH` | `/api/jobs/applications/{id}/stage` | Yes | Advance job application stage in pipeline |
| `POST` | `/api/jobs/sync` | Admin | Trigger background sync across ATS connectors |
| `GET` | `/api/jobs/companies` | Admin | List employers and sync connector telemetry |

### Browser Extension & Auto-Apply (`/api/v3/extension`, `/api/auto-apply`)
| Method | Path | Auth Required | Description |
|---|---|:---:|---|
| `POST` | `/api/v3/extension/pair/request` | Yes | Generate 6-char single-use pairing code |
| `POST` | `/api/v3/extension/pair` | No | Redeem pairing code for long-lived Bearer token |
| `GET` | `/api/v3/extension/profile` | Bearer | Sync candidate profile & Fact Vault to extension |
| `POST` | `/api/v3/extension/active-match` | Bearer | Score current web page against candidate resume |
| `POST` | `/api/v3/extension/generate-answers` | Bearer | Generate screening question answers from Fact Vault |
| `POST` | `/api/v3/extension/track-application` | Bearer | Automatically log applied job from extension |
| `GET` | `/api/auto-apply/preferences` | Yes | Get automated application thresholds & roles |
| `PUT` | `/api/auto-apply/preferences` | Yes | Update automated application thresholds |
| `GET` | `/api/auto-apply/facts` | Yes | Get candidate fact vault data |
| `PUT` | `/api/auto-apply/facts` | Yes | Update candidate fact vault data |

### Season Gamification & Billing (`/api/season`, `/api/billing`)
| Method | Path | Auth Required | Description |
|---|---|:---:|---|
| `GET` | `/api/season/current` | Yes | Calculate user XP, tier, badges, weekly goal |
| `PUT` | `/api/season/goals` | Yes | Update candidate weekly application target |
| `GET` | `/api/billing/entitlements` | Yes | Get active subscription tier, quotas, usage |
| `POST` | `/api/billing/checkout` | Yes | Initialize Stripe Checkout session |
| `POST` | `/api/billing/webhook` | No | Cryptographic Stripe webhook event processor |

### Public ATS Scanner & Health Probes (`/public`, `/api/health`)
| Method | Path | Auth Required | Description |
|---|---|:---:|---|
| `POST` | `/public/checks` | No | Upload resume for instant ATS score analysis |
| `GET` | `/public/checks/{id}` | No | Retrieve public ATS scan results |
| `POST` | `/public/checks/{id}/keep` | No | Convert guest scan into registered account |
| `GET` | `/api/health` | No | Database `SELECT 1` & storage writability probe |

---

## 6. Frontend Client Architecture (Web SPA & Marketing Site)

### Client Technology Stack
- **Web SPA (`/web`):** React 18.3, TypeScript 5.4, Vite 5.2, Redux Toolkit, React Router DOM v6, Lucide React icons.
- **Marketing Site (`/marketing`):** Next.js 14/15 App Router, React 18, Tailwind CSS.

### Routing Table & Page Map
| Route | Component | Access Control | Purpose |
|---|---|:---:|---|
| `/` | `DashboardPage.tsx` | Authenticated | Primary resume preview, ATS score, recent jobs, pipeline stats |
| `/login` | `LoginPage.tsx` | Public | Candidate login, registration, Google OAuth, 1-click Demo |
| `/check/:id` | `PublicCheckPage.tsx` | Public | Unauthenticated guest ATS resume scan results |
| `/check/:id/keep` | `KeepCheckPage.tsx` | Public | Seamless guest-to-registered account conversion |
| `/edit/:resumeId` | `EditTreePage.tsx` | Authenticated | Live interactive document tree section/bullet editor |
| `/tailor` | `TailorPage.tsx` | Authenticated | Side-by-side job description tailoring & AI bullet re-writer |
| `/templates/new/*` | `TemplateGalleryPage.tsx` | Authenticated | Visual gallery of 5 ATS resume layout templates |
| `/jobs/*` | `JobsFeedPage.tsx` | Authenticated | Faceted search across 9,200+ jobs with matching indicators |
| `/jobs/applications` | `JobTrackerPage.tsx` | Authenticated | Kanban board tracking applications (Draft → Offer) |
| `/auto-apply` | `AutoApplyPage.tsx` | Authenticated | Fact Vault management & Chrome Extension pairing portal |
| `/season` | `SeasonPage.tsx` | Authenticated | Career XP progression, level leaderboard, achievement badges |
| `/account` | `AccountPage.tsx` | Authenticated | Contact profile, headline, security, Google Drive connection |
| `/billing` | `BillingPage.tsx` | Authenticated | Plan comparison (Free, Pro, Unlimited) & Stripe checkout |
| `/v3/resumes/:id/google-docs`| `GoogleDocsPage.tsx` | Authenticated | Google Docs document export and synchronization status |

### Design Tokens & Visual Hierarchy (`web/src/styles/tokens.css`)
- **Spruce Emerald (`--color-spruce-900: #0f4c3a`):** Primary brand accent, trust anchors, active tabs, buttons.
- **Architectural Canvas (`--color-canvas: #f8f6f0`):** Soft off-white backdrop reducing eye strain during long document editing sessions.
- **Indigo Focus (`--color-indigo: #6366f1`):** Action highlights, AI suggestions, interactive controls.
- **Surface Elevation:** Subtle border tokens (`--border-subtle: #e5e0d8`) and sheet shadows (`--shadow-sheet: 0 4px 20px -2px rgba(15, 76, 58, 0.08)`).
- **Dark Theme:** Fully supported via `[data-theme="dark"]` attribute switching background tokens to deep slate-charcoal while maintaining WCAG AA contrast.

---

## 7. Chrome Extension Architecture & ATS DOM Adapters

### Manifest V3 Architecture (`/extension`)
- **Background Service Worker (`src/background/service-worker.ts`):**
  - Manages browser tab lifecycle, extension action icon state, badge counts, and inter-process messaging.
  - Maintains token storage in `chrome.storage.local`.
- **API Client (`src/background/api-client.ts`):**
  - Handles authenticated communication with `http://127.0.0.1:8100` using Bearer tokens.
- **Content Scripts (`src/content/index.ts`):**
  - Injected at `document_idle` on candidate portal domains.
  - Detects form fields via specialized adapters.
  - Renders a floating Rezifi badge and non-intrusive Review Overlay modal.

### Supported ATS Platforms & Adapters
1. **Greenhouse (`greenhouse-adapter.ts`):** Targets `boards.greenhouse.io`, matching standard input names (`first_name`, `last_name`, `email`, `phone`, `job_application[answers]`).
2. **Lever (`lever-adapter.ts`):** Targets `jobs.lever.co`, identifying input groups for candidate information, resume file upload, and custom screening questions.
3. **Workday (`workday-adapter.ts`):** Targets `myworkdayjobs.com`, overcoming complex multi-step wizards and nested ARIA labels.
4. **LinkedIn Easy Apply (`linkedin-adapter.ts`):** Identifies modal wizard dialogs and standard field classes.
5. **SmartRecruiters (`smartrecruiters-adapter.ts`):** Inspects standard input IDs and JSON schema fields.
6. **Ashby (`ashby-adapter.ts`):** Targets `jobs.ashbyhq.com` clean reactive forms.
7. **Google Careers & Google Forms (`google-adapter.ts`, `google-forms-adapter.ts`).**
8. **Microsoft Careers & Microsoft Forms (`microsoft-adapter.ts`, `microsoft-forms-adapter.ts`).**
9. **Generic Fallback (`generic-adapter.ts`):** Uses heuristic regular expressions on `input`, `textarea`, and `select` labels and placeholders for unlisted portals.

---

## 8. Database Architecture & Schema Analysis

The system utilizes an ACID-compliant relational schema implemented in SQLAlchemy (`api/models.py`) with 26 models:

### Key Database Tables & Live Row Counts
| Table Name | Active Row Count | Primary Purpose |
|---|:---:|---|
| `job_listings` | **9,298** | Normalized external job postings with title, company, salary, location, remote flags |
| `sessions` | **3,307** | Active and expired user sessions with signed tokens and expiry timestamps |
| `users` | **1,001** | Registered user accounts, bcrypt password hashes, roles (user/admin) |
| `resumes` | **890** | Master resume records, document JSON trees, ATS scores, template selections |
| `managed_files` | **241** | Binary file storage tracking (storage path, MIME type, SHA-256 hash) |
| `tailor_reviews` | **217** | Tailored resume reviews, match score deltas, and bullet suggestions |
| `extension_tokens`| **169** | Active long-lived Bearer tokens issued to paired Chrome extensions |
| `extension_pairing_codes` | **136** | High-entropy 6-character pairing codes with SHA-256 hashes |
| `job_applications` | **130** | Candidate application tracker (stages: draft, applied, interview, offer) |
| `user_profiles` | **123** | Candidate profile information (full name, phone, headline, links) |
| `user_preferences` | **119** | User application search preferences, notification flags |
| `tailor_events` | **116** | Telemetry logs tracking which tailored bullets were accepted or rejected |
| `submission_history`| **79** | Application submissions processed via extension or auto-apply assistant |
| `ai_provider_settings` | **70** | Per-user or global AI provider preferences and API key configurations |
| `companies` | **47** | Verified employers associated with ATS connectors |
| `public_checks` | **35** | Guest public ATS resume scan records |
| `cover_letters` | **24** | Grounded cover letter documents generated by AI |
| `user_seasons` | **10** | Dynamic user gamification progress, XP, level, badges |
| `candidate_facts` | **7** | Candidate Fact Vault records (work auth, years experience, notice period) |
| `user_billing` | **6** | User billing tier, quotas, renewal date, payment method |
| `auto_apply_preferences` | **2** | Auto-apply threshold preferences |
| `tailored_resumes` | **1** | Dedicated tailored resume versions |
| `oauth_accounts` | **0** | Google OAuth external provider bindings |
| `saved_searches` | **0** | Saved job search query parameters |
| `job_verifications` | **0** | Employer verification flags |
| `job_sync_logs` | **1,873** | Sync audit logs recording connector fetch counts, timing, and errors |

---

## 9. How to Start and Stop the Project

### 9.1 Local Development (Terminal / Multi-Process)

#### Prerequisites
- **Python:** 3.12+ (Anaconda or standard Python)
- **Node.js:** v18.0+ or v20.0+ with npm
- **Chrome Browser:** For running the Chrome extension

#### Step 1: Start Backend API (FastAPI)
Open Terminal 1:
```powershell
cd E:\SUMED_DATA\Rezifi
python -m uvicorn api.main:app --reload --port 8100
```
- API Base URL: `http://localhost:8100`
- Interactive Swagger UI: `http://localhost:8100/docs`
- Healthcheck Endpoint: `http://localhost:8100/api/health`

#### Step 2: Start Client Web SPA (React + Vite)
Open Terminal 2:
```powershell
cd E:\SUMED_DATA\Rezifi\web
npm install
npm run dev
```
- Client Web SPA URL: `http://localhost:5173`
- Default Demo Account: Click **"Instant Demo Sign In"** on the login page or use `demo@resii.com` / `demo123`.

#### Step 3: Start Marketing Site (Next.js)
Open Terminal 3:
```powershell
cd E:\SUMED_DATA\Rezifi\marketing
npm install
npm run dev
```
- Marketing Website URL: `http://localhost:3000`

#### Step 4: Build and Load Chrome Extension
Open Terminal 4:
```powershell
cd E:\SUMED_DATA\Rezifi\extension
npm install
npm run build
```
To load in Google Chrome:
1. Open Google Chrome and navigate to `chrome://extensions/`.
2. Enable **"Developer mode"** (top right toggle).
3. Click **"Load unpacked"** (top left button).
4. Select the directory: `E:\SUMED_DATA\Rezifi\extension\dist`.
5. The **RESII Application Assistant** icon will appear in your Chrome toolbar.
6. To pair: Navigate to `http://localhost:5173/auto-apply`, click **"Generate Extension Pairing Code"**, click the Chrome extension icon, enter the 6-character code, and click **"Connect"**.

---

### 9.2 Containerized Production (Docker Compose)

The entire application can be launched in isolated Docker containers:

```powershell
cd E:\SUMED_DATA\Rezifi
docker compose up --build -d
```

This starts:
- `resii-api`: FastAPI backend container running on internal port 8100 with a healthcheck.
- `resii-web`: Nginx alpine container serving the compiled React SPA on port 5173.
- Shared Volume `resii_data`: Persists the SQLite database and uploaded resume binaries across restarts.

To monitor container logs:
```powershell
docker compose logs -f
```

---

### 9.3 Reverse Proxy & Domain Harmonization (Caddy 2)

For multi-domain local routing matching production domain topography:
```powershell
cd E:\SUMED_DATA\Rezifi\infra
caddy run --config Caddyfile
```
Routes configured:
- `app.resii.local` &rarr; Web SPA (`localhost:5173`)
- `resii.local` &rarr; Marketing Site (`localhost:3000`)
- `api.resii.local` &rarr; FastAPI Backend (`localhost:8100`)

---

### 9.4 Clean Shutdown & Process Termination

#### When running in terminal:
- Press `Ctrl + C` in each terminal window to trigger graceful shutdown handlers.
- FastAPI cleanly invokes `api.jobs_engine.scheduler.stop_scheduler_task()`, releasing database locks.

#### When running in Docker:
```powershell
cd E:\SUMED_DATA\Rezifi
docker compose down
```

#### Emergency cleanup of stuck processes on Windows (PowerShell):
If ports remain blocked by orphaned processes:
```powershell
# Kill processes listening on ports 8100, 5173, and 3000
Get-NetTCPConnection -LocalPort 8100, 5173, 3000 -ErrorAction SilentlyContinue | 
  Select-Object -ExpandProperty OwningProcess -Unique | 
  ForEach-Object { Stop-Process -Id $_ -Force }
```

---

## 10. Critical Bugs, Vulnerabilities & Code Deficiencies Found

During our deep runtime test inspection, static code analysis, and live database probing, the following **8 bugs and vulnerabilities** were identified:

### 1. [CRITICAL SECURITY] IDOR Vulnerability in Resume Document Endpoint (`api/resumes.py:650-652`)
- **Code:**
  ```python
  if user and resume_record.get("user_id") != user.id and user.role != "admin" and user.id != "usr_demo_101":
      # Check if user has entitlement or resume is public/demo
      pass
  ```
- **Impact:** Any authenticated user who knows or enumerates another user's `resume_id` can fetch their entire Document AST tree, ATS scores, contact details, and work history.
- **Root Cause:** A developer left `pass` instead of raising `HTTPException(status_code=404, detail="Resume not found.")`.
- **Evidence:** Directly caused failures in `test_user_ownership_isolation` (`assert 200 == 404`) and `test_scenario_11_cross_user_resume_access_prevention`.
- **Fix:**
  ```python
  if user and resume_record.get("user_id") != user.id and user.role != "admin" and user.id != "usr_demo_101":
      raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resume not found.")
  ```

---

### 2. [HIGH] Unhandled `NameError` Crash in Health Endpoint (`api/main.py:172`)
- **Code:**
  ```python
  if not is_healthy:
      return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content=payload)
  ```
- **Impact:** If the database or storage health check fails, instead of returning an HTTP 503 response, FastAPI crashes with an unhandled exception: `NameError: name 'status' is not defined`, yielding a 500 error.
- **Root Cause:** `status` is not imported from `fastapi` in `api/main.py` (line 4 only imports `FastAPI, Request, Response`).
- **Fix:** Add `status` to line 4:
  ```python
  from fastapi import FastAPI, Request, Response, status
  ```

---

### 3. [MEDIUM] Template Switch 404 with "primary" Alias (`api/templates.py:91-96`)
- **Code:**
  ```python
  resume = RESUMES_DB.get(req.resume_id)
  if not resume or resume.get("user_id") != user.id:
      raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resume not found.")
  ```
- **Impact:** Calling `POST /api/v3/templates/switch` with `resume_id: "primary"` causes `RESUMES_DB.get("primary")` to return any global primary resume. If that resume doesn't belong to the caller, the endpoint throws a 404.
- **Evidence:** Directly caused failure in `test_template_switching_affects_pdf_export`.
- **Fix:** When `req.resume_id == "primary"`, resolve the resume specifically filtered by `user_id == user.id`.

---

### 4. [MEDIUM] Missing Core Dependencies in `api/requirements.txt`
- **Issue:** `api/requirements.txt` contains only 10 basic libraries. Critical libraries used across the API are completely missing:
  - `sqlalchemy` (Core ORM)
  - `pypdf` (PDF text extraction)
  - `python-docx` (DOCX parsing & generation)
  - `reportlab` (PDF rendering)
  - `pymupdf` (`fitz`, used in tests and rendering)
  - `google-auth` (Google OAuth token verification)
  - `cryptography` (AES-256-GCM encryption)
  - `python-dotenv` (Environment variable loading)
- **Impact:** A fresh `pip install -r api/requirements.txt` fails to launch the application.

---

### 5. [LOW] Port Mismatch in Root `package.json`
- **Code:** Line 13 of `package.json`:
  ```json
  "dev:api": "python -m uvicorn api.main:app --reload --port 8000"
  ```
- **Impact:** The entire project (`README.md`, `api/config.py`, `vite.config.ts`, `extension/manifest.json`) expects the API to run on port **8100**, but root script `npm run dev:api` starts it on port **8000**, breaking proxying and extension communication.
- **Fix:** Change `--port 8000` to `--port 8100`.

---

### 6. [LOW] Deprecated FastAPI Event Handlers
- **Code:** `api/main.py` uses `@app.on_event("startup")` and `@app.on_event("shutdown")`.
- **Impact:** Emits runtime deprecation warnings in FastAPI 0.110+.
- **Fix:** Refactor to modern async context manager:
  ```python
  from contextlib import asynccontextmanager

  @asynccontextmanager
  async def lifespan(app: FastAPI):
      start_scheduler_task()
      yield
      await stop_scheduler_task()

  app = FastAPI(..., lifespan=lifespan)
  ```

---

### 7. [LOW] Deprecated `datetime.utcnow()` Usage
- **Code:** In `api/google_auth.py`, `api/tests/test_google_oauth.py`, and `api/models.py`, `datetime.datetime.utcnow()` is used.
- **Impact:** Python 3.12 deprecates naive UTC datetimes.
- **Fix:** Replace with `datetime.datetime.now(datetime.timezone.utc)`.

---

### 8. [ARCHITECTURAL] In-Memory Active Session Cache vs Multi-Worker Scalability
- **Code:** `api/database.py` maintains an in-memory dictionary `active_sessions = {}`.
- **Impact:** If the FastAPI backend is run with multiple Uvicorn worker processes (`--workers 4`), user sessions or CSRF tokens stored in memory are not shared across workers, causing intermittent 401/403 errors.
- **Fix:** Transition session caching to Redis.

---

## 11. What Should Be Improved (Immediate Technical Debt & Refactoring)

1. **Migrate from SQLite to PostgreSQL with `pgvector`:**
   - Although SQLite handles the current 9,200+ jobs adequately, high concurrency under production traffic will trigger `database is locked` errors during background sync cycles.
   - Migrating to PostgreSQL enables native vector embeddings (`pgvector`) for sub-millisecond semantic job matching.
2. **Implement Celery / ARQ Distributed Task Queue:**
   - Move the ATS connector sync cycles, PDF generation, and LLM tailoring out of FastAPI process threads into dedicated asynchronous worker nodes backed by Redis.
3. **Comprehensive In-Place PDF Editor:**
   - Extend `api/in_place_tailor.py` from basic text block replacement to complete PDF object stream rewriting using PyMuPDF to preserve complex multi-column PDF layouts without converting to ReportLab.
4. **Complete Real Two-Way Google Docs Sync:**
   - Upgrade `api/google_docs.py` to use `google-api-python-client` with genuine Google Docs API `batchUpdate` requests (`InsertTextRequest`, `UpdateTextStyleRequest`, `CreateParagraphBulletsRequest`) translating the Document AST into a live Google Doc.
5. **Update and Lock Python Dependencies:**
   - Create a complete `requirements.lock` or `pyproject.toml` using `pip-tools` or Poetry.

---

## 12. Future Feature Roadmap & Expansion Opportunities

### Phase 1: AI Career Copilot & Interview Mastery
- **Real-Time Voice AI Mock Interview Simulator:**
  - Browser-based WebRTC/Audio streaming connected to Gemini 2.0 Live API.
  - Generates role-specific behavioral and technical interview questions based directly on the candidate's tailored resume and the target job description.
  - Provides real-time feedback on answer structure, STAR methodology, pace, and filler words.
- **Automated STAR Bullet Generator:**
  - An interactive interview assistant in the Web SPA that asks the candidate clarifying questions about their projects ("What was the specific bottleneck?", "How many users did this support?") to produce high-impact, quantified bullets without fabrication.

### Phase 2: Application Intelligence & Pipeline Automation
- **Gmail & Outlook Application Status Tracker:**
  - Read-only OAuth integration to scan inbox messages for keywords ("Thank you for applying", "Interview Invitation", "Status update").
  - Automatically updates the Kanban Job Tracker stage (`applied` &rarr; `interview` &rarr; `offer` &rarr; `rejected`) without manual user entry.
- **Executive Salary & Total Compensation Benchmark Engine:**
  - Aggregates verified H1B salary data, SEC filings, and crowdsourced compensation to provide candidates with exact percentile leverage during salary negotiations.

### Phase 3: Candidate Brand & Portfolio Expansion
- **1-Click Portfolio & Personal Website Generator:**
  - Uses the candidate's verified Document AST tree to generate a responsive personal portfolio site deployed to GitHub Pages, Cloudflare Pages, or Vercel.
- **AI Cover Letter & Cold Email Outreach Suite:**
  - Automatically drafts personalized hiring manager cold emails and LinkedIn connection messages referencing recent company achievements, news, and engineering blog posts.

---

*Report compiled and certified for Rezifi (RESII) Codebase.*  
*Repository Root: `E:\SUMED_DATA\Rezifi`*
