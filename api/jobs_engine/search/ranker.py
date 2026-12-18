"""
Multi-component, configurable job-relevance ranker and cached candidate context.

Combines:
1. Query relevance (weighted BM25)
2. Skills match (required skills weighted higher than optional, deduplicated)
3. Role / title similarity (with exact title match boost + function alignment)
4. Experience-level compatibility (with strict internship/fresher vs senior guardrails)
5. Resume compatibility (cached evidence-ledger role & claim alignment)
6. User preference compatibility (remote/location/AutoApply preferences)
7. Posting freshness (smooth age decay)

Exposes transparent component scores (`score_breakdown`) clearly labeled as a
ranking relevance score rather than a calibrated probability of being hired.
"""

from __future__ import annotations

import datetime
import functools
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple

from api.ai.evidence import build_evidence_ledger
from api.jobs_engine.search.backend import CandidateProjection
from api.jobs_engine.search.intent import QueryIntent
from api.jobs_engine.search.query_parser import ParsedSearchQuery
from api.jobs_engine.taxonomy import canonical_skill_key, classify_job_functions
from api.policy.matching import (
    JUNIOR_TITLE_MARKERS,
    RELATED_TECH_DOMAINS,
    ROLE_TAXONOMIES,
    SENIOR_TITLE_MARKERS,
    TITLE_STOPWORDS,
)


@dataclass(frozen=True)
class RankingWeights:
    """Configurable initial weights for multi-component relevance ranking."""
    query_relevance: float = 0.30
    skills_match: float = 0.25
    role_title_match: float = 0.15
    experience_compatibility: float = 0.10
    resume_compatibility: float = 0.10
    preference_compatibility: float = 0.05
    posting_freshness: float = 0.05


DEFAULT_RANKING_WEIGHTS = RankingWeights()

_STOPWORDS_SET = set(TITLE_STOPWORDS) | {"and", "for", "the", "with", "in", "of", "to", "a", "an", "using"}
_SENIOR_MARKERS_SET = frozenset(SENIOR_TITLE_MARKERS)
_QUERY_FILLER_TOKENS = frozenset({"job", "jobs", "role", "roles", "opening", "openings", "position", "positions", "vacancy", "vacancies"})
_ROLE_SYNONYM_GROUPS: Tuple[Tuple[str, FrozenSet[str]], ...] = (
    ("ml", frozenset({"ml", "machine", "learning"})),
    ("ai", frozenset({"ai", "artificial", "intelligence", "genai"})),
    ("genai", frozenset({"genai", "generative", "ai", "llm"})),
    ("llm", frozenset({"llm", "llms", "language", "genai", "nlp"})),
    ("cv", frozenset({"cv", "computer", "vision"})),
)


@functools.lru_cache(maxsize=16384)
def _expand_title_matching_tokens(tokens: FrozenSet[str]) -> FrozenSet[str]:
    """Expands role abbreviations (`ml`, `ai`, `genai`, `llm`) for title matching."""
    out = set(tokens)
    for abbr, group in _ROLE_SYNONYM_GROUPS:
        if abbr in tokens:
            out.update(group)
    if "machine" in tokens and "learning" in tokens:
        out.add("ml")
    if "generative" in tokens and "ai" in tokens:
        out.add("genai")
    return frozenset(out)


@functools.lru_cache(maxsize=16384)
def _canon_skill_pairs_and_keys(skills: Tuple[str, ...]) -> Tuple[Tuple[Tuple[str, str], ...], FrozenSet[str]]:
    """Deduplicates raw skill strings into `(canonical_key, display_name)` pairs + key set."""
    if not skills:
        return (), frozenset()
    seen: Dict[str, str] = {}
    for s in skills:
        ck = canonical_skill_key(s)
        if ck and ck not in seen:
            seen[ck] = s
    return tuple(seen.items()), frozenset(seen.keys())


@dataclass(frozen=True)
class CandidateContext:
    """Precomputed, cached candidate signals (eliminates per-request resume reparsing)."""
    user_id: str
    resume_id: str
    canonical_skills: FrozenSet[str]
    skill_display_map: Dict[str, str]
    role_tokens: FrozenSet[str]
    role_domains: FrozenSet[str]
    is_senior: bool
    is_junior_or_intern: bool
    num_experience_roles: int
    candidate_location: str
    preferred_remote: Optional[bool]
    target_roles: Tuple[str, ...]
    total_claims: int


_CANDIDATE_CACHE: "OrderedDict[Tuple[str, ...], CandidateContext]" = OrderedDict()
_CANDIDATE_CACHE_MAX = 256


def clear_candidate_context_cache() -> None:
    _CANDIDATE_CACHE.clear()


@functools.lru_cache(maxsize=4096)
def _detect_domains(text_lower: str) -> FrozenSet[str]:
    found = []
    for domain, kws in ROLE_TAXONOMIES.items():
        if any(kw in text_lower for kw in kws):
            found.append(domain)
    return frozenset(found or ["general"])


@functools.lru_cache(maxsize=4096)
def _extract_title_tokens(text_lower: str) -> FrozenSet[str]:
    return frozenset(t for t in re.findall(r"\b[a-z]{2,}\b", text_lower) if t not in _STOPWORDS_SET)


def get_cached_candidate_context(
    user_id: str,
    resume_id: str,
    resume_updated_at: str,
    resume_doc: Dict[str, Any],
    target_role: Optional[str] = None,
    profile_record: Optional[Dict[str, Any]] = None,
    auto_apply_prefs: Optional[Dict[str, Any]] = None,
) -> CandidateContext:
    """Returns a cached `CandidateContext` keyed by resume revision & profile/preference state."""
    prof_sig = (
        f"{(profile_record or {}).get('title', '')}|"
        f"{(profile_record or {}).get('location', '')}|"
        f"{target_role or ''}"
    )
    pref_sig = (
        f"{(auto_apply_prefs or {}).get('remote_only', '')}|"
        f"{','.join((auto_apply_prefs or {}).get('target_roles', []) or [])}"
    )
    cache_key = (user_id, resume_id, resume_updated_at or "", prof_sig, pref_sig)

    cached = _CANDIDATE_CACHE.get(cache_key)
    if cached is not None:
        _CANDIDATE_CACHE.move_to_end(cache_key)
        return cached

    ledger = build_evidence_ledger(
        user_id=user_id,
        resume_record={"document": resume_doc},
        profile_record=profile_record,
    )

    skill_display_map: Dict[str, str] = {}
    for s in ledger.skills:
        ck = canonical_skill_key(s)
        if ck and ck not in skill_display_map:
            skill_display_map[ck] = s
    # Also support flat/categorized `skills` dict if present on legacy resume documents
    raw_top_skills = resume_doc.get("skills")
    if isinstance(raw_top_skills, list):
        for s in raw_top_skills:
            if isinstance(s, str):
                ck = canonical_skill_key(s)
                if ck and ck not in skill_display_map:
                    skill_display_map[ck] = s
    elif isinstance(raw_top_skills, dict):
        for vals in raw_top_skills.values():
            if isinstance(vals, list):
                for s in vals:
                    if isinstance(s, str):
                        ck = canonical_skill_key(s)
                        if ck and ck not in skill_display_map:
                            skill_display_map[ck] = s

    exp_roles: List[str] = []
    for sec in resume_doc.get("sections", []):
        if sec.get("type") in ("experience", "work") or "experience" in (sec.get("title") or "").lower():
            for blk in sec.get("blocks", []):
                rt = blk.get("role") or blk.get("title") or ""
                if rt:
                    exp_roles.append(rt.lower())
            for item in sec.get("items", []):
                rt = item.get("title") or ""
                if rt:
                    exp_roles.append(rt.lower())

    header_title = (resume_doc.get("header", {}).get("title") or "").lower()
    cand_title = (ledger.candidate_title or target_role or header_title or "").lower()
    pref_roles = tuple(str(r).lower() for r in ((auto_apply_prefs or {}).get("target_roles") or []) if r)
    all_role_text = " ".join([cand_title] + exp_roles + list(pref_roles))

    is_senior = any(w in all_role_text for w in SENIOR_TITLE_MARKERS)
    is_junior = any(w in all_role_text for w in JUNIOR_TITLE_MARKERS) and not is_senior

    cand_loc = (
        (resume_doc.get("header", {}).get("location") or "")
        or ((profile_record or {}).get("location") or "")
    ).lower().strip()

    pref_remote = None
    if auto_apply_prefs and "remote_only" in auto_apply_prefs:
        pref_remote = bool(auto_apply_prefs["remote_only"])
    elif "remote" in cand_loc:
        pref_remote = True

    ctx = CandidateContext(
        user_id=user_id,
        resume_id=resume_id,
        canonical_skills=frozenset(skill_display_map.keys()),
        skill_display_map=skill_display_map,
        role_tokens=_extract_title_tokens(all_role_text),
        role_domains=_detect_domains(all_role_text),
        is_senior=is_senior,
        is_junior_or_intern=is_junior,
        num_experience_roles=len(exp_roles),
        candidate_location=cand_loc,
        preferred_remote=pref_remote,
        target_roles=pref_roles,
        total_claims=len(ledger.claims),
    )

    _CANDIDATE_CACHE[cache_key] = ctx
    if len(_CANDIDATE_CACHE) > _CANDIDATE_CACHE_MAX:
        _CANDIDATE_CACHE.popitem(last=False)
    return ctx


@dataclass
class RankedCandidate:
    """Scored candidate with component-level explainability."""
    projection: CandidateProjection
    overall_score: int
    score_breakdown: Dict[str, Any]
    matched_skills: List[str] = field(default_factory=list)
    missing_required_skills: List[str] = field(default_factory=list)
    missing_preferred_skills: List[str] = field(default_factory=list)
    seniority_mismatch: bool = False
    role_status: str = "moderate"
    role_label: str = ""
    exp_label: str = ""
    loc_label: str = ""
    explanation: str = ""
    recommendation: str = ""


@functools.lru_cache(maxsize=2048)
def _freshness_score_cached(date_prefix: str, today_ord: int) -> float:
    if not date_prefix or len(date_prefix) < 10:
        return 50.0
    try:
        dt_ord = datetime.date.fromisoformat(date_prefix[:10]).toordinal()
        age_days = max(0, today_ord - dt_ord)
    except Exception:
        return 50.0

    if age_days <= 1:
        return 100.0
    if age_days <= 3:
        return 92.0
    if age_days <= 7:
        return 82.0
    if age_days <= 14:
        return 70.0
    if age_days <= 30:
        return 55.0
    return max(15.0, round(50.0 - (age_days - 30) * 0.4, 1))


def _freshness_score(posted_at: str, now_utc: datetime.datetime) -> float:
    if not posted_at:
        return 50.0
    return _freshness_score_cached(posted_at[:10], now_utc.date().toordinal())


def rank_candidates(
    candidates: Sequence[CandidateProjection],
    parsed_query: Optional[ParsedSearchQuery] = None,
    intent: Optional[QueryIntent] = None,
    candidate_ctx: Optional[CandidateContext] = None,
    weights: RankingWeights = DEFAULT_RANKING_WEIGHTS,
    detail_limit: Optional[int] = None,
) -> List[RankedCandidate]:
    """
    Scores and sorts all Stage-1 `CandidateProjection` items across the active
    database using configurable component weights and seniority guardrails.
    When `detail_limit` is set, still scores and sorts ALL candidates with zero recall
    loss, but materializes breakdown dicts/explanations only for the top slice.
    """
    if not candidates:
        return []

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    has_query = bool(parsed_query and not parsed_query.is_empty and parsed_query.has_positive_criteria)
    has_resume = candidate_ctx is not None

    # Precompute query reference signals
    q_phrases_l = [p.lower() for p in (parsed_query.phrases if parsed_query else ())]
    q_terms_l = [t.lower() for t in (parsed_query.terms if parsed_query else ())]
    q_all_tokens = _extract_title_tokens(" ".join(q_phrases_l + q_terms_l))
    intent_skills_keys = frozenset(canonical_skill_key(s) for s in (intent.skills if intent else ()))
    intent_functions = set()
    if intent and intent.functions:
        intent_functions = set(classify_job_functions(intent.raw_query))

    intent_exp_levels = set(intent.experience_levels if intent else ())
    intent_workplaces = set(intent.workplace_types if intent else ())
    intent_locations = [l.lower() for l in (intent.locations if intent else ())]
    if "bangalore" in intent_locations and "bengaluru" not in intent_locations:
        intent_locations.append("bengaluru")
    elif "bengaluru" in intent_locations and "bangalore" not in intent_locations:
        intent_locations.append("bangalore")

    # Isolate role-defining query tokens by stripping filler/location/workplace/pure-skill words when role tokens exist
    non_role_tokens = set(_QUERY_FILLER_TOKENS) | set(intent_workplaces)
    for loc_s in intent_locations:
        non_role_tokens.update(loc_s.split())
    stripped_role = frozenset(t for t in q_all_tokens if t not in non_role_tokens and t not in intent_skills_keys)
    if not stripped_role:
        stripped_role = frozenset(t for t in q_all_tokens if t not in non_role_tokens) or q_all_tokens
    q_role_tokens = stripped_role
    q_role_expanded = _expand_title_matching_tokens(q_role_tokens)

    # Precompute OR/clause alternatives so `OR` expressions are evaluated disjunctively on titles
    q_clause_token_groups: List[List[FrozenSet[str]]] = []
    if parsed_query and parsed_query.clauses:
        for cl in parsed_query.clauses:
            alts: List[FrozenSet[str]] = []
            for alt_text, _ in cl.alternatives:
                atoks = _extract_title_tokens(alt_text.lower())
                clean_atoks = frozenset(t for t in atoks if t not in non_role_tokens) or atoks
                if clean_atoks:
                    alts.append(_expand_title_matching_tokens(clean_atoks))
            if alts:
                q_clause_token_groups.append(alts)

    # Max BM25 in batch for relative query relevance scaling (with floor so single-hit queries don't collapse)
    max_bm25 = max((c.bm25_pos for c in candidates), default=0.0)
    bm25_denom = max(max_bm25, 10.0)

    # Determine effective component weights (redistribute inactive dimensions smoothly)
    w_q = weights.query_relevance if has_query else 0.0
    w_sk = weights.skills_match if (has_resume or intent_skills_keys) else 0.0
    w_rt = weights.role_title_match if (has_query or has_resume) else 0.0
    w_exp = weights.experience_compatibility
    w_res = weights.resume_compatibility if has_resume else 0.0
    w_pref = weights.preference_compatibility
    w_fresh = weights.posting_freshness
    w_sum = w_q + w_sk + w_rt + w_exp + w_res + w_pref + w_fresh
    if w_sum <= 0:
        w_fresh = 1.0
        w_sum = 1.0

    # Target seniority: query intent overrides resume seniority when explicitly requested
    wants_intern = "internship" in intent_exp_levels
    wants_fresher = bool(intent_exp_levels & {"fresher", "entry_level", "0-2 yrs"})
    wants_senior = bool(intent_exp_levels & {"senior", "lead", "director"})
    if not intent_exp_levels and candidate_ctx:
        if candidate_ctx.is_junior_or_intern:
            wants_fresher = True
        elif candidate_ctx.is_senior:
            wants_senior = True

    target_skill_keys = (candidate_ctx.canonical_skills if candidate_ctx else frozenset()) | intent_skills_keys
    raw_clean_l = " ".join(q_terms_l)
    related_tech_set = frozenset(RELATED_TECH_DOMAINS)
    cand_loc = candidate_ctx.candidate_location if candidate_ctx else ""
    wants_remote = ("remote" in intent_workplaces) or bool(candidate_ctx and candidate_ctx.preferred_remote)
    q_all_cnt = max(1, len(q_all_tokens))
    q_role_cnt = len(q_role_tokens)
    multi_q_terms = len(q_terms_l) >= 2
    has_or_clauses = bool(q_clause_token_groups and any(len(alts) > 1 for alts in q_clause_token_groups))
    has_intent_fn = bool(intent_functions)
    cand_sales = bool(candidate_ctx and ("sales_business" in candidate_ctx.role_domains))

    scored_rows: List[Tuple[int, float, str, str, CandidateProjection, Any]] = []
    append_row = scored_rows.append

    for c in candidates:
        title_l = c.job_title.lower()
        title_tokens = _extract_title_tokens(title_l)

        # 1. Query Relevance (0..100)
        if has_query:
            if c.bm25_pos > 0:
                q_score = min(100.0, 25.0 + 75.0 * (c.bm25_pos / bm25_denom))
            else:
                q_score = 20.0 + 60.0 * (len(q_all_tokens & title_tokens) / q_all_cnt)
        else:
            q_score = 0.0

        # 2. Skills Match (0..100) via cached canonical key sets (zero per-row allocation)
        req_tuple = c.required_skills if isinstance(c.required_skills, tuple) else tuple(c.required_skills)
        pref_raw = (
            (c.preferred_skills + c.normalized_skills)
            if (isinstance(c.preferred_skills, tuple) and isinstance(c.normalized_skills, tuple))
            else (tuple(c.preferred_skills) + tuple(c.normalized_skills))
        )
        req_pairs, req_keys = _canon_skill_pairs_and_keys(req_tuple)
        pref_pairs, raw_pref_keys = _canon_skill_pairs_and_keys(pref_raw)
        pref_keys = raw_pref_keys - req_keys if req_keys else raw_pref_keys

        if not has_resume and intent_skills_keys:
            matched_q_req = len(intent_skills_keys & req_keys)
            matched_q_any = len(intent_skills_keys & (req_keys | pref_keys))
            if matched_q_any > 0:
                n_iq = len(intent_skills_keys)
                sk_score = min(100.0, 25.0 + (matched_q_any / n_iq) * 60.0 + (matched_q_req / n_iq) * 15.0)
            else:
                sk_score = 25.0
        elif req_keys or pref_keys:
            if req_keys:
                req_cov = len(req_keys & target_skill_keys) / len(req_keys)
                pref_cov = (len(pref_keys & target_skill_keys) / len(pref_keys)) if pref_keys else req_cov
                sk_score = min(100.0, (req_cov * 75.0) + (pref_cov * 25.0))
            else:
                pref_cov = len(pref_keys & target_skill_keys) / len(pref_keys)
                sk_score = min(100.0, 20.0 + pref_cov * 80.0)
        else:
            sk_score = 55.0

        # 3. Role / Title Similarity (0..100) with tiered exact title boost & OR support
        rt_score = 50.0
        phrase_title_hit = False
        subset_title_hit = False
        title_expanded = _expand_title_matching_tokens(title_tokens)
        if has_query:
            if any(p in title_l for p in q_phrases_l) or (multi_q_terms and raw_clean_l in title_l):
                phrase_title_hit = True
            elif q_clause_token_groups and all(
                any(alt.issubset(title_expanded) for alt in alts)
                for alts in q_clause_token_groups
            ):
                if has_or_clauses:
                    phrase_title_hit = True
                else:
                    subset_title_hit = True
            elif q_role_cnt and q_role_tokens.issubset(title_expanded):
                subset_title_hit = True

        job_doms = _detect_domains(title_l) if candidate_ctx else None

        if phrase_title_hit:
            rt_score = 99.0
        elif subset_title_hit:
            rt_score = 92.0
        elif has_query and q_role_cnt:
            q_ov = len(q_role_tokens & title_expanded) / q_role_cnt
            fn_ov = 1.0 if (has_or_clauses or has_intent_fn) and has_intent_fn and bool(intent_functions & set(c.functions)) else 0.0
            rt_score = min(94.0, 25.0 + (55.0 * q_ov) + (15.0 * fn_ov))
        elif candidate_ctx and job_doms is not None:
            dom_aligned = bool(job_doms & candidate_ctx.role_domains) or bool(
                (job_doms & related_tech_set) and (candidate_ctx.role_domains & related_tech_set)
            )
            tok_ov = len(title_tokens & candidate_ctx.role_tokens) / max(1, len(title_tokens))
            if dom_aligned:
                rt_score = min(98.0, 72.0 + tok_ov * 26.0)
            elif ("sales_business" in job_doms) != cand_sales:
                rt_score = max(10.0, tok_ov * 30.0)
            else:
                rt_score = min(72.0, 30.0 + tok_ov * 42.0)

        # 4. Experience & Seniority Compatibility (0..100) with guardrails
        job_exp = (c.experience_level or "mid").lower()
        title_is_senior = bool(title_tokens & _SENIOR_MARKERS_SET) or ("sr." in title_l)
        seniority_mismatch = False
        if wants_intern:
            if job_exp == "internship" and not title_is_senior:
                exp_score = 100.0
            elif job_exp in ("fresher", "entry_level", "0-2 yrs") and not title_is_senior:
                exp_score = 78.0
            elif job_exp in ("senior", "lead", "director") or title_is_senior:
                exp_score = 10.0
                seniority_mismatch = True
            else:
                exp_score = 45.0
        elif wants_fresher:
            if job_exp in ("fresher", "entry_level", "0-2 yrs", "internship") and not title_is_senior:
                exp_score = 96.0
            elif job_exp in ("senior", "lead", "director") or title_is_senior:
                exp_score = 15.0
                seniority_mismatch = True
            else:
                exp_score = 68.0
        elif wants_senior:
            if job_exp in ("senior", "lead", "director") or title_is_senior:
                exp_score = 96.0
            elif job_exp == "mid":
                exp_score = 75.0
            elif job_exp == "internship":
                exp_score = 22.0
                seniority_mismatch = True
            else:
                exp_score = 52.0
        else:
            exp_score = 80.0

        # 5. Resume Compatibility (0..100)
        res_score = 0.0
        role_status = "moderate"
        if candidate_ctx and job_doms is not None:
            exact_dom = bool(job_doms & candidate_ctx.role_domains)
            rel_dom = bool((job_doms & related_tech_set) and (candidate_ctx.role_domains & related_tech_set))
            tok_ov = len(title_tokens & candidate_ctx.role_tokens) / max(1, len(title_tokens))
            if exact_dom or rel_dom:
                role_status = "aligned"
                res_score = min(98.0, 65.0 + (tok_ov * 20.0) + (sk_score * 0.15))
            elif ("sales_business" in job_doms) != cand_sales:
                role_status = "unrelated"
                res_score = max(12.0, min(35.0, tok_ov * 35.0))
            else:
                res_score = min(75.0, 35.0 + tok_ov * 35.0)

        # 6. User Preference Compatibility (0..100)
        pref_score = 70.0
        loc_mode = 0  # 0=default, 1=remote pref match, 2=remote neutral, 3=intent loc match, 4=intent loc miss, 5=cand loc match
        if wants_remote:
            if c.workplace_type == "remote":
                pref_score = 100.0
                loc_mode = 1
            elif c.workplace_type == "hybrid":
                pref_score = 70.0
            else:
                pref_score = 45.0
        elif c.workplace_type == "remote":
            pref_score = 92.0
            loc_mode = 2

        loc_matched = True
        if intent_locations:
            loc_hay = f"{c.location} {c.city or ''} {c.state or ''} {c.country}".lower()
            loc_matched = any(loc in loc_hay for loc in intent_locations)
            if loc_matched:
                pref_score = min(100.0, pref_score + 25.0)
                loc_mode = 3
            else:
                pref_score = 15.0
                loc_mode = 4
        elif cand_loc:
            loc_hay = f"{c.location} {c.city or ''} {c.state or ''} {c.country}".lower()
            if cand_loc in loc_hay or c.country.lower() in cand_loc:
                pref_score = max(pref_score, 95.0)
                loc_mode = 5

        # 7. Posting Freshness (0..100)
        fresh_score = _freshness_score(c.posted_at, now_utc)

        # Composite score
        raw_composite = (
            (q_score * w_q)
            + (sk_score * w_sk)
            + (rt_score * w_rt)
            + (exp_score * w_exp)
            + (res_score * w_res)
            + (pref_score * w_pref)
            + (fresh_score * w_fresh)
        ) / w_sum

        if candidate_ctx and role_status == "unrelated":
            raw_composite = min(35.0, raw_composite)
        if seniority_mismatch and (wants_intern or wants_fresher):
            raw_composite = min(34.0, raw_composite)
        if intent_locations and not loc_matched:
            raw_composite -= 8.0 if c.workplace_type == "remote" else 18.0
        if not seniority_mismatch and role_status != "unrelated":
            if phrase_title_hit:
                raw_composite += 10.0
            elif subset_title_hit:
                raw_composite += 4.0

        overall = max(10, min(98, int(round(raw_composite))))
        meta = (
            q_score, sk_score, rt_score, exp_score, res_score, pref_score, fresh_score,
            job_exp, seniority_mismatch, role_status, loc_mode, req_pairs, pref_pairs,
        )
        append_row((overall, c.bm25_pos, c.posted_at or "", c.id, c, meta))

    scored_rows.sort(key=lambda row: (row[0], row[1], row[2], row[3]), reverse=True)

    cutoff = len(scored_rows) if detail_limit is None else max(0, detail_limit)
    ranked: List[RankedCandidate] = []
    for idx, (overall, _, _, _, c, meta) in enumerate(scored_rows):
        if idx >= cutoff:
            ranked.append(RankedCandidate(projection=c, overall_score=overall, score_breakdown={}))
            continue

        (
            q_score, sk_score, rt_score, exp_score, res_score, pref_score, fresh_score,
            job_exp, seniority_mismatch, role_status, loc_mode, req_pairs, pref_pairs,
        ) = meta

        matched_req = [orig for ck, orig in req_pairs if ck in target_skill_keys]
        missing_req = [orig for ck, orig in req_pairs if ck not in target_skill_keys]
        matched_pref = [orig for ck, orig in pref_pairs if ck not in {k for k, _ in req_pairs} and ck in target_skill_keys]
        missing_pref = [orig for ck, orig in pref_pairs if ck not in {k for k, _ in req_pairs} and ck not in target_skill_keys]

        if seniority_mismatch:
            if wants_intern:
                exp_label = "Seniority mismatch: senior role vs internship query."
            elif wants_fresher:
                exp_label = "Seniority mismatch: senior/lead role vs entry-level profile."
            else:
                exp_label = "Seniority mismatch: internship vs senior profile."
        else:
            exp_label = f"Experience aligned ({job_exp.capitalize()})"

        if candidate_ctx and role_status == "aligned":
            role_label = f"High alignment with {c.job_title}"
        elif candidate_ctx and role_status == "unrelated":
            role_label = "Role domain mismatch"
        else:
            role_label = f"Title alignment for {c.job_title}"

        if loc_mode == 1:
            loc_label = "Remote role — matches preference"
        elif loc_mode == 2:
            loc_label = "Remote vacancy"
        elif loc_mode in (3, 5):
            loc_label = f"Location matched ({c.location})"
        elif loc_mode == 4:
            loc_label = f"Different location ({c.location})"
        else:
            loc_label = f"{c.workplace_type.replace('_', ' ').title()} in {c.location}"

        breakdown = {
            "overall": overall,
            "query_relevance": round(q_score) if has_query else None,
            "skills_match": round(sk_score) if (has_resume or intent_skills_keys) else None,
            "role_title_match": round(rt_score) if (has_query or has_resume) else None,
            "experience_compatibility": round(exp_score),
            "resume_compatibility": round(res_score) if has_resume else None,
            "preference_compatibility": round(pref_score),
            "posting_freshness": round(fresh_score),
            "score_type": "ranking_relevance",
            "disclaimer": "Ranking relevance score (0-100), not a hiring probability.",
        }

        if candidate_ctx:
            if not missing_req and role_status == "aligned":
                explanation = f"Strong alignment ({overall}%): covers core skills ({', '.join(matched_req[:3]) or c.job_title}) with compatible role & experience."
                recommendation = "Strongly recommended based on your resume skills and seniority."
            elif seniority_mismatch:
                explanation = f"Partial relevance ({overall}%): {exp_label}"
                recommendation = "Check required experience years before applying."
            elif role_status == "unrelated":
                explanation = f"Low alignment ({overall}%): role domain differs from your primary resume background."
                recommendation = "Focus on roles matching your core technical track."
            else:
                explanation = (
                    f"Relevance {overall}%: matched {', '.join((matched_req + matched_pref)[:3]) or 'role context'}. "
                    f"{('Missing required: ' + ', '.join(missing_req[:2])) if missing_req else ''}"
                ).strip()
                recommendation = "Tailor resume bullets to emphasize missing required skills." if missing_req else "Good fit to consider."
        else:
            explanation = f"Search relevance {overall}% (title/query {round(rt_score)}%, freshness {round(fresh_score)}%)."
            recommendation = "Upload or select a resume to include personalized skill-gap scoring."

        ranked.append(
            RankedCandidate(
                projection=c,
                overall_score=overall,
                score_breakdown=breakdown,
                matched_skills=matched_req + matched_pref,
                missing_required_skills=missing_req,
                missing_preferred_skills=missing_pref,
                seniority_mismatch=seniority_mismatch,
                role_status=role_status,
                role_label=role_label,
                exp_label=exp_label,
                loc_label=loc_label,
                explanation=explanation,
                recommendation=recommendation,
            )
        )

    return ranked
