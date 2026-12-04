import uuid
import re
import copy
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Depends, status, Request
from pydantic import BaseModel

from api.config import settings
from api.auth import get_current_user_required, require_verified_email
from api.schemas import UserSession
import api.repositories.resumes as resumes_repo
from api.resumes import RESUMES_DB
from api.ownership import get_owned_resume_or_404
from api.layout_engine import compute_ats_score
from api.db import SessionLocal
from api.models import (
    TailorReviewModel,
    TailorEventModel,
    CandidateFactsModel,
    UserProfileModel,
    CoverLetterModel,
    AIProviderSettingModel,
    ResumeModel,
    TailoredResumeModel,
)
from api.crypto import encrypt_credential, decrypt_credential, mask_credential
from api.ai.schemas import (
    AIProviderConfig,
    ProviderHealthResponse,
    JobDescriptionAnalysis,
    ResumeMatchReport,
    TailoringPlanResponse,
    TailorSuggestion,
    FactVerificationResult,
    CoverLetterRequest,
    CoverLetterResponse,
)
from api.ai.providers.factory import get_provider, check_all_providers
from api.ai.providers.base import ProviderError
from api.ai.evidence import build_evidence_ledger
from api.ai.job_analyzer import analyze_job_description
from api.ai.matcher import match_resume_to_job
from api.ai.tailor_engine import generate_tailoring_plan
from api.ai.fact_checker import verify_candidate_claim
from api.ai.cover_letter import generate_cover_letter
from api.ai.privacy import require_ai_consent, record_ai_usage, strip_pii_from_text

router = APIRouter(prefix="/api/v3/tailor", tags=["Tailoring"])

# In-memory store for tailoring reviews and events (isolated by user_id)
TAILOR_REVIEWS_DB: Dict[str, Dict[str, Any]] = {}
TAILOR_EVENTS_DB: List[Dict[str, Any]] = []

class ReadWordsRequest(BaseModel):
    job_description: str
    resume_id: Optional[str] = "primary"

class TailorPlanRequest(BaseModel):
    job_description: str
    job_title: Optional[str] = "Target Role"
    company_name: Optional[str] = "Target Company"
    resume_id: Optional[str] = "primary"

class TailorEventRequest(BaseModel):
    review_id: str
    action: str
    line_id: str
    original_text: str
    new_text: Optional[str] = None
    reason: Optional[str] = None

class ApplyTailoringRequest(BaseModel):
    review_id: str
    title: Optional[str] = None
    accepted_changes: List[Dict[str, Any]]

class VerifyClaimRequest(BaseModel):
    claim: str
    resume_id: Optional[str] = "primary"

class TailorAndAttachRequest(BaseModel):
    resume_id: Optional[str] = "primary"
    job_description: str
    job_title: Optional[str] = "Target Role"
    company_name: Optional[str] = "Target Company"
    accepted_changes: Optional[List[Dict[str, Any]]] = None
    target_format: Optional[str] = "docx"


def _get_user_ai_config(db, user_id: str) -> AIProviderConfig:
    setting = db.query(AIProviderSettingModel).filter(AIProviderSettingModel.user_id == user_id).first()
    if setting:
        raw_key = None
        if setting.api_key_encrypted:
            try:
                raw_key = decrypt_credential(setting.api_key_encrypted)
            except Exception:
                raw_key = None

        raw_backup_key = None
        if getattr(setting, "api_key_backup_encrypted", None):
            try:
                raw_backup_key = decrypt_credential(setting.api_key_backup_encrypted)
            except Exception:
                raw_backup_key = None

        return AIProviderConfig(
            provider=setting.provider,
            model=setting.model,
            base_url=setting.base_url,
            api_key=raw_key,
            api_key_backup=raw_backup_key,
            temperature=setting.temperature,
            timeout_seconds=setting.timeout_seconds
        )

    # If no DB override, resolve from application settings
    prov = (getattr(settings, "LLM_PROVIDER", None) or "freeflow").lower()
    if prov not in ("freeflow", "ollama", "gemini", "openai_compatible", "openai", "mock", "openrouter", "huggingface"):
        prov = "freeflow"

    model = getattr(settings, "LLM_MODEL", None)
    base_url = None
    api_key = None
    api_key_backup = None

    if prov == "openrouter":
        model = model or settings.OPENROUTER_MODEL
        base_url = settings.OPENROUTER_BASE_URL
        api_key = settings.OPENROUTER_API_KEY
        api_key_backup = settings.OPENROUTER_API_KEY_BACKUP
    elif prov == "huggingface":
        api_key = settings.HUGGINGFACE_API_KEY
        api_key_backup = settings.HUGGINGFACE_API_KEY_BACKUP
    elif prov in ("openai", "openai_compatible"):
        api_key = getattr(settings, "OPENAI_API_KEY", None)
    elif prov == "gemini":
        api_key = getattr(settings, "GEMINI_API_KEY", None)
    elif prov == "freeflow":
        base_url = settings.FREEFLOW_API_URL

    return AIProviderConfig(
        provider=prov,
        model=model,
        base_url=base_url,
        api_key=api_key,
        api_key_backup=api_key_backup
    )


def _get_user_evidence(db, user_id: str, resume_record: Optional[Dict[str, Any]] = None):
    facts_model = db.query(CandidateFactsModel).filter(CandidateFactsModel.user_id == user_id).first()
    profile_model = db.query(UserProfileModel).filter(UserProfileModel.user_id == user_id).first()

    facts_dict = facts_model.facts if facts_model else {}
    profile_dict = {
        "name": profile_model.name,
        "title": profile_model.title,
        "bio": profile_model.bio
    } if profile_model else {}

    return build_evidence_ledger(
        user_id=user_id,
        resume_record=resume_record,
        facts_record=facts_dict,
        profile_record=profile_dict
    )


# =========================================================================
# PROVIDER MANAGEMENT ENDPOINTS
# =========================================================================
@router.get("/providers/health")
def get_providers_health(user: UserSession = Depends(get_current_user_required)):
    """Check connectivity and discover models across all configured providers."""
    return {"providers": check_all_providers()}

@router.get("/providers/config")
def get_provider_config(user: UserSession = Depends(get_current_user_required)):
    """Get active user provider settings without exposing sensitive credentials."""
    with SessionLocal() as db:
        cfg = _get_user_ai_config(db, user.id)
        setting = db.query(AIProviderSettingModel).filter(AIProviderSettingModel.user_id == user.id).first()
        redacted = setting.api_key_redacted if (setting and setting.api_key_redacted) else (mask_credential(cfg.api_key) if cfg.api_key else None)
        redacted_backup = setting.api_key_backup_redacted if (setting and getattr(setting, "api_key_backup_redacted", None)) else (mask_credential(cfg.api_key_backup) if cfg.api_key_backup else None)

        return {
            "provider": cfg.provider,
            "model": cfg.model,
            "base_url": cfg.base_url,
            "temperature": cfg.temperature,
            "timeout_seconds": cfg.timeout_seconds,
            "has_api_key": bool(cfg.api_key),
            "api_key_redacted": redacted,
            "has_api_key_backup": bool(cfg.api_key_backup),
            "api_key_backup_redacted": redacted_backup
        }

@router.post("/providers/config")
@router.put("/providers/config")
def update_provider_config(req: AIProviderConfig, user: UserSession = Depends(get_current_user_required)):
    """Update active user provider settings securely with encrypted key storage."""
    with SessionLocal() as db:
        setting = db.query(AIProviderSettingModel).filter(AIProviderSettingModel.user_id == user.id).first()
        if not setting:
            setting = AIProviderSettingModel(user_id=user.id)
            db.add(setting)

        setting.provider = req.provider
        setting.model = req.model
        setting.base_url = req.base_url

        # Handle Primary API key encryption safely
        if req.api_key and req.api_key.strip():
            key_val = req.api_key.strip()
            if key_val in ("__CLEAR__", "__DELETE__"):
                setting.api_key_encrypted = None
                setting.api_key_redacted = None
            elif not ("..." in key_val or key_val == "***"):
                # New raw key provided: encrypt at rest and store redacted mask
                setting.api_key_encrypted = encrypt_credential(key_val)
                setting.api_key_redacted = mask_credential(key_val)
            # If masked value submitted, preserve existing encrypted credential without overwriting!
        elif req.api_key == "":
            pass

        # Handle Backup API key encryption safely
        if req.api_key_backup and req.api_key_backup.strip():
            backup_val = req.api_key_backup.strip()
            if backup_val in ("__CLEAR__", "__DELETE__"):
                setting.api_key_backup_encrypted = None
                setting.api_key_backup_redacted = None
            elif not ("..." in backup_val or backup_val == "***"):
                setting.api_key_backup_encrypted = encrypt_credential(backup_val)
                setting.api_key_backup_redacted = mask_credential(backup_val)
        elif req.api_key_backup == "":
            pass

        setting.temperature = req.temperature
        setting.timeout_seconds = req.timeout_seconds
        db.commit()

        return {
            "status": "updated",
            "provider": setting.provider,
            "model": setting.model,
            "base_url": setting.base_url,
            "temperature": setting.temperature,
            "timeout_seconds": setting.timeout_seconds,
            "has_api_key": bool(setting.api_key_encrypted),
            "api_key_redacted": setting.api_key_redacted,
            "has_api_key_backup": bool(getattr(setting, "api_key_backup_encrypted", None)),
            "api_key_backup_redacted": getattr(setting, "api_key_backup_redacted", None)
        }

@router.post("/providers/test")
def test_provider_connection(
    config: Optional[AIProviderConfig] = None,
    _verified: UserSession = Depends(require_verified_email),
    user: UserSession = Depends(require_ai_consent),
):
    """Test roundtrip completion on specified or active provider."""
    p = get_provider(config)
    health = p.health()
    if health.status == "offline":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Provider '{p.name}' is offline: {health.message}"
        )
    try:
        reply = p.generate(prompt="Respond with the single word: OK", max_tokens=10)
        with SessionLocal() as db:
            record_ai_usage(db, user.id, "/api/v3/tailor/providers/test", p.name, getattr(p, "model", None), pii_minimized=True)
        return {
            "status": "success",
            "provider": p.name,
            "health": health,
            "response": str(reply).strip()
        }
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Provider '{p.name}' failed test completion: {e}"
        )


def _resolve_target_resume(db, user: Any, target_resume_id: Optional[str]):
    from api.models import UserModel
    if isinstance(user, str):
        u = db.query(UserModel).filter(UserModel.id == user).first()
        user_sess = UserSession(
            id=user,
            email=u.email if u else f"{user}@example.com",
            role=u.role if u else "user",
            created_at=getattr(u, "created_at", None) or "2026-11-28T00:00:00Z"
        )
    else:
        user_sess = user
    try:
        r = get_owned_resume_or_404(target_resume_id or "primary", user_sess, db)
        return r.get("id") or getattr(r, "id", target_resume_id), r
    except HTTPException:
        return None, None


# =========================================================================
# JOB ANALYSIS & MATCHING ENDPOINTS
# =========================================================================
@router.post("/analyze-job", response_model=JobDescriptionAnalysis)
def analyze_job(
    req: ReadWordsRequest,
    _verified: UserSession = Depends(require_verified_email),
    user: UserSession = Depends(require_ai_consent),
):
    """Extract structured requirements, skills, experience, and responsibilities from a job description."""
    with SessionLocal() as db:
        p_cfg = _get_user_ai_config(db, user.id)
        p = get_provider(p_cfg)
        analysis = analyze_job_description(req.job_description, provider=p)
        record_ai_usage(
            db,
            user.id,
            "/api/v3/tailor/analyze-job",
            analysis.provider_used or p.name,
            analysis.model_used,
            pii_minimized=True,
        )
        return analysis

@router.post("/match", response_model=ResumeMatchReport)
def match_resume(
    req: ReadWordsRequest,
    _verified: UserSession = Depends(require_verified_email),
    user: UserSession = Depends(require_ai_consent),
):
    """Compute evidence-grounded match between candidate claims and target job requirements."""
    with SessionLocal() as db:
        resolved_id, resume = _resolve_target_resume(db, user.id, req.resume_id)
        if not resume:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target resume not found.")
        p_cfg = _get_user_ai_config(db, user.id)
        ledger = _get_user_evidence(db, user.id, resume)

    p = get_provider(p_cfg)
    analysis = analyze_job_description(req.job_description, provider=p)
    report = match_resume_to_job(ledger, analysis, provider=p)
    with SessionLocal() as db:
        record_ai_usage(
            db,
            user.id,
            "/api/v3/tailor/match",
            report.provider_used or p.name,
            report.model_used,
            pii_minimized=True,
        )
    return report

@router.post("/read-words")
def read_words(
    req: ReadWordsRequest,
    _verified: UserSession = Depends(require_verified_email),
    user: UserSession = Depends(require_ai_consent),
):
    """
    Contract-compatible endpoint for frontend: returns match rate and keyword coverage.
    Grounded in candidate evidence ledger.
    """
    with SessionLocal() as db:
        resolved_id, resume = _resolve_target_resume(db, user.id, req.resume_id)
        if not resume:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target resume not found.")
        p_cfg = _get_user_ai_config(db, user.id)
        ledger = _get_user_evidence(db, user.id, resume)

    p = get_provider(p_cfg)
    analysis = analyze_job_description(req.job_description, provider=p)
    match_report = match_resume_to_job(ledger, analysis, provider=p)
    with SessionLocal() as db:
        record_ai_usage(
            db,
            user.id,
            "/api/v3/tailor/read-words",
            match_report.provider_used or p.name,
            match_report.model_used,
            pii_minimized=True,
        )

    matched_kw = [m.requirement for m in match_report.matched_requirements]
    missing_kw = match_report.missing_requirements

    return {
        "match_rate": match_report.overall_score,
        "total_keywords_found": len(analysis.important_keywords),
        "matched_keywords": matched_kw[:20],
        "missing_keywords": missing_kw[:20],
        "top_skills": analysis.required_skills[:10],
        "skill_gaps": match_report.skill_gaps,
        "provider_used": match_report.provider_used,
        "model_used": match_report.model_used,
        "fallback_activated": match_report.fallback_activated,
        "inference_source": match_report.inference_source,
        "fallback_reason": match_report.fallback_reason
    }


# =========================================================================
# EVIDENCE-GROUNDED TAILORING ENDPOINTS
# =========================================================================
@router.post("/plan")
def create_tailoring_plan(
    req: TailorPlanRequest,
    _verified: UserSession = Depends(require_verified_email),
    user: UserSession = Depends(require_ai_consent),
):
    """
    Generates contextual, evidence-grounded resume tailoring suggestions.
    Guarantees zero fabricated metrics, employers, or skills.
    """
    with SessionLocal() as db:
        resolved_id, resume = _resolve_target_resume(db, user.id, req.resume_id)
        if not resume:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target resume not found.")
        target_resume_id = resolved_id

        p_cfg = _get_user_ai_config(db, user.id)
        ledger = _get_user_evidence(db, user.id, resume)

    p = get_provider(p_cfg)
    analysis = analyze_job_description(req.job_description, provider=p)
    if req.job_title and req.job_title != "Target Role":
        analysis.job_title = req.job_title
    if req.company_name and req.company_name != "Target Company":
        analysis.company = req.company_name

    plan: TailoringPlanResponse = generate_tailoring_plan(
        resume_id=target_resume_id,
        resume_doc=resume.get("document", {}),
        ledger=ledger,
        analysis=analysis,
        provider=p
    )

    review_dict = plan.model_dump()
    review_dict["id"] = plan.review_id
    review_dict["user_id"] = user.id

    # Persist review session in SQLite
    with SessionLocal() as db:
        m = TailorReviewModel(
            id=plan.review_id,
            user_id=user.id,
            resume_id=target_resume_id,
            job_title=plan.job_title,
            company_name=plan.company_name,
            created_at=datetime.now(timezone.utc).isoformat(),
            total_suggestions=plan.total_suggestions,
            suggestions=[s.model_dump() for s in plan.suggestions],
            status="pending_review",
            events_count=0
        )
        db.add(m)
        record_ai_usage(
            db,
            user.id,
            "/api/v3/tailor/plan",
            plan.provider_used or p.name,
            plan.model_used,
            pii_minimized=True,
        )
        db.commit()

    TAILOR_REVIEWS_DB[plan.review_id] = review_dict
    return review_dict

@router.post("/events")
def log_tailor_event(event: TailorEventRequest, user: UserSession = Depends(get_current_user_required)):
    """Record individual human accept/reject decisions on tailoring suggestions."""
    event_id = f"evt_{uuid.uuid4().hex[:8]}"
    now_iso = datetime.now(timezone.utc).isoformat()
    
    with SessionLocal() as db:
        rev = db.query(TailorReviewModel).filter(
            TailorReviewModel.id == event.review_id,
            TailorReviewModel.user_id == user.id
        ).first()
        if not rev:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Review session not found.")

        evt = TailorEventModel(
            id=event_id,
            review_id=event.review_id,
            user_id=user.id,
            action=event.action,
            line_id=event.line_id,
            original_text=event.original_text,
            new_text=event.new_text,
            reason=event.reason,
            timestamp=now_iso
        )
        db.add(evt)
        rev.events_count = (rev.events_count or 0) + 1
        db.commit()

    return {"status": "ok", "event_id": event_id}

@router.get("/reviews")
def get_tailor_reviews(resume_id: Optional[str] = None, user: UserSession = Depends(get_current_user_required)):
    """List historical tailoring reviews for user."""
    with SessionLocal() as db:
        q = db.query(TailorReviewModel).filter(TailorReviewModel.user_id == user.id)
        if resume_id:
            q = q.filter(TailorReviewModel.resume_id == resume_id)
        reviews = q.order_by(TailorReviewModel.created_at.desc()).all()
        user_reviews = [{
            "id": r.id,
            "user_id": r.user_id,
            "resume_id": r.resume_id,
            "job_title": r.job_title,
            "company_name": r.company_name,
            "created_at": r.created_at,
            "total_suggestions": r.total_suggestions,
            "suggestions": r.suggestions,
            "status": r.status,
            "events_count": r.events_count,
            "tailored_resume_id": r.tailored_resume_id
        } for r in reviews]

    return {"reviews": user_reviews}

@router.post("/apply")
def apply_tailoring(req: ApplyTailoringRequest, user: UserSession = Depends(get_current_user_required)):
    """
    Applies human-approved suggestions transactionally.
    Clones the source resume into a tailored resume copy without altering the original.
    Supports both Phase 6C items/bullets and legacy blocks format.
    """
    with SessionLocal() as db:
        review_model = db.query(TailorReviewModel).filter(
            TailorReviewModel.id == req.review_id,
            TailorReviewModel.user_id == user.id
        ).first()
        if not review_model:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Review session not found.")
        source_res_id = review_model.resume_id
        job_t = review_model.job_title
        comp_n = review_model.company_name
        source_resume = get_owned_resume_or_404(source_res_id or "primary", user, db)
        
    new_doc = copy.deepcopy(source_resume.get("document", {}))
    change_map = {c["line_id"]: c["new_text"] for c in req.accepted_changes if "line_id" in c and "new_text" in c}
    
    # 1. Update modern Phase 6C structure (items -> bullets)
    for sec in new_doc.get("sections", []):
        sec_id = sec.get("id", "")
        for i_idx, item in enumerate(sec.get("items", [])):
            item_id = item.get("id", f"{sec_id}_item_{i_idx}")
            bullets = item.get("bullets", [])
            for b_idx in range(len(bullets)):
                line_id = f"{item_id}_b{b_idx}"
                if line_id in change_map:
                    bullets[b_idx] = change_map[line_id]

    # 2. Update legacy structure if present (blocks -> lines)
    for sec in new_doc.get("sections", []):
        for blk in sec.get("blocks", []):
            for line in blk.get("lines", []):
                lid = line.get("id")
                if lid in change_map:
                    line["text"] = change_map[lid]
                    if "rewrite" in line:
                        del line["rewrite"]
                        
    new_resume_id = f"res_{uuid.uuid4().hex[:8]}"
    tailored_title = req.title or f"Tailored: {job_t or 'Software Engineer'} @ {comp_n or 'Company'}"
    
    new_resume = {
        "id": new_resume_id,
        "user_id": user.id,
        "title": tailored_title,
        "ats_score": compute_ats_score(new_doc),
        "target_role": job_t or "Software Engineer",
        "target_company": comp_n or "Target",
        "version": 1,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "is_primary": False,
        "document": new_doc
    }
    
    with SessionLocal() as db:
        resumes_repo.create_resume(db, new_resume)
        rev = db.query(TailorReviewModel).filter(TailorReviewModel.id == req.review_id).first()
        if rev:
            rev.status = "applied"
            rev.tailored_resume_id = new_resume_id
            db.commit()
    
    return {
        "message": "Tailored resume created successfully",
        "resume_id": new_resume_id,
        "title": tailored_title,
        "ats_score": new_resume["ats_score"]
    }


# =========================================================================
# FACT VERIFICATION & COVER LETTER ENDPOINTS
# =========================================================================
@router.post("/verify-claim", response_model=FactVerificationResult)
def verify_claim(req: VerifyClaimRequest, user: UserSession = Depends(get_current_user_required)):
    """Classifies a candidate claim against verified evidence without automated upgrading."""
    with SessionLocal() as db:
        resume = get_owned_resume_or_404(req.resume_id or "primary", user, db)
        ledger = _get_user_evidence(db, user.id, resume)
    return verify_candidate_claim(req.claim, ledger)

@router.post("/cover-letter", response_model=CoverLetterResponse)
def create_cover_letter(
    req: CoverLetterRequest,
    _verified: UserSession = Depends(require_verified_email),
    user: UserSession = Depends(require_ai_consent),
):
    """Generates a role-specific cover letter using actual candidate evidence only."""
    with SessionLocal() as db:
        resume = get_owned_resume_or_404(req.resume_id or "primary", user, db)
        p_cfg = _get_user_ai_config(db, user.id)
        ledger = _get_user_evidence(db, user.id, resume)

    p = get_provider(p_cfg)
    analysis = analyze_job_description(req.job_description, provider=p)
    if req.job_title:
        analysis.job_title = req.job_title
    if req.company_name:
        analysis.company = req.company_name

    res: CoverLetterResponse = generate_cover_letter(
        ledger=ledger,
        analysis=analysis,
        tone=req.tone,
        length=req.length,
        provider=p
    )

    # Persist in database
    with SessionLocal() as db:
        cl_model = CoverLetterModel(
            id=res.id,
            user_id=user.id,
            job_title=res.job_title,
            company_name=res.recipient_company,
            tone=res.tone,
            length=res.length,
            content=res.content,
            paragraphs=res.paragraphs,
            grounded_claims=res.grounded_claims,
            created_at=res.created_at,
            updated_at=res.created_at
        )
        db.add(cl_model)
        record_ai_usage(
            db,
            user.id,
            "/api/v3/tailor/cover-letter",
            res.provider_used or p.name,
            res.model_used,
            pii_minimized=True,
        )
        db.commit()

    return res

@router.get("/cover-letters")
def list_cover_letters(user: UserSession = Depends(get_current_user_required)):
    """List historical grounded cover letters generated for user."""
    with SessionLocal() as db:
        records = db.query(CoverLetterModel).filter(CoverLetterModel.user_id == user.id).order_by(CoverLetterModel.created_at.desc()).all()
        return {
            "cover_letters": [{
                "id": cl.id,
                "job_title": cl.job_title,
                "company_name": cl.company_name,
                "tone": cl.tone,
                "length": cl.length,
                "content": cl.content,
                "paragraphs": cl.paragraphs,
                "grounded_claims": cl.grounded_claims,
                "created_at": cl.created_at
            } for cl in records]
        }


# =========================================================================
# IN-PLACE LAYOUT-PRESERVING TAILORING & DIRECT ATTACHMENT
# =========================================================================
@router.post("/tailor-and-attach")
def tailor_and_attach(
    req: TailorAndAttachRequest,
    _verified: UserSession = Depends(require_verified_email),
    user: UserSession = Depends(require_ai_consent),
):
    """
    In-Place Layout-Preserving Resume Tailoring:
    1. Loads the candidate's original resume without mutating it (Original remains immutable).
    2. Performs in-place text replacement in DOCX runs/paragraphs or PDF layout budget.
    3. Strictly enforces page-count preservation (1-page remains 1-page; 2-page remains 2-page).
    4. Generates a distinct tailored artifact and records a TailoredResumeModel entry.
    5. Returns Base64-encoded document ready for immediate ATS attachment or direct download.
    """
    from api.in_place_tailor import tailor_resume_in_place

    with SessionLocal() as db:
        resolved_id, resume = _resolve_target_resume(db, user.id, req.resume_id)
        if not resume:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target resume not found.")

        try:
            result = tailor_resume_in_place(
                db=db,
                user_id=user.id,
                resume_id=resolved_id,
                job_description=req.job_description,
                job_title=req.job_title or "Target Role",
                company_name=req.company_name or "Target Company",
                accepted_changes=req.accepted_changes,
                target_format=req.target_format or "docx"
            )
            return result
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"In-place resume tailoring failed: {str(e)}"
            )


@router.get("/tailored-resumes")
def list_tailored_resumes(user: UserSession = Depends(get_current_user_required)):
    """List all versioned tailored resume copies created for the candidate."""
    with SessionLocal() as db:
        records = db.query(TailoredResumeModel).filter(
            TailoredResumeModel.user_id == user.id
        ).order_by(TailoredResumeModel.created_at.desc()).all()

        return [{
            "id": tr.id,
            "parent_resume_id": tr.parent_resume_id,
            "job_title": tr.job_title,
            "company_name": tr.company_name,
            "status": tr.status,
            "applied_at": tr.applied_at,
            "tailored_filename": tr.tailored_filename,
            "tailored_format": tr.tailored_format,
            "page_count": tr.page_count,
            "ats_score": tr.ats_score,
            "changes_summary": tr.changes_summary,
            "created_at": tr.created_at,
            "updated_at": tr.updated_at
        } for tr in records]


@router.get("/tailored-resumes/{tailored_id}/download")
def download_tailored_resume(
    tailored_id: str,
    user: UserSession = Depends(get_current_user_required)
):
    """Downloads a tailored resume artifact owned by the authenticated candidate."""
    from fastapi.responses import FileResponse
    from api.storage import storage_manager

    with SessionLocal() as db:
        record = db.query(TailoredResumeModel).filter(
            TailoredResumeModel.id == tailored_id,
            TailoredResumeModel.user_id == user.id
        ).first()

        if not record:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tailored resume not found.")

        safe_path = os.path.basename(record.tailored_file_path)
        full_path = os.path.join(storage_manager.base_dir, safe_path).replace("\\", "/")

        if not os.path.exists(full_path):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tailored file not found on disk.")

        media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document" if record.tailored_format == "docx" else "application/pdf"
        return FileResponse(
            path=full_path,
            filename=record.tailored_filename,
            media_type=media_type
        )

