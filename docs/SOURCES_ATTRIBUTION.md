# Job Discovery Source Attribution & Terms Matrix

> Last audited: 2026-12-04. Only verified terms URLs fetched during this audit are recorded as verified; employer-hosted ATS boards without a general public aggregator attribution policy are marked **UNVERIFIED**.

## Overview

Every job listing served by `/api/jobs/feed` and `/api/jobs/detail/{id}` exposes:
- `source_name`: machine connector slug (e.g., `adzuna`, `remotive`, `jobicy`, `arbeitnow`, `greenhouse`, `lever`, `ashby`, `smartrecruiters`, `workable`)
- `source_display_name`: human-readable attribution label (e.g., `Adzuna`, `Remotive`, `SmartRecruiters`)
- `source_job_url`: validated `http`/`https` posting URL captured at ingestion
- `source_attribution_url`: source back-link URL rendered as a clickable link (`target="_blank" rel="noopener noreferrer"`) in the Jobs Feed card and job detail modal (`web/src/pages/JobsFeedPage.tsx`)

## Aggregator & Open Feed Connectors

| Connector (`source_name`) | Display Label | Terms / Documentation URL | Verification Status | Required Attribution & Operational Constraints |
|---|---|---|---|---|
| `adzuna` | Adzuna | https://developer.adzuna.com/docs/terms_of_service | Verified (HTTP 200) | Must visibly attribute **Adzuna** with a clickable hyperlink back to the local Adzuna domain (e.g., `https://www.adzuna.in`, extracted automatically from `source_job_url` scheme+netloc) and direct applicants via the provided Adzuna `redirect_url`. |
| `remotive` | Remotive | https://github.com/remotive-com/remote-jobs-api | Verified (HTTP 200) | Must credit **Remotive** as the source and link back directly to the Remotive job URL (`source_job_url`). API terms limit automated polling to <= 4 calls/day (<= 2 req/min), apply a 24-hour feed delay, and prohibit reposting to major third-party aggregators or gating behind email walls. |
| `jobicy` | Jobicy | https://jobicy.com/jobs-rss-feed | Verified (HTTP 200) | Must visibly credit **Jobicy** and link back directly to the Jobicy listing URL (`source_job_url`). Public RSS/v2 API guidance restricts polling frequency (<= 1 request/hour). |
| `arbeitnow` | Arbeitnow | https://www.arbeitnow.com/terms | Verified (HTTP 200) | Terms Section 11 requires crediting **Arbeitnow** with a clickable back-link to `https://www.arbeitnow.com` (`source_attribution_url` resolves to `https://www.arbeitnow.com`). |

## Public ATS Career Board Connectors

| Connector (`source_name`) | Display Label | Endpoint Pattern | Verification Status | Notes |
|---|---|---|---|---|
| `greenhouse` | Greenhouse | `https://boards-api.greenhouse.io/v1/boards/{token}/jobs` | **UNVERIFIED** | Per-employer public job board JSON endpoint; links back directly to the employer's `absolute_url` / Greenhouse board URL. No universal public API attribution mandate verified; subject to individual customer career-site terms. |
| `lever` | Lever | `https://api.lever.co/v0/postings/{token}` | **UNVERIFIED** | Per-employer public postings JSON endpoint; links directly to `hostedUrl` / `applyUrl`. No universal public aggregator attribution document verified. |
| `ashby` | Ashby | `https://api.ashbyhq.com/posting-api/job-board/{token}` | **UNVERIFIED** | Per-employer public job board endpoint; links directly to `jobUrl` / `applyUrl`. No universal public aggregator attribution document verified. |
| `smartrecruiters` | SmartRecruiters | `https://api.smartrecruiters.com/v1/companies/{token}/postings` | **UNVERIFIED** | Unauthenticated company postings endpoint; links directly to posting referral URL. No universal public attribution mandate verified. |
| `workable` | Workable | `https://apply.workable.com/api/v1/widget/accounts/{token}` | **UNVERIFIED** | Legacy public widget JSON endpoint (disabled on many modern Workable accounts); official REST API (`https://workable.readme.io/reference/jobs`) requires employer Bearer auth. Links directly to hosted posting URL. |
