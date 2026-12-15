# RESII Extension AI, Hardcoded Fallbacks & Learned Facts Report

## 1. Executive Summary

All three gaps identified in the audit of the browser extension, AI answer generation, and learned-facts pipeline have been resolved without breaking existing security invariants or test suites:

1. **Eliminated hardcoded / fabricated fallbacks** in candidate facts initialization, saved-answers listing, extension field mapping (`screening_question`), and the review overlay (`selectedCountry`).
2. **Implemented an end-to-end Learned Facts loop**:
   - Extension content script captures non-sensitive user-edited form answers and persists them via Bearer-authenticated `POST /api/v3/extension/facts` into `CandidateFactsModel.facts["custom_answers"]`.
   - Both `EvidenceMapper` (on-page autofill) and `POST /api/v3/extension/generate-answers` recall learned `custom_answers` before falling back to structured facts or AI drafting.
   - `web/src/pages/AutoApplyPage.tsx` displays saved learned Q&A entries under **Learned Form Answers (Saved Facts)** and allows deleting entries via `DELETE /api/auto-apply/facts/custom/{fact_key}`.
3. **Wired real, consent-gated AI answer generation**:
   - `POST /api/v3/extension/generate-answers` checks (0) sensitive demographic exclusion, (1) learned `custom_answers`, (2) verified structured facts, and (3) configured LLM provider with `CandidateEvidenceLedger` PII minimization (`minimize_ledger_for_llm`, `strip_pii_from_text`), AI consent verification (`ai_consent_at` + `ai_consent_version`), and usage logging (`record_ai_usage`).
   - `extension/src/content/review-overlay.ts` adds an **AI Draft Answers** button (`#btn-ai-draft-answers`) that sends `GENERATE_ANSWERS` for unanswered non-sensitive fields and applies grounded/learned answers.

---

## 2. Changes Implemented

| Area | File | Summary of Changes |
| :--- | :--- | :--- |
| Constants | `api/constants.py` | Added `"/api/v3/extension/facts"` to `EXTENSION_CSRF_EXEMPT_PATHS`; added `EXTENSION_QA_SKILLS_LIMIT`, `EXTENSION_QA_EXPERIENCE_LIMIT`, `EXTENSION_QA_EDUCATION_LIMIT`, `EXTENSION_QA_PROJECTS_LIMIT`, `EXTENSION_QA_ANSWER_MAX_CHARS`. |
| Auto-Apply API | `api/auto_apply.py` | Initialized `_get_user_facts` with empty `{}` (no fabricated defaults); added `DELETE /api/auto-apply/facts/custom/{fact_key}`; updated `GET /api/auto-apply/saved-answers/all` to return only real present facts + `custom_answers`. |
| Extension API | `api/extension.py` | Added `_normalize_fact_key`, `ExtensionQAPair`, `ExtensionFactsUpsertRequest`, `POST /api/v3/extension/facts` (Bearer auth, excludes sensitive/secret fields); upgraded `POST /api/v3/extension/generate-answers` to resolve `learned_fact` -> `verified_facts` -> consent-gated PII-minimized LLM (`ai_grounded:<provider>`, `ai_consent_required`, or `ai_unavailable`). |
| Extension Shared Types & Messages | `extension/src/shared/types.ts`, `extension/src/shared/messages.ts` | Added `custom_answers` to `CandidateFacts` and `SAVE_FACTS` to `ExtensionMessage`. |
| Extension Background | `extension/src/background/api-client.ts`, `extension/src/background/service-worker.ts` | Added `saveFacts(payload)` (`POST /api/v3/extension/facts`) and `case 'SAVE_FACTS':` updating `currentState.facts`, `resii_cache`, and notifying tabs. |
| Extension Content Scripts | `extension/src/content/evidence-mapper.ts`, `extension/src/content/index.ts`, `extension/src/content/review-overlay.ts` | Replaced canned `screening_question` fallback with `lookupCustomFact`; added debounced `attachLearnedFactsListener` + `flushLearnedFacts` (`SAVE_FACTS`); removed hardcoded `selectedCountry = 'India'` default; added `#btn-ai-draft-answers` wired to `GENERATE_ANSWERS`. |
| Web App UI | `web/src/pages/AutoApplyPage.tsx` | Added **Learned Form Answers (Saved Facts)** list and `handleDeleteCustomFact` calling `DELETE /api/auto-apply/facts/custom/{fact_key}` with CSRF protection. |

---

## 3. End-to-End Flow

```text
User edits an unanswered field on a career form
  -> content/index.ts (attachLearnedFactsListener, excludes sensitive/secret fields)
  -> background/service-worker.ts (SAVE_FACTS)
  -> POST /api/v3/extension/facts (Bearer token)
  -> CandidateFactsModel.facts["custom_answers"][normalized_question]

Next form / same question:
  1. EvidenceMapper.lookupCustomFact(label, facts) -> fills immediately on scan
  2. ReviewOverlay "#btn-ai-draft-answers" -> GENERATE_ANSWERS
     -> POST /api/v3/extension/generate-answers
        (0) Sensitive demographic -> requires_user_input=True, answer=""
        (1) learned_fact (custom_answers) -> confidence 0.98
        (2) verified_facts -> confidence 0.95–0.98
        (3) AI consent + minimize_ledger_for_llm(task_name="extension_qa")
            -> get_provider(...) -> ai_grounded:<provider> + record_ai_usage
```

---

## 4. Verification Results

All checks were run after the final code edits:

| Check | Command | Result |
| :--- | :--- | :--- |
| Backend Suites | `python -m pytest api/tests/test_extension_api.py api/tests/test_phase4.py api/tests/test_production_transformation.py api/tests/test_extension_security_p5.py -v` | **32 passed, 0 failed** (includes new `test_extension_facts_save_recall_and_skip_sensitive` and `test_extension_generate_answers_ai_consent_and_llm`) |
| Extension Tests | `npm --prefix extension test` | **36 passed, 0 failed** (includes new test `35. Learned Facts Recall, No Canned Screening Text, SAVE_FACTS & AI Draft Wiring`) |
| Extension Build | `npm --prefix extension run build` | **Passed** (exit code 0) |
| Web Build | `npm --prefix web run build` | **Passed** (`tsc && vite build`, exit code 0) |
| Hardcoded Values Scanner | `python scripts/scan_hardcoded.py --strict` | **Passed** (`[PASS] Strict check passed: All hardcoded findings are cataloged in allowlist.`) |
