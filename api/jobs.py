import time
import threading
import uuid
from typing import Optional, List, Dict, Any
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Depends, Query, Response, status
from pydantic import BaseModel
from api.auth import get_current_user_optional, get_current_user_required
from api.config import settings
from api.constants import ALLOWED_SCHEMES, ROOT_LINK_SOURCE_SLUGS, SOURCE_DISPLAY_NAMES
from api.schemas import UserSession
from api.db import SessionLocal
from api.models import (
    JobApplicationModel,
    SavedSearchModel,
    JobListingModel,
    CompanyRegistryModel,
    JobSyncLogModel,
    ResumeModel,
    UserProfileModel,
    UserPreferenceModel,
    AutoApplyPreferenceModel,
)
from api.ai.evidence import build_evidence_ledger
from api.jobs_engine.service import job_discovery_service
from api.jobs_engine.registry import register_company, list_companies
from api.jobs_engine.backfill import backfill_job_metadata
from api.jobs_engine.dedup import deduplicate_job_listings, restore_dedup_merge
from api.jobs_engine.taxonomy import FUNCTION_CATALOG, INDUSTRY_CATALOG
from api.jobs_engine.search import (
    CandidateContext,
    CandidateProjection,
    RankedCandidate,
    SearchFilters,
    get_cached_candidate_context,
    get_search_backend,
    interpret_query_intent,
    parse_search_query,
    rank_candidates,
    rebuild_search_index,
    run_fuzzy_fallback,
)

router = APIRouter(prefix="/api/jobs", tags=["Jobs"])

_FACETS_CACHE_TTL_SECONDS = 45.0
_facets_cache_lock = threading.Lock()
_facets_cache: Dict[str, tuple] = {}


def _get_cache_key(db) -> str:
    try:
        return str(db.bind.url) if db.bind is not None else "default"
    except Exception:
        return "default"


def invalidate_jobs_facets_cache() -> None:
    """Clears cached active job counts/facets after sync, dedup, or backfill."""
    with _facets_cache_lock:
        _facets_cache.clear()


def get_cached_jobs_facets(db) -> Dict[str, int]:
    """Returns cached active job facet counts (total_active, remote_count, india_count)."""
    key = _get_cache_key(db)
    now = time.monotonic()
    with _facets_cache_lock:
        entry = _facets_cache.get(key)
        if entry is not None and (now - entry[0]) < _FACETS_CACHE_TTL_SECONDS:
            return entry[1]

    # Single aggregate query avoids 3 separate COUNT(*) round-trips per search
    from sqlalchemy import func, case
    row = (
        db.query(
            func.count(JobListingModel.id),
            func.sum(case((JobListingModel.workplace_type == "remote", 1), else_=0)),
            func.sum(case((JobListingModel.country == "India", 1), else_=0)),
        )
        .filter(JobListingModel.is_active == True)
        .one()
    )
    facets = {
        "total_active": int(row[0] or 0),
        "remote_count": int(row[1] or 0),
        "india_count": int(row[2] or 0),
    }
    with _facets_cache_lock:
        _facets_cache[key] = (now, facets)
    return facets


class CreateApplicationRequest(BaseModel):
    job_id: Optional[str] = None
    title: str
    company: str
    location: Optional[str] = "Remote"
    salary_range: Optional[str] = None
    stage: Optional[str] = "saved"
    match_percentage: Optional[int] = 85
    notes: Optional[str] = ""

class UpdateApplicationRequest(BaseModel):
    stage: Optional[str] = None
    notes: Optional[str] = None
    next_step: Optional[str] = None
    next_step_date: Optional[str] = None

class SavedSearchRequest(BaseModel):
    name: str
    query: str
    is_remote: Optional[bool] = False

from sqlalchemy import or_, and_, desc
from api.jobs_engine.registry import detect_ats_from_career_url

class CompanyRegistrationRequest(BaseModel):
    name: str
    career_page_url: Optional[str] = None
    ats_provider: Optional[str] = None
    ats_board_token: Optional[str] = None
    website_url: Optional[str] = None
    country: Optional[str] = "India"

class SyncJobsRequest(BaseModel):
    company_id: Optional[str] = None
    source: Optional[str] = None


class JobSearchRequest(BaseModel):
    query: Optional[str] = None
    company: Optional[str] = None
    companies: List[str] = []
    excluded_companies: List[str] = []
    location: Optional[str] = None
    locations: List[str] = []
    country: Optional[str] = None
    countries: List[str] = []
    states: List[str] = []
    remote_only: bool = False
    workplace_type: Optional[str] = None
    workplace_types: List[str] = []
    experience_level: Optional[str] = None
    experience_levels: List[str] = []
    employment_type: Optional[str] = None
    employment_types: List[str] = []
    source: Optional[str] = None
    sources: List[str] = []
    function_ids: List[str] = []
    industry_ids: List[str] = []
    posted_within_days: Optional[int] = None
    posted_after: Optional[str] = None
    posted_before: Optional[str] = None
    min_salary: Optional[float] = None
    max_salary: Optional[float] = None
    is_paid: Optional[bool] = None
    internship_duration: Optional[str] = None
    degree_requirements: List[str] = []
    graduation_batch: Optional[str] = None
    visa_sponsorship: Optional[bool] = None
    strict_filters: bool = False
    exclude_applied: bool = False
    sort_by: str = "best_match"
    resume_id: Optional[str] = None
    page: int = 1
    page_size: int = 20

def _verify_admin_access(user: UserSession):
    """
    Enforces strict administrator authorization for job discovery orchestration endpoints.
    Requires explicit 'admin' role or 'admin' entitlement. Regular users (even with 'job_search'
    entitlements) are rejected with HTTP 403 Forbidden.
    """
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required."
        )
    is_admin = (
        user.role == "admin"
        or "admin" in (user.entitlements or [])
    )
    if not is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privilege required to manage job providers and triggers."
        )

def _build_source_attribution(job: JobListingModel) -> Dict[str, Optional[str]]:
    """Builds canonical display label and back-link attribution URL for a job listing."""
    from urllib.parse import urlparse

    raw_source = (job.source_name or "").strip().lower()
    display_name = SOURCE_DISPLAY_NAMES.get(
        raw_source,
        raw_source.replace("_", " ").title() if raw_source else "Direct ATS",
    )
    raw_url = (job.source_job_url or job.application_url or "").strip()
    safe_source_url: Optional[str] = None
    attribution_url: Optional[str] = None
    if raw_url:
        parsed = urlparse(raw_url)
        if parsed.scheme in ALLOWED_SCHEMES and parsed.netloc:
            safe_source_url = raw_url
            if raw_source in ROOT_LINK_SOURCE_SLUGS:
                attribution_url = f"{parsed.scheme}://{parsed.netloc}"
            else:
                attribution_url = safe_source_url
    return {
        "source_display_name": display_name,
        "source_job_url": safe_source_url,
        "source_attribution_url": attribution_url,
    }


def _build_ranked_match_report(
    rc: RankedCandidate,
    candidate_ctx: CandidateContext,
) -> Dict[str, Any]:
    """Converts a Phase 4 RankedCandidate into the backward-compatible match_report shape."""
    score = rc.overall_score
    if score >= 78:
        strength = "Strong Match"
    elif score >= 62:
        strength = "Good Match"
    elif score >= 45:
        strength = "Moderate Match"
    else:
        strength = "Low Match"

    exp_level = (rc.projection.experience_level or "mid").lower()
    exp_score = rc.score_breakdown.get("experience_compatibility") or 75
    role_score = rc.score_breakdown.get("role_title_match") or 65
    loc_score = rc.score_breakdown.get("preference_compatibility") or 70

    return {
        "match_percentage": score,
        "match_strength": strength,
        "matched_skills": rc.matched_skills,
        "missing_required_skills": rc.missing_required_skills,
        "missing_preferred_skills": rc.missing_preferred_skills,
        "role_compatibility": {
            "score": role_score,
            "status": rc.role_status,
            "label": rc.role_label or "Role Context Evaluated",
        },
        "experience_compatibility": {
            "score": exp_score,
            "level": exp_level,
            "label": rc.exp_label or f"Experience aligned ({exp_level.capitalize()})",
        },
        "education_compatibility": {
            "score": 85,
            "label": "Degree / Practical Experience Aligned",
        },
        "location_compatibility": {
            "score": loc_score,
            "label": rc.loc_label or "Location Compatible",
        },
        "seniority_mismatch": rc.seniority_mismatch,
        "total_candidate_skills": len(candidate_ctx.canonical_skills),
        "explanation": rc.explanation,
        "recommendation": rc.recommendation,
        "score_breakdown": rc.score_breakdown,
    }


def _job_to_projection(job: JobListingModel, bm25_pos: float = 0.0, bm25_raw: float = 0.0) -> CandidateProjection:
    """Builds a CandidateProjection from an already-loaded JobListingModel (for non-relevance sorts)."""
    return CandidateProjection(
        id=job.id,
        job_title=job.job_title or "",
        company_name=job.company_name or "",
        location=job.location or "",
        city=job.city or "",
        state=getattr(job, "state", None),
        country=job.country or "",
        workplace_type=job.workplace_type or "",
        employment_type=job.employment_type or "",
        experience_level=job.experience_level or "",
        posted_at=job.posted_at or "",
        salary_min=job.salary_min,
        salary_max=job.salary_max,
        required_skills=list(job.required_skills or []),
        preferred_skills=list(job.preferred_skills or []),
        normalized_skills=list(getattr(job, "normalized_skills", None) or []),
        functions=list(getattr(job, "functions", None) or []),
        industries=list(getattr(job, "industries", None) or []),
        bm25_raw=bm25_raw,
        bm25_pos=bm25_pos,
    )


def _format_job_model(
    job: JobListingModel,
    resume_doc: Optional[dict] = None,
    profile_record: Optional[dict] = None,
    preferences_record: Optional[dict] = None,
    target_role: Optional[str] = None,
    ledger: Optional[Any] = None,
    precomputed_match_report: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    skills = (job.required_skills or []) + (job.preferred_skills or [])
    match_pct = None
    match_report = None
    if resume_doc:
        if precomputed_match_report is not None:
            match_report = precomputed_match_report
            match_pct = match_report.get("match_percentage")
        else:
            try:
                match_report = job_discovery_service.calculate_resume_job_match(
                    resume_doc=resume_doc,
                    job=job,
                    profile_record=profile_record,
                    preferences_record=preferences_record,
                    target_role=target_role,
                    ledger=ledger,
                )
                match_pct = match_report.get("match_percentage")
            except Exception:
                pass
    else:
        match_report = {
            "status": "no_resume",
            "message": "Upload or select a resume to calculate AI fit score."
        }

    domain = job.company_website or ""
    if domain:
        domain = domain.replace("https://", "").replace("http://", "").split("/")[0]

    logo_url = None
    if domain and settings.urls.LOGO_PROVIDER_URL_TEMPLATE:
        logo_url = settings.urls.LOGO_PROVIDER_URL_TEMPLATE.format(domain=domain)

    source_attr = _build_source_attribution(job)

    return {
        "id": job.id,
        "external_job_id": job.external_job_id,
        "title": job.job_title,
        "company": job.company_name,
        "company_website": job.company_website,
        "logo_url": logo_url,
        "location": job.location,
        "city": job.city,
        "state": getattr(job, "state", None),
        "country": job.country,
        "is_remote": job.workplace_type == "remote",
        "workplace_type": job.workplace_type,
        "employment_type": job.employment_type,
        "experience_level": job.experience_level,
        "salary_range": job.salary_formatted or "Competitive",
        "salary_min": job.salary_min,
        "salary_max": job.salary_max,
        "salary_currency": job.salary_currency,
        "skills": skills if skills else ["Software Engineering"],
        "required_skills": job.required_skills or [],
        "preferred_skills": job.preferred_skills or [],
        "normalized_skills": getattr(job, "normalized_skills", None) or [],
        "functions": getattr(job, "functions", None) or [],
        "industries": getattr(job, "industries", None) or [],
        "internship_duration": getattr(job, "internship_duration", None),
        "is_paid": getattr(job, "is_paid", None),
        "degree_requirements": getattr(job, "degree_requirements", None) or [],
        "graduation_batch": getattr(job, "graduation_batch", None),
        "visa_sponsorship": getattr(job, "visa_sponsorship", None),
        "department": job.department or "Engineering",
        "match_percentage": match_pct,
        "match_report": match_report,
        "posted_at": job.posted_at,
        "description": job.description,
        "apply_url": job.application_url,
        "application_url": job.application_url,
        "source_name": job.source_name,
        "source_display_name": source_attr["source_display_name"],
        "source_job_url": source_attr["source_job_url"],
        "source_attribution_url": source_attr["source_attribution_url"],
        "source_provenance": getattr(job, "source_provenance", None) or [],
        "verification_status": job.verification_status,
        "last_verified_at": job.last_verified_at
    }

@router.get("/count")
def get_jobs_count(response: Response):
    response.headers["Cache-Control"] = "public, max-age=30"
    with SessionLocal() as db:
        facets = get_cached_jobs_facets(db)
        return {"count": facets["total_active"]}

def _split_multi_param(values: Optional[List[str]]) -> List[str]:
    """Supports both repeated query params (?a=x&a=y) and comma-separated (?a=x,y)."""
    if not values:
        return []
    out: List[str] = []
    for item in values:
        for part in str(item).split(","):
            cleaned = part.strip()
            if cleaned and cleaned not in out:
                out.append(cleaned)
    return out


def _resolve_applied_exclusions(db, user: Optional[UserSession]):
    """Resolves job IDs and (company, title) pairs tracked by the user for exclude_applied."""
    if not user:
        return [], []
    apps = db.query(
        JobApplicationModel.job_id,
        JobApplicationModel.company,
        JobApplicationModel.title,
    ).filter(JobApplicationModel.user_id == user.id).all()
    excluded_ids: List[str] = []
    excluded_ct = []
    for jid, comp, title in apps:
        if jid and not str(jid).startswith("custom_"):
            excluded_ids.append(str(jid))
        if comp and title:
            excluded_ct.append((comp.strip().lower(), title.strip().lower()))
    if excluded_ids:
        canon_rows = (
            db.query(JobListingModel.id, JobListingModel.canonical_job_id)
            .filter(
                (JobListingModel.id.in_(excluded_ids)) | (JobListingModel.canonical_job_id.in_(excluded_ids))
            )
            .all()
        )
        ex_set = set(excluded_ids)
        for row_id, c_id in canon_rows:
            if row_id:
                ex_set.add(row_id)
            if c_id:
                ex_set.add(c_id)
        excluded_ids = list(ex_set)
    return excluded_ids, excluded_ct


def _execute_job_search(
    db,
    *,
    query: Optional[str],
    search_filters: SearchFilters,
    sort_by: str,
    resume_id: Optional[str],
    page: int,
    page_size: int,
    user: Optional[UserSession],
) -> Dict[str, Any]:
    """Unified job search & feed execution preserving backward compatibility."""
    cached_facets = get_cached_jobs_facets(db)
    db_job_count = cached_facets["total_active"]
    clean_query = (query or "").strip()
    parsed_query = parse_search_query(clean_query) if clean_query else None
    intent_obj = interpret_query_intent(clean_query, parsed=parsed_query, llm_enabled=False) if clean_query else None
    interpreted_intent = intent_obj.to_dict() if intent_obj else None

    if db_job_count == 0:
        return {
            "jobs": [],
            "results": [],
            "total": 0,
            "page": page,
            "page_size": page_size,
            "total_pages": 0,
            "active_resume": None,
            "user_resumes": [],
            "facets": {"total_active": 0, "remote_count": 0, "india_count": 0},
            "rank_status_token": "no_jobs_found",
            "interpreted_intent": interpreted_intent,
            "applied_filter": bool(search_filters.exclude_applied),
            "search_meta": {
                "backend": "sqlite_fts5" if db.bind and db.bind.dialect.name == "sqlite" else "sql_fallback",
                "fallback_used": parsed_query.fallback_used if parsed_query else False,
                "parsed_warnings": parsed_query.warnings if parsed_query else [],
            },
        }

    # Resolve applied exclusions if requested
    if search_filters.exclude_applied and user:
        ex_ids, ex_ct = _resolve_applied_exclusions(db, user)
        search_filters.excluded_job_ids = ex_ids
        search_filters.excluded_company_titles = ex_ct

    # Retrieve authenticated user profile, preferences, and cached candidate context
    resume_doc = None
    active_resume = None
    user_resumes = []
    profile_record = None
    preferences_record = None
    candidate_ctx: Optional[CandidateContext] = None

    if user:
        prof = db.query(UserProfileModel).filter(UserProfileModel.user_id == user.id).first()
        if prof:
            profile_record = {
                "name": prof.name,
                "title": prof.title,
                "location": prof.location,
                "bio": prof.bio,
            }
        pref = db.query(UserPreferenceModel).filter(UserPreferenceModel.user_id == user.id).first()
        if pref:
            preferences_record = {"compact_view": pref.compact_view}

        auto_prefs_row = (
            db.query(AutoApplyPreferenceModel)
            .filter(AutoApplyPreferenceModel.user_id == user.id)
            .first()
        )
        auto_apply_prefs = None
        if auto_prefs_row:
            auto_apply_prefs = {
                "target_roles": getattr(auto_prefs_row, "target_roles", None) or [],
                "remote_only": bool(getattr(auto_prefs_row, "remote_only", False)),
            }

        user_resumes_db = db.query(ResumeModel).filter(ResumeModel.user_id == user.id).all()
        user_resumes = [
            {
                "id": r.id,
                "title": r.title,
                "is_primary": r.is_primary,
                "target_role": r.target_role,
                "ats_score": r.ats_score,
                "updated_at": r.updated_at,
            }
            for r in user_resumes_db
        ]

        target_res_model = None
        if resume_id:
            target_res_model = next((r for r in user_resumes_db if r.id == resume_id), None)
        if not target_res_model:
            target_res_model = next((r for r in user_resumes_db if r.is_primary), None)
        if not target_res_model and user_resumes_db:
            target_res_model = user_resumes_db[0]

        if target_res_model and isinstance(target_res_model.document, dict):
            resume_doc = target_res_model.document
            active_resume = {
                "id": target_res_model.id,
                "title": target_res_model.title,
                "is_primary": target_res_model.is_primary,
                "target_role": target_res_model.target_role,
                "ats_score": target_res_model.ats_score,
            }
            candidate_ctx = get_cached_candidate_context(
                user_id=user.id,
                resume_id=str(target_res_model.id),
                resume_updated_at=str(target_res_model.updated_at or ""),
                resume_doc=resume_doc,
                target_role=target_res_model.target_role,
                profile_record=profile_record,
                auto_apply_prefs=auto_apply_prefs,
            )
            active_resume["total_skills"] = len(candidate_ctx.canonical_skills)

    search_backend = get_search_backend(db)
    offset = (page - 1) * page_size
    fuzzy_used = False
    trigram_used = False
    corrected_query: Optional[str] = None
    fallback_used = parsed_query.fallback_used if parsed_query else False

    has_positive_query = bool(
        clean_query
        and parsed_query
        and not parsed_query.is_empty
        and not parsed_query.is_pure_exclusion
    )

    if sort_by in ("best_match", "relevance") and candidate_ctx is not None:
        # Two-stage full-database personalized retrieval (no artificial 100/200 pool cap):
        # Stage 1 fetches lightweight projections across all active matching jobs.
        candidates, backend_fallback = search_backend.fetch_candidates(
            db,
            parsed_query=parsed_query,
            filters=search_filters,
        )
        fallback_used = fallback_used or backend_fallback

        # Typo-tolerant fallback activates only when exact retrieval yields < 1 result
        if has_positive_query and len(candidates) < 1:
            fuzzy_res = run_fuzzy_fallback(
                db,
                search_backend,
                parsed_query,
                filters=search_filters,
                existing_candidates=candidates,
                min_results=1,
            )
            candidates = fuzzy_res.candidates
            fuzzy_used = fuzzy_res.fuzzy_used
            trigram_used = fuzzy_res.trigram_used
            corrected_query = fuzzy_res.corrected_text

        ranked = rank_candidates(
            candidates,
            parsed_query=parsed_query,
            intent=intent_obj,
            candidate_ctx=candidate_ctx,
            detail_limit=offset + page_size,
        )
        total = len(ranked)
        page_ranked = ranked[offset : offset + page_size]

        page_ids = [rc.projection.id for rc in page_ranked]
        page_rows = (
            db.query(JobListingModel).filter(JobListingModel.id.in_(page_ids)).all()
            if page_ids
            else []
        )
        row_map = {j.id: j for j in page_rows}

        formatted_jobs = []
        for rc in page_ranked:
            job_row = row_map.get(rc.projection.id)
            if not job_row:
                continue
            pre_report = (
                _build_ranked_match_report(rc, candidate_ctx)
                if candidate_ctx is not None
                else None
            )
            item = _format_job_model(
                job_row,
                resume_doc=resume_doc,
                profile_record=profile_record,
                preferences_record=preferences_record,
                target_role=active_resume.get("target_role") if active_resume else None,
                precomputed_match_report=pre_report,
            )
            item["search_score"] = round(rc.projection.bm25_pos, 4) if rc.projection.bm25_pos else 0.0
            item["bm25_raw"] = rc.projection.bm25_raw
            item["relevance_score"] = rc.overall_score
            item["score_breakdown"] = rc.score_breakdown
            formatted_jobs.append(item)
    else:
        effective_sql_sort = (
            ("relevance" if has_positive_query else "newest")
            if sort_by in ("best_match", "relevance")
            else sort_by
        )
        search_res = search_backend.search(
            db,
            parsed_query=parsed_query,
            filters=search_filters,
            sort_by=effective_sql_sort,
            limit=page_size,
            offset=offset,
        )
        fallback_used = fallback_used or search_res.fallback_used

        # If SQL sort + exact query has 0 results, also try typo fallback cleanly
        if (
            has_positive_query
            and search_res.total < 1
            and offset == 0
        ):
            existing_cands, _ = search_backend.fetch_candidates(
                db, parsed_query=parsed_query, filters=search_filters
            )
            fuzzy_res = run_fuzzy_fallback(
                db,
                search_backend,
                parsed_query,
                filters=search_filters,
                existing_candidates=existing_cands,
                min_results=1,
            )
            if fuzzy_res.fuzzy_used and len(fuzzy_res.candidates) > len(existing_cands):
                fuzzy_used = True
                trigram_used = fuzzy_res.trigram_used
                corrected_query = fuzzy_res.corrected_text
                cands = list(fuzzy_res.candidates)
                rank_parsed = parse_search_query(corrected_query) if corrected_query else parsed_query
                if effective_sql_sort in ("best_match", "relevance"):
                    ranked_all = rank_candidates(
                        cands,
                        parsed_query=rank_parsed,
                        intent=intent_obj,
                        candidate_ctx=candidate_ctx,
                        detail_limit=offset + page_size,
                    )
                    total = len(ranked_all)
                    page_ranked_fuzzy = ranked_all[offset : offset + page_size]
                    slice_cands = [rc.projection for rc in page_ranked_fuzzy]
                    ranked_page = {rc.projection.id: rc for rc in page_ranked_fuzzy}
                else:
                    if sort_by == "oldest":
                        cands.sort(key=lambda c: c.posted_at or "")
                    elif sort_by == "company":
                        cands.sort(key=lambda c: (c.company_name or "").lower())
                    elif sort_by == "location":
                        cands.sort(key=lambda c: (c.location or "").lower())
                    else:
                        cands.sort(key=lambda c: c.posted_at or "", reverse=True)
                    total = len(cands)
                    slice_cands = cands[offset : offset + page_size]
                    ranked_page = {
                        rc.projection.id: rc
                        for rc in rank_candidates(
                            slice_cands,
                            parsed_query=rank_parsed,
                            intent=intent_obj,
                            candidate_ctx=candidate_ctx,
                        )
                    }
                page_ids = [c.id for c in slice_cands]
                page_rows = (
                    db.query(JobListingModel).filter(JobListingModel.id.in_(page_ids)).all()
                    if page_ids
                    else []
                )
                row_map = {j.id: j for j in page_rows}
                formatted_jobs = []
                for c in slice_cands:
                    job_row = row_map.get(c.id)
                    if not job_row:
                        continue
                    rc = ranked_page.get(c.id)
                    pre_report = (
                        _build_ranked_match_report(rc, candidate_ctx)
                        if (rc and candidate_ctx is not None)
                        else None
                    )
                    item = _format_job_model(
                        job_row,
                        resume_doc=resume_doc,
                        profile_record=profile_record,
                        preferences_record=preferences_record,
                        target_role=active_resume.get("target_role") if active_resume else None,
                        precomputed_match_report=pre_report,
                    )
                    item["search_score"] = round(c.bm25_pos, 4) if c.bm25_pos else 0.0
                    item["bm25_raw"] = c.bm25_raw
                    if rc:
                        item["relevance_score"] = rc.overall_score
                        item["score_breakdown"] = rc.score_breakdown
                    formatted_jobs.append(item)
            else:
                total = search_res.total
                formatted_jobs = []
        else:
            total = search_res.total
            formatted_jobs = []

        if not formatted_jobs and search_res.job_ids and not fuzzy_used:
            page_rows = (
                db.query(JobListingModel).filter(JobListingModel.id.in_(search_res.job_ids)).all()
            )
            row_map = {j.id: j for j in page_rows}
            ordered_items = [row_map[jid] for jid in search_res.job_ids if jid in row_map]
            page_projs = [
                _job_to_projection(
                    j,
                    bm25_pos=search_res.normalized_scores.get(j.id, 0.0),
                    bm25_raw=search_res.raw_bm25.get(j.id, 0.0),
                )
                for j in ordered_items
            ]
            ranked_page = {
                rc.projection.id: rc
                for rc in rank_candidates(
                    page_projs,
                    parsed_query=parsed_query,
                    intent=intent_obj,
                    candidate_ctx=candidate_ctx,
                )
            }
            for j in ordered_items:
                rc = ranked_page.get(j.id)
                pre_report = (
                    _build_ranked_match_report(rc, candidate_ctx)
                    if (rc and candidate_ctx is not None)
                    else None
                )
                item = _format_job_model(
                    j,
                    resume_doc=resume_doc,
                    profile_record=profile_record,
                    preferences_record=preferences_record,
                    target_role=active_resume.get("target_role") if active_resume else None,
                    precomputed_match_report=pre_report,
                )
                if j.id in search_res.normalized_scores:
                    item["search_score"] = search_res.normalized_scores[j.id]
                    item["bm25_raw"] = search_res.raw_bm25[j.id]
                if rc:
                    item["relevance_score"] = rc.overall_score
                    item["score_breakdown"] = rc.score_breakdown
                formatted_jobs.append(item)

    total_pages = max(1, (total + page_size - 1) // page_size) if total > 0 else 0

    return {
        "jobs": formatted_jobs,
        "results": formatted_jobs,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "active_resume": active_resume,
        "user_resumes": user_resumes,
        "facets": cached_facets,
        "rank_status_token": "rank_sync_completed",
        "interpreted_intent": interpreted_intent,
        "applied_filter": bool(search_filters.exclude_applied),
        "search_meta": {
            "backend": search_backend.name,
            "fallback_used": fallback_used,
            "fuzzy_used": fuzzy_used,
            "trigram_used": trigram_used,
            "corrected_query": corrected_query,
            "retrieval_scope": "full_database",
            "parsed_warnings": parsed_query.warnings if parsed_query else [],
        },
    }


@router.get("/feed")
def get_jobs_feed(
    query: Optional[str] = Query(None),
    company: Optional[str] = Query(None),
    companies: Optional[List[str]] = Query(None),
    excluded_companies: Optional[List[str]] = Query(None),
    location: Optional[str] = Query(None),
    locations: Optional[List[str]] = Query(None),
    country: Optional[str] = Query(None),
    countries: Optional[List[str]] = Query(None),
    states: Optional[List[str]] = Query(None),
    remote_only: Optional[bool] = Query(False),
    workplace_type: Optional[str] = Query(None),
    workplace_types: Optional[List[str]] = Query(None),
    experience_level: Optional[str] = Query(None),
    experience_levels: Optional[List[str]] = Query(None),
    employment_type: Optional[str] = Query(None),
    employment_types: Optional[List[str]] = Query(None),
    source: Optional[str] = Query(None),
    sources: Optional[List[str]] = Query(None),
    function_ids: Optional[List[str]] = Query(None),
    industry_ids: Optional[List[str]] = Query(None),
    posted_within_days: Optional[int] = Query(None, ge=1, le=365),
    posted_after: Optional[str] = Query(None),
    posted_before: Optional[str] = Query(None),
    min_salary: Optional[float] = Query(None),
    max_salary: Optional[float] = Query(None),
    is_paid: Optional[bool] = Query(None),
    internship_duration: Optional[str] = Query(None),
    degree_requirements: Optional[List[str]] = Query(None),
    graduation_batch: Optional[str] = Query(None),
    visa_sponsorship: Optional[bool] = Query(None),
    strict_filters: bool = Query(False),
    exclude_applied: bool = Query(False),
    sort_by: Optional[str] = Query("best_match"),
    resume_id: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(15, ge=1, le=100),
    user: Optional[UserSession] = Depends(get_current_user_optional)
):
    search_filters = SearchFilters(
        remote_only=bool(remote_only),
        workplace_type=workplace_type,
        workplace_types=_split_multi_param(workplace_types),
        country=country,
        countries=_split_multi_param(countries),
        states=_split_multi_param(states),
        location=location,
        locations=_split_multi_param(locations),
        company=company,
        companies=_split_multi_param(companies),
        excluded_companies=_split_multi_param(excluded_companies),
        experience_level=experience_level,
        experience_levels=_split_multi_param(experience_levels),
        employment_type=employment_type,
        employment_types=_split_multi_param(employment_types),
        source=source,
        sources=_split_multi_param(sources),
        function_ids=_split_multi_param(function_ids),
        industry_ids=_split_multi_param(industry_ids),
        posted_within_days=posted_within_days,
        posted_after=posted_after,
        posted_before=posted_before,
        min_salary=min_salary,
        max_salary=max_salary,
        is_paid=is_paid,
        internship_duration=internship_duration,
        degree_requirements=_split_multi_param(degree_requirements),
        graduation_batch=graduation_batch,
        visa_sponsorship=visa_sponsorship,
        strict_filters=strict_filters,
        exclude_applied=exclude_applied,
    )
    with SessionLocal() as db:
        return _execute_job_search(
            db,
            query=query,
            search_filters=search_filters,
            sort_by=sort_by or "best_match",
            resume_id=resume_id,
            page=page,
            page_size=page_size,
            user=user,
        )


@router.post("/search")
def search_jobs_structured(
    req: JobSearchRequest,
    user: Optional[UserSession] = Depends(get_current_user_optional),
):
    """Structured Simplify-style search endpoint supporting multi-value filters and query syntax."""
    page = max(1, req.page)
    page_size = min(100, max(1, req.page_size))
    search_filters = SearchFilters(
        remote_only=bool(req.remote_only),
        workplace_type=req.workplace_type,
        workplace_types=req.workplace_types,
        country=req.country,
        countries=req.countries,
        states=req.states,
        location=req.location,
        locations=req.locations,
        company=req.company,
        companies=req.companies,
        excluded_companies=req.excluded_companies,
        experience_level=req.experience_level,
        experience_levels=req.experience_levels,
        employment_type=req.employment_type,
        employment_types=req.employment_types,
        source=req.source,
        sources=req.sources,
        function_ids=req.function_ids,
        industry_ids=req.industry_ids,
        posted_within_days=req.posted_within_days,
        posted_after=req.posted_after,
        posted_before=req.posted_before,
        min_salary=req.min_salary,
        max_salary=req.max_salary,
        is_paid=req.is_paid,
        internship_duration=req.internship_duration,
        degree_requirements=req.degree_requirements,
        graduation_batch=req.graduation_batch,
        visa_sponsorship=req.visa_sponsorship,
        strict_filters=req.strict_filters,
        exclude_applied=req.exclude_applied,
    )
    with SessionLocal() as db:
        return _execute_job_search(
            db,
            query=req.query,
            search_filters=search_filters,
            sort_by=req.sort_by or "best_match",
            resume_id=req.resume_id,
            page=page,
            page_size=page_size,
            user=user,
        )


@router.get("/taxonomy")
def get_jobs_taxonomy(response: Response):
    """Returns centralized job function, industry, and filter option catalogs."""
    response.headers["Cache-Control"] = "public, max-age=300"
    return {
        "functions": [{"id": k, "label": v} for k, v in FUNCTION_CATALOG.items()],
        "industries": [{"id": k, "label": v} for k, v in INDUSTRY_CATALOG.items()],
        "experience_levels": ["INTERNSHIP", "ENTRY_LEVEL", "ASSOCIATE", "MID_LEVEL", "SENIOR", "LEAD", "DIRECTOR"],
        "employment_types": ["INTERNSHIP", "FULL_TIME", "PART_TIME", "CONTRACT", "CO_OP", "APPRENTICESHIP"],
        "workplace_types": ["REMOTE", "HYBRID", "ON_SITE"],
        "sort_options": ["best_match", "relevance", "newest", "oldest", "company", "location", "salary_high"],
    }

@router.get("/detail/{job_id}")
def get_job_detail(
    job_id: str,
    resume_id: Optional[str] = Query(None),
    user: Optional[UserSession] = Depends(get_current_user_optional)
):
    with SessionLocal() as db:
        job = db.query(JobListingModel).filter(JobListingModel.id == job_id).first()
        if not job:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")

        resume_doc = None
        profile_record = None
        target_role = None
        ledger = None

        if user:
            prof = db.query(UserProfileModel).filter(UserProfileModel.user_id == user.id).first()
            if prof:
                profile_record = {"name": prof.name, "title": prof.title, "location": prof.location, "bio": prof.bio}

            user_resumes = db.query(ResumeModel).filter(ResumeModel.user_id == user.id).all()
            target_res = None
            if resume_id:
                target_res = next((r for r in user_resumes if r.id == resume_id), None)
            if not target_res:
                target_res = next((r for r in user_resumes if r.is_primary), None)
            if not target_res and user_resumes:
                target_res = user_resumes[0]

            if target_res and isinstance(target_res.document, dict):
                resume_doc = target_res.document
                target_role = target_res.target_role
                ledger = build_evidence_ledger(user.id, resume_record={"document": resume_doc}, profile_record=profile_record)

        formatted = _format_job_model(job, resume_doc, profile_record=profile_record, target_role=target_role, ledger=ledger)

        # Similar active jobs
        similar = db.query(JobListingModel).filter(
            JobListingModel.id != job.id,
            JobListingModel.is_active == True,
            or_(
                JobListingModel.company_name == job.company_name,
                JobListingModel.workplace_type == job.workplace_type
            )
        ).limit(4).all()

        return {
            "job": formatted,
            "similar_jobs": [_format_job_model(s, resume_doc, profile_record=profile_record, target_role=target_role, ledger=ledger) for s in similar]
        }


@router.post("/sync")
def trigger_job_sync(
    req: Optional[SyncJobsRequest] = None,
    user: UserSession = Depends(get_current_user_required)
):
    _verify_admin_access(user)
    with SessionLocal() as db:
        if req and req.source and req.source.lower().strip() == "linkedin":
            if not settings.jobs.LINKEDIN_CONNECTOR_ENABLED:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="LinkedIn connector is disabled (LINKEDIN_CONNECTOR_ENABLED=false)."
                )
            res = job_discovery_service.sync_linkedin_feed(db)
            invalidate_jobs_facets_cache()
            return {"status": "completed", "result": res}
        if req and req.company_id:
            comp = db.query(CompanyRegistryModel).filter(CompanyRegistryModel.id == req.company_id).first()
            if not comp:
                raise HTTPException(status_code=404, detail="Company not found")
            res = job_discovery_service.sync_company(db, comp)
            invalidate_jobs_facets_cache()
            return {"status": "completed", "result": res}
        else:
            res = job_discovery_service.sync_all_registered_companies(db)
            invalidate_jobs_facets_cache()
            return {"status": "completed", "result": res}


@router.post("/search/rebuild")
def rebuild_jobs_search_index(user: UserSession = Depends(get_current_user_required)):
    """Admin endpoint to idempotently rebuild the job search index."""
    _verify_admin_access(user)
    with SessionLocal() as db:
        result = rebuild_search_index(db)
        invalidate_jobs_facets_cache()
        return result


@router.post("/search/backfill")
def backfill_jobs_taxonomy(user: UserSession = Depends(get_current_user_required)):
    """Admin endpoint to idempotently backfill Phase 3 taxonomy and metadata fields."""
    _verify_admin_access(user)
    with SessionLocal() as db:
        res = backfill_job_metadata(db)
        invalidate_jobs_facets_cache()
        return res


@router.get("/connectors/health")
def get_connectors_health(user: UserSession = Depends(get_current_user_required)):
    """Admin endpoint reporting per-connector sync health, rate limits, errors, and supply."""
    _verify_admin_access(user)
    with SessionLocal() as db:
        return job_discovery_service.get_connector_health(db)


@router.post("/dedup")
def run_jobs_deduplication(
    dry_run: bool = Query(True),
    user: UserSession = Depends(get_current_user_required),
):
    """Admin endpoint to preview (dry_run=true) or apply (dry_run=false) cross-source deduplication."""
    _verify_admin_access(user)
    with SessionLocal() as db:
        res = deduplicate_job_listings(db, dry_run=dry_run)
        if not dry_run:
            invalidate_jobs_facets_cache()
        return res


@router.post("/dedup/restore")
def restore_jobs_deduplication(
    merge_batch_id: Optional[str] = Query(None),
    loser_id: Optional[str] = Query(None),
    revert_all: bool = Query(False),
    user: UserSession = Depends(get_current_user_required),
):
    """Admin endpoint to safely reverse cross-source dedup merges via durable audit snapshots."""
    _verify_admin_access(user)
    clean_batch = (merge_batch_id or "").strip() or None
    clean_loser = (loser_id or "").strip() or None
    selected_modes = int(clean_batch is not None) + int(clean_loser is not None) + int(bool(revert_all))
    if selected_modes == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit restore target required: specify merge_batch_id, loser_id, or revert_all=true.",
        )
    if selected_modes > 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Conflicting restore selectors: provide only one of merge_batch_id, loser_id, or revert_all=true.",
        )
    if clean_batch and len(clean_batch) > 64:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid merge_batch_id length.")
    if clean_loser and len(clean_loser) > 64:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid loser_id length.")

    with SessionLocal() as db:
        res = restore_dedup_merge(
            db,
            merge_batch_id=clean_batch,
            loser_id=clean_loser,
            revert_all=bool(revert_all),
        )
        invalidate_jobs_facets_cache()
        return res

@router.get("/companies")
def get_registered_companies():
    with SessionLocal() as db:
        comps = list_companies(db, active_only=False)
        return {
            "companies": [
                {
                    "id": c.id,
                    "name": c.name,
                    "ats_provider": c.ats_provider,
                    "ats_board_token": c.ats_board_token,
                    "career_page_url": c.career_page_url,
                    "country": c.country,
                    "status": c.status,
                    "last_successful_sync": c.last_successful_sync,
                    "is_active": c.is_active
                }
                for c in comps
            ],
            "total": len(comps)
        }

@router.post("/companies")
def register_new_company(
    req: CompanyRegistrationRequest,
    user: UserSession = Depends(get_current_user_required)
):
    _verify_admin_access(user)
    with SessionLocal() as db:
        provider = req.ats_provider
        board_token = req.ats_board_token

        if not provider or not board_token:
            detected = detect_ats_from_career_url(req.career_page_url or "")
            if detected:
                provider, board_token = detected
            else:
                raise HTTPException(
                    status_code=400,
                    detail="Could not automatically detect ATS provider. Please provide ats_provider and ats_board_token."
                )

        try:
            comp = register_company(
                db=db,
                name=req.name,
                ats_provider=provider,
                ats_board_token=board_token,
                career_page_url=req.career_page_url,
                website_url=req.website_url,
                country=req.country or "India"
            )
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

        # Attempt immediate synchronization
        sync_result = job_discovery_service.sync_company(db, comp)
        return {
            "company": {
                "id": comp.id,
                "name": comp.name,
                "ats_provider": comp.ats_provider,
                "ats_board_token": comp.ats_board_token
            },
            "sync_result": sync_result
        }

@router.post("/verify/{job_id}")
def verify_job_endpoint(
    job_id: str,
    user: UserSession = Depends(get_current_user_required)
):
    with SessionLocal() as db:
        res = job_discovery_service.verify_job_status(db, job_id)
        return res

@router.get("/rank-status/{job_id}")
def get_rank_status(
    job_id: str,
    resume_id: Optional[str] = "primary",
    user: Optional[UserSession] = Depends(get_current_user_optional)
):
    with SessionLocal() as db:
        job = db.query(JobListingModel).filter(JobListingModel.id == job_id).first()
        if not job:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")

        resume_doc = None
        if user:
            res = db.query(ResumeModel).filter(ResumeModel.user_id == user.id, ResumeModel.is_primary == True).first()
            if not res:
                res = db.query(ResumeModel).filter(ResumeModel.user_id == user.id).first()
            if res and isinstance(res.document, dict):
                resume_doc = res.document
        
        if resume_doc:
            report = job_discovery_service.calculate_resume_job_match(resume_doc, job)
            return {
                "status": "completed",
                "job_id": job_id,
                "resume_id": resume_id,
                "match_percentage": report["match_percentage"],
                "top_aligned_skills": report["matched_skills"][:3],
                "match_report": report
            }
        return {
            "status": "no_resume",
            "job_id": job_id,
            "resume_id": resume_id,
            "match_percentage": None,
            "top_aligned_skills": (job.required_skills or [])[:3],
            "message": "Upload or select a resume to calculate fit score."
        }

def _app_to_dict(a: JobApplicationModel) -> Dict[str, Any]:
    return {
        "id": a.id,
        "user_id": a.user_id,
        "job_id": a.job_id,
        "title": a.title,
        "company": a.company,
        "location": a.location or "Remote",
        "salary_range": a.salary_range or "Competitive",
        "stage": a.stage,
        "match_percentage": a.match_percentage,
        "applied_date": a.applied_date,
        "notes": a.notes or "",
        "next_step": a.next_step or "Initial prep",
        "next_step_date": a.next_step_date
    }

def _search_to_dict(s: SavedSearchModel) -> Dict[str, Any]:
    return {
        "id": s.id,
        "user_id": s.user_id,
        "name": s.name,
        "query": s.query,
        "is_remote": s.is_remote,
        "created_at": s.created_at
    }

@router.get("/applications")
def list_applications(user: UserSession = Depends(get_current_user_required)):
    with SessionLocal() as db:
        apps = db.query(JobApplicationModel).filter(JobApplicationModel.user_id == user.id).all()
        user_apps = [_app_to_dict(a) for a in apps]

    return {
        "applications": user_apps,
        "stages": ["saved", "applied", "interview", "offer", "rejected"],
        "counts": {
            "saved": len([a for a in user_apps if a["stage"] == "saved"]),
            "applied": len([a for a in user_apps if a["stage"] == "applied"]),
            "interview": len([a for a in user_apps if a["stage"] == "interview"]),
            "offer": len([a for a in user_apps if a["stage"] == "offer"]),
            "rejected": len([a for a in user_apps if a["stage"] == "rejected"])
        }
    }

@router.post("/applications")
def create_application(req: CreateApplicationRequest, user: UserSession = Depends(get_current_user_required)):
    app_id = f"app_{uuid.uuid4().hex[:8]}"
    applied_d = datetime.now(timezone.utc).strftime("%Y-%m-%d") if req.stage == "applied" else None
    
    with SessionLocal() as db:
        new_app = JobApplicationModel(
            id=app_id,
            user_id=user.id,
            job_id=req.job_id or f"custom_{uuid.uuid4().hex[:6]}",
            title=req.title,
            company=req.company,
            location=req.location or "Remote",
            salary_range=req.salary_range or "Competitive",
            stage=req.stage or "saved",
            match_percentage=req.match_percentage or 85,
            applied_date=applied_d,
            notes=req.notes or "",
            next_step="Initial prep",
            next_step_date=None,
            created_at=datetime.now(timezone.utc).isoformat()
        )
        db.add(new_app)
        db.commit()
        res = _app_to_dict(new_app)

    return res

@router.patch("/applications/{application_id}")
def update_application(
    application_id: str,
    req: UpdateApplicationRequest,
    user: UserSession = Depends(get_current_user_required)
):
    with SessionLocal() as db:
        app = db.query(JobApplicationModel).filter(
            JobApplicationModel.id == application_id,
            JobApplicationModel.user_id == user.id
        ).first()

        if not app:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")
            
        if req.stage:
            app.stage = req.stage
            if req.stage == "applied" and not app.applied_date:
                app.applied_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if req.notes is not None:
            app.notes = req.notes
        if req.next_step is not None:
            app.next_step = req.next_step
        if req.next_step_date is not None:
            app.next_step_date = req.next_step_date
            
        db.commit()
        res = _app_to_dict(app)

    return res

@router.delete("/applications/{application_id}")
def delete_application(application_id: str, user: UserSession = Depends(get_current_user_required)):
    with SessionLocal() as db:
        app = db.query(JobApplicationModel).filter(
            JobApplicationModel.id == application_id,
            JobApplicationModel.user_id == user.id
        ).first()

        if not app:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")
        
        db.delete(app)
        db.commit()

    return {"status": "deleted", "id": application_id}

@router.get("/saved-searches")
def get_saved_searches(user: UserSession = Depends(get_current_user_required)):
    with SessionLocal() as db:
        searches = db.query(SavedSearchModel).filter(SavedSearchModel.user_id == user.id).all()
        user_searches = [_search_to_dict(s) for s in searches]
    return {"saved_searches": user_searches}

@router.post("/saved-searches")
def add_saved_search(req: SavedSearchRequest, user: UserSession = Depends(get_current_user_required)):
    search_id = f"search_{uuid.uuid4().hex[:6]}"
    with SessionLocal() as db:
        item = SavedSearchModel(
            id=search_id,
            user_id=user.id,
            name=req.name,
            query=req.query,
            is_remote=req.is_remote or False,
            created_at=datetime.now(timezone.utc).strftime("%Y-%m-%d")
        )
        db.add(item)
        db.commit()
        res = _search_to_dict(item)

    return res
