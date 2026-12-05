# Chrome Web Store Readiness & Extension Compliance Checklist

**Extension:** `RESII — AI Application Autofill & Tracker` (`extension/manifest.json`, MV3)  
**Purpose:** User-reviewed autofill and application tracking across ATS job portals. The extension performs user-reviewed autofill only and never submits applications (`submit-guard.ts` + `submit_blocklist.json`).

---

## 1. Permissions & Store Justification

| Manifest Field | Value | Justification for Chrome Web Store Review |
| :--- | :--- | :--- |
| `permissions: ["activeTab"]` | `activeTab` | Grants temporary access to the active tab only when the user clicks the extension action icon on a custom/company career portal not listed in `ats_hosts.json`. |
| `permissions: ["storage"]` | `storage` | Stores the user's extension Bearer token (`resii_token`) and a minimal TTL-bounded (`EXTENSION_STORAGE_CACHE_TTL_SECONDS`, default `900s`) profile/resume metadata cache (`resii_cache`, excluding full resume body/text), cleared on unpair or expiry. |
| `permissions: ["scripting"]` | `scripting` | Injects `content/index.js` on-demand when the user explicitly clicks the action button on a custom domain granted via `activeTab` or `optional_host_permissions`. |
| `permissions: ["tabs"]` | `tabs` | Reads the active tab's URL and `tab.id` to maintain per-tab scan/autofill isolation and invalidate authorization tickets upon tab navigation or close. |
| `host_permissions` (Dev vs Prod) | Production build: `[<API_ORIGIN>/*]` only (Dev adds `http://localhost:<PORT>/*`) | Allows the background service worker to authenticate and sync candidate profile/tailoring responses with the configured Rezifi API origin. Production builds strictly reject `localhost`/`127.0.0.1`. |
| `optional_host_permissions` | `["https://*/*"]` | Requested only at runtime if a user opts into using the assistant on a custom company career domain outside the 22 built-in ATS hosts. |
| `content_scripts[0].matches` | 22 ATS domains from `extension/ats_hosts.json` (`ats_matches`; `dev_matches` omitted in prod) | Auto-loads the isolated-world form detector/review drawer only on supported ATS career domains (`greenhouse.io`, `lever.co`, `myworkdayjobs.com`, `smartrecruiters.com`, `ashbyhq.com`, `bamboohr.com`, `workable.com`, `icims.com`, `csod.com`, `taleo.net`, `linkedin.com/jobs/*`, Google/Microsoft Careers & Forms). |

---

## 2. Data Usage & Privacy Disclosures (CWS Privacy Practices Tab)

- **Authentication & Credentials:** Extension pairs via single-use Crockford Base32 pairing codes (`POST /api/v3/extension/pair`) or web session quick-pair (`POST /api/v3/extension/quick-pair`). Server stores only SHA-256 `token_hash`; `chrome.storage.local` stores `resii_token` + TTL-bounded `resii_cache` (`user`, minimal `profile`, `resumeMeta` ID/title/score — **no full resume text**).
- **Remote Code:** Zero remotely hosted executable scripts (`<script src="https://...">` or `eval` / `new Function` prohibited). All UI and logic are bundled at build time via `esbuild` in `extension/scripts/build.js`.
- **AI Processing & Minimization:** Tailoring/matching (`POST /api/v3/extension/tailor`, `/match`) requires verified email (when enabled) + explicit user AI consent (`PUT /api/account/ai-consent`), strips contact PII before outbound LLM calls, and logs metadata to `ai_usage_logs`.
- **User Control & Deletion:** Users can unpair locally (`Disconnect` button -> `POST /api/v3/extension/disconnect` + `chrome.storage.local.clear()`), revoke individual paired devices from the web `AccountPage` (`DELETE /api/v3/extension/devices/{id}`), export all data (`GET /api/account/export`), or permanently delete their account (`POST /api/account/delete`).

---

## 3. Privacy Policy Requirements (Pre-Submission Checklist)

1. Publish a public Privacy Policy URL linked in the Chrome Web Store Developer Dashboard matching `BRAND_DOMAIN`.
2. Explicitly disclose collection and use of:
   - Account identity (`email`, `name`, `device_label`).
   - User-provided resume/career profile data and job application tracking records.
   - Minimized resume claims sent to user-selected/configured AI providers upon explicit AI consent.
3. Affirm Chrome Web Store **Limited Use** compliance: user data is used solely to provide user-facing autofill, tailoring, and job tracking features; never sold to third parties, never used for advertising, and never used for creditworthiness/lending.

---

## 4. Items Requiring Human / Legal Decision

- **Third-Party Portal ToS (`*.linkedin.com/jobs/*` and proprietary portals):** Even though the extension is strictly fill-only and never submits applications autonomously, LinkedIn's User Agreement prohibits automated browser extensions/scripts interacting with LinkedIn pages. Legal/product owner must decide before Chrome Web Store submission whether to retain `https://*.linkedin.com/jobs/*` in `extension/ats_hosts.json` or remove it.
- **Production Icon Assets & Brand Domain:** `extension/scripts/build.js` generates 1×1 placeholder PNGs if `extension/icons/icon{16,48,128}.png` are missing; real branded 16/48/128px PNG icons and production `API_BASE_URL` / `FRONTEND_URL` (`https://...`) must be provided at release build time.
- **Broad `optional_host_permissions` (`https://*/*`):** Chrome Web Store reviewers frequently scrutinize `https://*/*` even when optional. Confirm whether `activeTab`-only injection is sufficient or whether keeping `optional_host_permissions: ["https://*/*"]` is justified for multi-page custom ATS flows.
