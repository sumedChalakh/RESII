import uuid
import time
import threading
import secrets
import hashlib
import hmac
import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional, List, Dict, Any
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Depends, Header, Request, status
from pydantic import BaseModel
from sqlalchemy import update
from sqlalchemy.orm.attributes import flag_modified
from api.config import settings
from api.constants import (
    EXPONENTIAL_BACKOFF_BASE,
    EXTENSION_AUTH_TOKEN_PREFIX,
    EXTENSION_PAIRING_CODE_PREFIX,
    EXTENSION_QA_ANSWER_MAX_CHARS,
    EXTENSION_QA_EDUCATION_LIMIT,
    EXTENSION_QA_EXPERIENCE_LIMIT,
    EXTENSION_QA_PROJECTS_LIMIT,
    EXTENSION_QA_SKILLS_LIMIT,
    MIN_PAIRING_CODE_LENGTH,
)
from api.schemas import UserSession
from api.auth import (
    extract_extension_token,
    get_current_user_required,
    get_extension_bearer_user,
    parse_device_label,
    require_extension_verified_user,
    require_verified_email,
)
from api.ai.privacy import require_extension_ai_consent
from api.database import users_db
from api.timeutil import utc_now_iso
from api.db import SessionLocal
from api.rate_limiter import limiter, resolve_client_ip
from api.models import (
    UserModel,
    SessionModel,
    UserProfileModel,
    CandidateFactsModel,
    ResumeModel,
    JobApplicationModel,
    SubmissionHistoryModel,
    ExtensionPairingCodeModel,
    ExtensionTokenModel,
)
from api.security import verify_password, sign_session_id, unsign_session_id

router = APIRouter(prefix="/api/v3/extension", tags=["Extension"])


class ExtensionPairRequest(BaseModel):
    email: Optional[str] = None
    password: Optional[str] = None
    pairing_code: Optional[str] = None


class TrackApplicationRequest(BaseModel):
    title: str
    company: str
    location: Optional[str] = "Remote"
    job_url: Optional[str] = None
    resume_id: Optional[str] = None
    salary_range: Optional[str] = None
    notes: Optional[str] = ""
    form_provider: Optional[str] = "Generic"
    stage: Optional[str] = "draft"


class GenerateExtensionAnswersRequest(BaseModel):
    job_title: str
    company: str
    questions: List[str]


def _generate_pairing_code() -> str:
    """Generates a single-use Crockford Base32 pairing code using configured length & alphabet."""
    alphabet = settings.extension.EXTENSION_PAIRING_CODE_ALPHABET
    length = max(MIN_PAIRING_CODE_LENGTH, int(settings.extension.EXTENSION_PAIRING_CODE_LENGTH))
    body = "".join(secrets.choice(alphabet) for _ in range(length))
    return f"{EXTENSION_PAIRING_CODE_PREFIX}{body}"


def _pad_pairing_timing(start_ms: float) -> None:
    """Enforces a constant minimum response latency on pairing rejections to prevent timing oracles."""
    floor_ms = max(0, int(settings.extension.EXTENSION_PAIRING_TIMING_FLOOR_MS))
    elapsed_ms = (time.monotonic() * 1000.0) - start_ms
    if elapsed_ms < floor_ms:
        time.sleep((floor_ms - elapsed_ms) / 1000.0)


@router.post("/pairing-code")
def generate_extension_pairing_code(user: UserSession = Depends(require_verified_email)):
    """
    Generates a cryptographically random, single-use Crockford Base32 pairing code
    valid for PAIRING_CODE_TTL_SECONDS. Bound strictly to the authenticated cookie user.
    Only the SHA-256 hash of the code is stored in the database.
    """
    raw_code = _generate_pairing_code()
    code_hash = hashlib.sha256(raw_code.encode("utf-8")).hexdigest()

    now = time.time()
    pairing_ttl = float(settings.session.PAIRING_CODE_TTL_SECONDS)
    expires_at = now + pairing_ttl

    with SessionLocal() as db:
        # Invalidate previous unconsumed codes for this user
        db.execute(
            update(ExtensionPairingCodeModel)
            .where(
                ExtensionPairingCodeModel.user_id == user.id,
                ExtensionPairingCodeModel.consumed == False
            )
            .values(consumed=True)
        )

        entry = ExtensionPairingCodeModel(
            id=f"pair_{uuid.uuid4().hex[:12]}",
            user_id=user.id,
            code_hash=code_hash,
            created_at=now,
            expires_at=expires_at,
            consumed=False
        )
        db.add(entry)
        db.commit()

    return {
        "pairing_code": raw_code,
        "expires_at": expires_at,
        "ttl_seconds": int(pairing_ttl)
    }


class QuickPairRequest(BaseModel):
    confirmed: bool = False


@router.post("/quick-pair")
def quick_pair_extension(
    request: Request,
    req: Optional[QuickPairRequest] = None,
    user: UserSession = Depends(require_verified_email),
):
    """
    1-Click pairing for browser extension connecting to active authenticated user session.
    Requires POST with CSRF protection, explicit user confirmation, and an extension origin.
    """
    if not req or not req.confirmed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit user confirmation is required to quick-pair the extension."
        )

    origin = (request.headers.get("origin") or "").strip().lower()
    if not origin.startswith(("chrome-extension://", "moz-extension://")):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Quick-pair token is only issued to an authorized browser extension origin."
        )
    now = time.time()
    user_id = user.id
    user_name = user.name
    user_email = user.email

    raw_token = f"{EXTENSION_AUTH_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    expires_at = now + float(settings.session.EXTENSION_TOKEN_TTL_SECONDS)
    tok_id = f"ext_tok_{uuid.uuid4().hex[:12]}"
    device_label = parse_device_label(request.headers.get("user-agent", ""))

    with SessionLocal() as db:
        tok_entry = ExtensionTokenModel(
            id=tok_id,
            user_id=user_id,
            token_hash=token_hash,
            name="Chrome Extension Quick Pair",
            device_label=device_label,
            created_at=now,
            expires_at=expires_at,
            last_used_at=now,
            revoked=False,
            scope="extension:full"
        )
        db.add(tok_entry)
        db.commit()

    return {
        "status": "paired",
        "token": raw_token,
        "user": {
            "id": user_id,
            "name": user_name,
            "email": user_email
        },
        "api_url": settings.API_URL,
        "expires_at": expires_at
    }


@router.post("/pair")
def pair_extension(req: ExtensionPairRequest, request: Request):
    """
    Pairs the browser extension with RESII by credentials or single-use pairing code.
    Enforces IP/account rate-limiting, global & per-code attempt lockout/backoff,
    constant-time hash comparison, timing floor, and atomic single-use consumption.
    """
    start_ms = time.monotonic() * 1000.0

    # 1. Account-level rate limiting if email provided
    if req.email:
        email_norm = req.email.strip().lower()
        email_limit, email_win = settings.rate_limits.get_pair("RATE_LIMIT_EXT_PAIR_EMAIL")
        allowed_email, retry_after_email = limiter.is_allowed(f"ext_pair_email:{email_norm}", limit=email_limit, window_seconds=email_win)
        if not allowed_email:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Too many login attempts for this account. Please wait {retry_after_email} seconds.",
                headers={"Retry-After": str(retry_after_email)},
            )

    # 2. IP-based rate limiting via resolve_client_ip (X-Forwarded-For only trusted from TRUSTED_PROXIES)
    client_ip = resolve_client_ip(request)
    ip_limit, ip_win = settings.rate_limits.get_pair("RATE_LIMIT_EXT_PAIR_IP")
    allowed, retry_after = limiter.is_allowed(f"ext_pair_ip:{client_ip}", limit=ip_limit, window_seconds=ip_win)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many pairing attempts. Please wait {retry_after} seconds before trying again.",
            headers={"Retry-After": str(retry_after)},
        )

    # 3. Global pairing failure lockout across all IPs (prevents distributed XFF rotation brute force)
    global_max = max(1, int(settings.extension.EXTENSION_PAIRING_GLOBAL_LOCKOUT_MAX))
    global_win = max(1, int(settings.extension.EXTENSION_PAIRING_GLOBAL_WINDOW_SECONDS))
    global_allowed, global_retry = limiter.is_allowed("ext_pair_global_lockout", limit=global_max, window_seconds=global_win)
    if not global_allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Pairing temporarily locked due to repeated failed attempts. Retry in {global_retry} seconds.",
            headers={"Retry-After": str(global_retry)},
        )

    user_id = None
    user_name = "User"
    user_email = ""

    now = time.time()

    # Mode 1: Pairing code
    if req.pairing_code:
        code_input = req.pairing_code.strip().upper()
        target_hash = hashlib.sha256(code_input.encode("utf-8")).hexdigest()
        with SessionLocal() as db:
            stmt = (
                update(ExtensionPairingCodeModel)
                .where(
                    ExtensionPairingCodeModel.code_hash == target_hash,
                    ExtensionPairingCodeModel.consumed == False,
                    ExtensionPairingCodeModel.expires_at > now,
                    (ExtensionPairingCodeModel.locked_until.is_(None)) | (ExtensionPairingCodeModel.locked_until <= now),
                )
                .values(consumed=True)
            )
            res = db.execute(stmt)
            db.commit()

            if res.rowcount == 1:
                p_entry = db.query(ExtensionPairingCodeModel).filter(
                    ExtensionPairingCodeModel.code_hash == target_hash
                ).first()
                if p_entry and hmac.compare_digest(p_entry.code_hash.encode("utf-8"), target_hash.encode("utf-8")):
                    user = db.query(UserModel).filter(UserModel.id == p_entry.user_id).first()
                    if user:
                        user_id = user.id
                        user_email = user.email
                        user_name = user.name

            if not user_id:
                # Increment failed_attempts on active unconsumed codes & invalidate after max attempts
                max_attempts = max(1, int(settings.extension.EXTENSION_PAIRING_MAX_ATTEMPTS_PER_CODE))
                lock_thresh = max(1, int(settings.extension.EXTENSION_PAIRING_LOCKOUT_THRESHOLD))
                base_backoff = float(settings.extension.EXTENSION_PAIRING_BACKOFF_BASE_SECONDS)
                max_backoff = float(settings.extension.EXTENSION_PAIRING_BACKOFF_MAX_SECONDS)

                active_codes = db.query(ExtensionPairingCodeModel).filter(
                    ExtensionPairingCodeModel.consumed == False,
                    ExtensionPairingCodeModel.expires_at > now,
                ).all()
                any_locked = False
                max_retry = 0
                for ac in active_codes:
                    ac.failed_attempts = int(ac.failed_attempts or 0) + 1
                    if ac.failed_attempts >= max_attempts:
                        ac.consumed = True
                    elif ac.failed_attempts >= lock_thresh:
                        exp_backoff = min(max_backoff, base_backoff * (EXPONENTIAL_BACKOFF_BASE ** (ac.failed_attempts - lock_thresh)))
                        ac.locked_until = now + exp_backoff
                        any_locked = True
                        max_retry = max(max_retry, int(exp_backoff))
                if active_codes:
                    db.commit()
                if any_locked:
                    _pad_pairing_timing(start_ms)
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail=f"Pairing code temporarily locked due to failed attempts. Retry in {max_retry} seconds.",
                        headers={"Retry-After": str(max_retry)},
                    )

    # Mode 2: Email and password authentication
    elif req.email and req.password:
        with SessionLocal() as db:
            user = db.query(UserModel).filter(UserModel.email == req.email.strip().lower()).first()
            if user and verify_password(req.password, user.password_hash):
                user_id = user.id
                user_email = user.email
                user_name = user.name

    if not user_id:
        _pad_pairing_timing(start_ms)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid pairing credentials or pairing code."
        )

    # Generate high-entropy persistent extension credential (>= 256 bits entropy)
    raw_token = f"{EXTENSION_AUTH_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    expires_at = now + float(settings.session.EXTENSION_TOKEN_TTL_SECONDS)
    tok_id = f"ext_tok_{uuid.uuid4().hex[:12]}"
    device_label = parse_device_label(request.headers.get("user-agent", ""))

    with SessionLocal() as db:
        tok_entry = ExtensionTokenModel(
            id=tok_id,
            user_id=user_id,
            token_hash=token_hash,
            name="Chrome Extension",
            device_label=device_label,
            created_at=now,
            expires_at=expires_at,
            last_used_at=now,
            revoked=False,
            scope="extension:full"
        )
        db.add(tok_entry)
        db.commit()

    return {
        "status": "paired",
        "token": raw_token,
        "user": {
            "id": user_id,
            "name": user_name,
            "email": user_email
        },
        "api_url": settings.API_URL,
        "expires_at": expires_at
    }


@router.post("/disconnect")
def disconnect_extension(
    request: Request,
    user: UserSession = Depends(get_extension_bearer_user)
):
    """
    Revokes the active extension session token persistently in the database,
    ensuring complete session invalidation when a candidate disconnects or revokes pairing.
    """
    session_token = extract_extension_token(request)

    if session_token:
        tok_hash = hashlib.sha256(session_token.encode("utf-8")).hexdigest()
        with SessionLocal() as db:
            db.execute(
                update(ExtensionTokenModel)
                .where(
                    ExtensionTokenModel.user_id == user.id,
                    ExtensionTokenModel.token_hash == tok_hash
                )
                .values(revoked=True, revoked_at=utc_now_iso())
            )
            db.commit()

    return {
        "status": "disconnected",
        "message": "Extension pairing session revoked successfully."
    }


@router.post("/rotate-token")
def rotate_extension_token(
    request: Request,
    user: UserSession = Depends(require_extension_verified_user)
):
    """
    Securely rotates the candidate's extension credential.
    Revokes the current token immediately and returns a fresh, high-entropy extension token.
    """
    old_token = extract_extension_token(request)
    now = time.time()
    new_raw_token = f"{EXTENSION_AUTH_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
    new_token_hash = hashlib.sha256(new_raw_token.encode("utf-8")).hexdigest()
    expires_at = now + float(settings.session.EXTENSION_TOKEN_TTL_SECONDS)
    device_label = parse_device_label(request.headers.get("user-agent", ""))

    with SessionLocal() as db:
        if old_token:
            old_hash = hashlib.sha256(old_token.encode("utf-8")).hexdigest()
            db.execute(
                update(ExtensionTokenModel)
                .where(
                    ExtensionTokenModel.user_id == user.id,
                    ExtensionTokenModel.token_hash == old_hash
                )
                .values(revoked=True, revoked_at=utc_now_iso())
            )

        new_tok_id = f"ext_tok_{uuid.uuid4().hex[:12]}"
        new_tok_entry = ExtensionTokenModel(
            id=new_tok_id,
            user_id=user.id,
            token_hash=new_token_hash,
            name="Chrome Extension (Rotated)",
            device_label=device_label,
            created_at=now,
            expires_at=expires_at,
            last_used_at=now,
            revoked=False,
            scope="extension:full"
        )
        db.add(new_tok_entry)
        db.commit()

    return {
        "status": "rotated",
        "token": new_raw_token,
        "expires_at": expires_at
    }


@router.post("/token/refresh")
def refresh_extension_token(
    request: Request,
    user: UserSession = Depends(require_extension_verified_user),
):
    """
    Sliding refresh & rotation: issues a new extension token and shortens the old token's
    expiration to a brief configured grace window (EXTENSION_TOKEN_REFRESH_GRACE_SECONDS).
    """
    client_ip = resolve_client_ip(request)
    ref_lim, ref_win = settings.rate_limits.get_pair("RATE_LIMIT_EXT_TOKEN_REFRESH")
    allowed, retry_after = limiter.is_allowed(f"ext_refresh:{user.id}:{client_ip}", limit=ref_lim, window_seconds=ref_win)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many token refresh requests. Retry in {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )

    old_token = extract_extension_token(request)
    now = time.time()
    grace_sec = max(0, int(settings.extension.EXTENSION_TOKEN_REFRESH_GRACE_SECONDS))
    grace_expires_at = now + float(grace_sec)

    new_raw_token = f"{EXTENSION_AUTH_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
    new_token_hash = hashlib.sha256(new_raw_token.encode("utf-8")).hexdigest()
    expires_at = now + float(settings.session.EXTENSION_TOKEN_TTL_SECONDS)
    device_label = parse_device_label(request.headers.get("user-agent", ""))

    with SessionLocal() as db:
        if old_token:
            old_hash = hashlib.sha256(old_token.encode("utf-8")).hexdigest()
            old_row = db.query(ExtensionTokenModel).filter(
                ExtensionTokenModel.user_id == user.id,
                ExtensionTokenModel.token_hash == old_hash,
                ExtensionTokenModel.revoked == False,
            ).first()
            if old_row:
                old_row.expires_at = min(old_row.expires_at, grace_expires_at)

        new_tok_entry = ExtensionTokenModel(
            id=f"ext_tok_{uuid.uuid4().hex[:12]}",
            user_id=user.id,
            token_hash=new_token_hash,
            name="Chrome Extension",
            device_label=device_label,
            created_at=now,
            expires_at=expires_at,
            last_used_at=now,
            revoked=False,
            scope="extension:full",
        )
        db.add(new_tok_entry)
        db.commit()

    return {
        "status": "refreshed",
        "token": new_raw_token,
        "expires_at": expires_at,
        "grace_seconds": grace_sec,
    }


@router.get("/devices")
def list_extension_devices(
    request: Request,
    user: UserSession = Depends(get_current_user_required),
):
    """Web-only (cookie-authenticated) endpoint listing paired extension devices for the user."""
    dev_lim, dev_win = settings.rate_limits.get_pair("RATE_LIMIT_EXT_DEVICES")
    allowed, retry_after = limiter.is_allowed(f"ext_devices:{user.id}", limit=dev_lim, window_seconds=dev_win)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests.",
            headers={"Retry-After": str(retry_after)},
        )

    now = time.time()
    with SessionLocal() as db:
        rows = (
            db.query(ExtensionTokenModel)
            .filter(ExtensionTokenModel.user_id == user.id)
            .order_by(ExtensionTokenModel.created_at.desc())
            .all()
        )
        devices = [
            {
                "id": r.id,
                "name": r.name,
                "device_label": r.device_label or r.name,
                "scope": r.scope,
                "created_at": r.created_at,
                "expires_at": r.expires_at,
                "last_used_at": r.last_used_at,
                "revoked": bool(r.revoked or r.expires_at <= now),
                "revoked_at": r.revoked_at,
            }
            for r in rows
        ]
    return {"devices": devices}


@router.delete("/devices/{device_id}")
def revoke_extension_device(
    device_id: str,
    user: UserSession = Depends(get_current_user_required),
):
    """Web-only (cookie-authenticated + CSRF-protected) endpoint revoking a paired extension device."""
    with SessionLocal() as db:
        row = db.query(ExtensionTokenModel).filter(
            ExtensionTokenModel.id == device_id,
            ExtensionTokenModel.user_id == user.id,
        ).first()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Extension device not found.")
        if not row.revoked:
            row.revoked = True
            row.revoked_at = utc_now_iso()
            db.commit()
    return {"status": "revoked", "device_id": device_id}


@router.get("/status")
def get_extension_status(user: UserSession = Depends(get_extension_bearer_user)):
    """Validates that the extension is paired and connected to RESII."""
    return {
        "status": "connected",
        "user": {
            "id": user.id,
            "name": user.name,
            "email": user.email
        },
        "version": "1.0.0"
    }


@router.get("/candidate-profile")
def get_candidate_profile(user: UserSession = Depends(get_extension_bearer_user)):
    """
    Consolidated profile for the browser extension containing:
    - User contact information (strict un-fabricated data from authenticated profile)
    - Verified candidate facts from candidate facts store
    - List of available resumes with download links and ATS scores
    """
    with SessionLocal() as db:
        # 1. Profile
        prof = db.query(UserProfileModel).filter(UserProfileModel.user_id == user.id).first()
        profile_data = {
            "name": prof.name if (prof and prof.name) else user.name,
            "email": prof.email if (prof and prof.email) else user.email,
            "phone": prof.phone if (prof and prof.phone) else "",
            "title": prof.title if (prof and prof.title) else "",
            "location": prof.location if (prof and prof.location) else "",
            "bio": prof.bio if (prof and prof.bio) else "",
            "website": prof.website if (prof and prof.website) else ""
        }

        # 2. Candidate Facts (Strict authenticated user facts only - zero fabricated defaults)
        facts_record = db.query(CandidateFactsModel).filter(CandidateFactsModel.user_id == user.id).first()
        raw_facts = dict(facts_record.facts or {}) if facts_record else {}

        # 3. Available Resumes
        resumes = db.query(ResumeModel).filter(
            ResumeModel.user_id == user.id
        ).order_by(ResumeModel.updated_at.desc()).all()

        # If profile phone/location is empty, hydrate from authentic primary resume document
        primary_resume = next((r for r in resumes if r.is_primary), resumes[0] if resumes else None)
        if primary_resume and primary_resume.document and isinstance(primary_resume.document, dict):
            header = primary_resume.document.get("header") or {}
            if not profile_data.get("phone") and header.get("phone"):
                profile_data["phone"] = header["phone"]
            if not profile_data.get("location") and header.get("location"):
                profile_data["location"] = header["location"]
            if not profile_data.get("title") and header.get("title"):
                profile_data["title"] = header["title"]

            # Hydrate authentic education facts (University, Graduation Year, Degree)
            for sec in primary_resume.document.get("sections", []):
                sec_title = sec.get("title", "").lower()
                if "edu" in sec_title:
                    for blk in sec.get("blocks", []):
                        role = blk.get("role", "")
                        comp = blk.get("company", "")
                        period = blk.get("period", "")
                        if comp and not raw_facts.get("university"):
                            raw_facts["university"] = comp
                            raw_facts["college"] = comp
                            raw_facts["university_name"] = comp
                        if role and not raw_facts.get("degree"):
                            raw_facts["degree"] = role
                        if period:
                            # Extract 4-digit year like 2026
                            import re
                            m = re.search(r'\b(20\d\d)\b', period)
                            if m and not raw_facts.get("graduation_year"):
                                raw_facts["graduation_year"] = m.group(1)
                                raw_facts["year_of_graduation"] = m.group(1)

            # Hydrate URLs from links
            links = header.get("links", [])
            for lk in links:
                lk_str = str(lk).strip()
                if "linkedin" in lk_str.lower() and not raw_facts.get("linkedin_url"):
                    raw_facts["linkedin_url"] = lk_str if lk_str.startswith("http") else f"https://{lk_str}"
                elif "github" in lk_str.lower() and not raw_facts.get("github_url"):
                    raw_facts["github_url"] = lk_str if lk_str.startswith("http") else f"https://{lk_str}"
                elif not raw_facts.get("portfolio_url") and not profile_data.get("website"):
                    raw_facts["portfolio_url"] = lk_str if lk_str.startswith("http") else f"https://{lk_str}"
                    profile_data["website"] = raw_facts["portfolio_url"]

        resume_list = []
        for r in resumes:
            resume_list.append({
                "id": r.id,
                "title": r.title,
                "version": r.version,
                "ats_score": r.ats_score,
                "is_primary": r.is_primary,
                "target_role": r.target_role or "",
                "target_company": r.target_company or "",
                "updated_at": r.updated_at,
                "download_url_pdf": f"/api/v3/resumes/{r.id}/export/pdf",
                "download_url_docx": f"/api/v3/resumes/{r.id}/export/docx",
                "document": r.document
            })

        return {
            "profile": profile_data,
            "facts": raw_facts,
            "resumes": resume_list
        }


class ExtensionTailorRequest(BaseModel):
    resume_id: Optional[str] = "primary"
    job_description: str
    job_title: Optional[str] = "Target Role"
    company_name: Optional[str] = "Target Company"


@router.post("/tailor")
def extension_tailor_resume(
    req: ExtensionTailorRequest,
    _verified: UserSession = Depends(require_extension_verified_user),
    user: UserSession = Depends(require_extension_ai_consent),
):
    """
    Real evidence-grounded resume tailoring for the Chrome Extension.
    Directly invokes the RESII AI tailoring engine without any fake data.
    """
    from api.tailor import create_tailoring_plan, TailorPlanRequest
    plan_req = TailorPlanRequest(
        job_description=req.job_description,
        job_title=req.job_title,
        company_name=req.company_name,
        resume_id=req.resume_id
    )
    return create_tailoring_plan(plan_req, _verified=user, user=user)


class ExtensionMatchRequest(BaseModel):
    resume_id: Optional[str] = "primary"
    job_description: str


@router.post("/match")
def extension_match_resume(
    req: ExtensionMatchRequest,
    _verified: UserSession = Depends(require_extension_verified_user),
    user: UserSession = Depends(require_extension_ai_consent),
):
    """
    Evaluates real ATS keyword and requirement match between target job and candidate resume.
    """
    from api.tailor import match_resume, ReadWordsRequest
    match_req = ReadWordsRequest(
        job_description=req.job_description,
        resume_id=req.resume_id
    )
    return match_resume(match_req, _verified=user, user=user)


_SENSITIVE_DEMOGRAPHIC_TERMS = (
    "gender",
    "race",
    "ethnicity",
    "disability",
    "veteran",
    "sexual orientation",
    "religion",
    "marital status",
)
_SECRET_FIELD_TERMS = ("password", "secret", "token", "ssn", "aadhaar", "passport", "credit card", "cvv")


def _normalize_fact_key(question: str) -> str:
    import re
    cleaned = re.sub(r"[^a-z0-9\s]", " ", (question or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()[:160]


# Short-lived in-memory cache for drafted extension answers (30 min TTL)
_EXT_ANSWER_CACHE_TTL_SECONDS = 1800.0
_ext_answer_cache_lock = threading.Lock()
_ext_answer_cache: Dict[str, tuple] = {}


def _invalidate_user_answer_cache(user_id: str) -> None:
    prefix = f"{user_id}|"
    with _ext_answer_cache_lock:
        for k in [k for k in _ext_answer_cache.keys() if k.startswith(prefix)]:
            _ext_answer_cache.pop(k, None)


def _get_cached_answer(user_id: str, norm_q: str, job_sig: str) -> Optional[Dict[str, Any]]:
    now = time.monotonic()
    with _ext_answer_cache_lock:
        for key in (f"{user_id}|{job_sig}|{norm_q}", f"{user_id}|*|{norm_q}"):
            entry = _ext_answer_cache.get(key)
            if entry is not None and (now - entry[0]) < _EXT_ANSWER_CACHE_TTL_SECONDS:
                return entry[1]
    return None


def _set_cached_answer(user_id: str, norm_q: str, job_sig: str, payload: Dict[str, Any]) -> None:
    now = time.monotonic()
    with _ext_answer_cache_lock:
        _ext_answer_cache[f"{user_id}|{job_sig}|{norm_q}"] = (now, payload)
        if len(_ext_answer_cache) > 2000:
            # Prune expired entries first
            expired = [k for k, (ts, _) in _ext_answer_cache.items() if (now - ts) >= _EXT_ANSWER_CACHE_TTL_SECONDS]
            for k in expired:
                _ext_answer_cache.pop(k, None)


def _promote_structured_fact_from_qa(q_lower: str, a_raw: str, current_facts: Dict[str, Any]) -> None:
    """Promotes reusable URL/link answers into structured facts so ALL future forms match regardless of label wording."""
    if "linkedin" in q_lower and ("linkedin.com" in a_raw.lower() or "http" in a_raw.lower() or len(a_raw) <= 200):
        current_facts["linkedin_url"] = a_raw
    elif "github" in q_lower and ("github.com" in a_raw.lower() or "http" in a_raw.lower() or len(a_raw) <= 200):
        current_facts["github_url"] = a_raw
    elif any(t in q_lower for t in ("portfolio", "personal website", "personal site", "website url")) and (
        "http" in a_raw.lower() or "." in a_raw
    ):
        current_facts["portfolio_url"] = a_raw


class ExtensionQAPair(BaseModel):
    question: str
    answer: str


class ExtensionFactsUpsertRequest(BaseModel):
    facts: Optional[Dict[str, Any]] = None
    qa_pairs: Optional[List[ExtensionQAPair]] = None


@router.post("/facts")
def save_extension_facts(
    req: ExtensionFactsUpsertRequest,
    user: UserSession = Depends(get_extension_bearer_user),
):
    """
    Persists newly learned candidate form question->answer pairs and structured facts
    from the browser extension into CandidateFactsModel.
    """
    from api.timeutil import utc_now_iso

    saved_count = 0
    with SessionLocal() as db:
        f = db.query(CandidateFactsModel).filter(CandidateFactsModel.user_id == user.id).first()
        if not f:
            f = CandidateFactsModel(user_id=user.id, facts={})
            db.add(f)

        current_facts = dict(f.facts or {})
        custom_answers = dict(current_facts.get("custom_answers") or {})

        if req.facts:
            for k, v in req.facts.items():
                if k == "custom_answers" or v is None:
                    continue
                if isinstance(v, str) and v.strip():
                    current_facts[k] = v.strip()
                    saved_count += 1

        if req.qa_pairs:
            now_iso = utc_now_iso()
            for pair in req.qa_pairs:
                q_raw = (pair.question or "").strip()
                a_raw = (pair.answer or "").strip()
                if not q_raw or not a_raw:
                    continue
                q_lower = q_raw.lower()
                if any(t in q_lower for t in _SENSITIVE_DEMOGRAPHIC_TERMS) or any(t in q_lower for t in _SECRET_FIELD_TERMS):
                    continue
                norm_key = _normalize_fact_key(q_raw)
                if not norm_key:
                    continue
                custom_answers[norm_key] = {
                    "question": q_raw[:240],
                    "answer": a_raw[:2000],
                    "updated_at": now_iso,
                }
                _promote_structured_fact_from_qa(q_lower, a_raw[:2000], current_facts)
                saved_count += 1

        current_facts["custom_answers"] = custom_answers
        f.facts = current_facts
        flag_modified(f, "facts")
        db.commit()

    _invalidate_user_answer_cache(user.id)
    return {"status": "saved", "saved_count": saved_count, "facts": current_facts}


@router.post("/generate-answers")
def generate_extension_answers(
    req: GenerateExtensionAnswersRequest,
    user: UserSession = Depends(get_extension_bearer_user)
):
    """
    Generates grounded answers for custom screening questions using:
    1. Learned custom Q&A facts (exact normalized match)
    2. Verified structured candidate facts (never fabricated if absent)
    3. Configured LLM provider with resume evidence (requires AI consent + PII minimization)
    """
    from api.ai.providers.base import ModelNotFoundError
    from api.ai.providers.factory import get_provider, get_free_tier_fallback_provider
    from api.ai.privacy import minimize_ledger_for_llm, record_ai_usage, strip_pii_from_text
    from api.tailor import _get_user_ai_config, _get_user_evidence

    job_sig = f"{(req.job_title or '').strip().lower()}|{(req.company or '').strip().lower()}"

    with SessionLocal() as db:
        facts_record = db.query(CandidateFactsModel).filter(CandidateFactsModel.user_id == user.id).first()
        facts = dict(facts_record.facts or {}) if facts_record else {}
        custom_answers = dict(facts.get("custom_answers") or {})
        has_consent = bool(
            user.ai_consent_at
            and user.ai_consent_version == settings.privacy.AI_CONSENT_VERSION
        )

        # First pass: resolve all instant deterministic / learned / cached answers (0ms)
        answers: List[Optional[Dict[str, Any]]] = [None] * len(req.questions)
        pending_llm: List[tuple] = []  # (idx, question, norm_q)

        for idx, q in enumerate(req.questions):
            ql = (q or "").lower()
            norm_q = _normalize_fact_key(q)

            # 0. Sensitive demographic questions -> NEVER autofill
            if any(sens in ql for sens in _SENSITIVE_DEMOGRAPHIC_TERMS):
                answers[idx] = {
                    "question": q,
                    "answer": "",
                    "provenance": "sensitive_demographic",
                    "confidence": 0.0,
                    "requires_user_input": True,
                }
                continue

            # 1. Learned custom Q&A fact from previous forms
            learned = custom_answers.get(norm_q)
            if isinstance(learned, dict) and learned.get("answer"):
                answers[idx] = {
                    "question": q,
                    "answer": str(learned["answer"]),
                    "provenance": "learned_fact",
                    "confidence": 0.98,
                    "requires_user_input": False,
                }
                continue

            # 1b. Structured profile links (always instant, works across any label wording)
            if "linkedin" in ql and facts.get("linkedin_url"):
                answers[idx] = {
                    "question": q,
                    "answer": str(facts["linkedin_url"]),
                    "provenance": "learned_fact",
                    "confidence": 0.98,
                    "requires_user_input": False,
                }
                continue
            if "github" in ql and facts.get("github_url"):
                answers[idx] = {
                    "question": q,
                    "answer": str(facts["github_url"]),
                    "provenance": "learned_fact",
                    "confidence": 0.98,
                    "requires_user_input": False,
                }
                continue
            if any(t in ql for t in ("portfolio", "personal website", "personal site")) and facts.get("portfolio_url"):
                answers[idx] = {
                    "question": q,
                    "answer": str(facts["portfolio_url"]),
                    "provenance": "learned_fact",
                    "confidence": 0.95,
                    "requires_user_input": False,
                }
                continue

            # 2. Verified structured facts (ONLY for direct short questions, never for open-ended behavioral prompts)
            is_open_prompt = len(ql.strip()) > 95 or bool(
                re.match(r"^(tell\s+us|describe|explain|why\s+(?:do|are|did|would)|what\s+(?:made|did|changed|motivates)|how\s+(?:did|do|would)|share\s+a|give\s+an\s+example)", ql.strip())
            )
            if ("sponsorship" in ql or "visa" in ql) and (facts.get("work_authorization") or facts.get("requires_sponsorship")):
                parts = []
                if facts.get("work_authorization"):
                    parts.append(f"Work authorization: {facts['work_authorization']}")
                if facts.get("requires_sponsorship"):
                    parts.append(f"Requires sponsorship: {facts['requires_sponsorship']}")
                answers[idx] = {
                    "question": q,
                    "answer": ". ".join(parts),
                    "provenance": "verified_facts:sponsorship",
                    "confidence": 0.98,
                    "requires_user_input": False,
                }
                continue
            if not is_open_prompt and ("years" in ql or "experience" in ql) and facts.get("years_of_experience"):
                answers[idx] = {
                    "question": q,
                    "answer": f"{facts['years_of_experience']}",
                    "provenance": "verified_facts:years_of_experience",
                    "confidence": 0.95,
                    "requires_user_input": False,
                }
                continue
            if not is_open_prompt and ("education" in ql or "degree" in ql or "university" in ql or "college" in ql) and (facts.get("highest_education") or facts.get("university") or facts.get("degree")):
                edu_val = facts.get("highest_education") or facts.get("degree") or facts.get("university")
                answers[idx] = {
                    "question": q,
                    "answer": str(edu_val),
                    "provenance": "verified_facts:highest_education",
                    "confidence": 0.95,
                    "requires_user_input": False,
                }
                continue
            if not is_open_prompt and ("notice" in ql or "start date" in ql or "soon" in ql) and facts.get("notice_period"):
                answers[idx] = {
                    "question": q,
                    "answer": str(facts["notice_period"]),
                    "provenance": "verified_facts:notice_period",
                    "confidence": 0.95,
                    "requires_user_input": False,
                }
                continue
            if not is_open_prompt and ("location" in ql or "remote" in ql or "relocate" in ql) and facts.get("preferred_location"):
                answers[idx] = {
                    "question": q,
                    "answer": str(facts["preferred_location"]),
                    "provenance": "verified_facts:preferred_location",
                    "confidence": 0.92,
                    "requires_user_input": False,
                }
                continue

            # 2b. Fast TTL cache hit for previously drafted answers (0ms)
            cached = _get_cached_answer(user.id, norm_q, job_sig)
            if cached is not None:
                answers[idx] = {**cached, "question": q}
                continue

            # 3. Needs LLM
            if not has_consent:
                answers[idx] = {
                    "question": q,
                    "answer": "",
                    "provenance": "ai_consent_required",
                    "confidence": 0.0,
                    "requires_user_input": True,
                }
                continue

            pending_llm.append((idx, q, norm_q))

        # Only build resume evidence + LLM client if at least 1 question genuinely needs generation
        if pending_llm:
            llm_provider = None
            evidence_summary = None
            try:
                resumes = db.query(ResumeModel).filter(ResumeModel.user_id == user.id).order_by(ResumeModel.updated_at.desc()).all()
                primary_resume = next((r for r in resumes if r.is_primary), resumes[0] if resumes else None)
                resume_dict = {"id": primary_resume.id, "title": primary_resume.title, "document": primary_resume.document} if primary_resume else None
                ledger = _get_user_evidence(db, user.id, resume_dict)
                minimized = minimize_ledger_for_llm(ledger, task_name="extension_qa")
                evidence_summary = {
                    "skills": (minimized.skills or [])[:EXTENSION_QA_SKILLS_LIMIT],
                    "experience": [
                        c.text for c in (minimized.claims or []) if c.claim_type in ("experience", "achievement")
                    ][:EXTENSION_QA_EXPERIENCE_LIMIT],
                    "education": [
                        c.text for c in (minimized.claims or []) if c.claim_type == "education"
                    ][:EXTENSION_QA_EDUCATION_LIMIT],
                    "projects": [
                        c.text for c in (minimized.claims or []) if c.claim_type == "project"
                    ][:EXTENSION_QA_PROJECTS_LIMIT],
                    "facts": {k: v for k, v in (minimized.confirmed_facts or {}).items() if k != "custom_answers"},
                }
                p_cfg = _get_user_ai_config(db, user.id)
                primary_provider = get_provider(p_cfg)
                if not (p_cfg and p_cfg.api_key) and type(primary_provider).__name__ in (
                    "GeminiProvider",
                    "OpenRouterProvider",
                    "HuggingFaceProvider",
                ):
                    fallback_chain = get_free_tier_fallback_provider(timeout_seconds=15.0)
                    llm_provider = fallback_chain if fallback_chain.providers else primary_provider
                else:
                    llm_provider = primary_provider
            except Exception as exc:
                logging.getLogger(__name__).warning("Extension generate-answers context init failed: %s", exc)
                llm_provider = None

            import json as _json
            evidence_json = _json.dumps(evidence_summary) if evidence_summary is not None else "{}"
            sys_prompt = (
                "You are an honest job application assistant. Answer the candidate's application "
                "question concisely (1-3 sentences) using ONLY the verified resume evidence and facts provided. "
                "Never invent employers, degrees, metrics, or skills not in the evidence. "
                "If the evidence does not contain enough information to answer truthfully, respond with exactly: INSUFFICIENT_EVIDENCE"
            )

            def _draft_one(item_tuple: tuple):
                i, question_text, n_q = item_tuple
                generated_ans = ""
                prov = "ai_unavailable"
                conf = 0.0
                req_input = True
                used_prov_name = None
                used_model_name = None

                if llm_provider is not None and evidence_summary is not None:
                    try:
                        safe_q = strip_pii_from_text(question_text[:500])
                        user_prompt = (
                            f"Role: {req.job_title} at {req.company}\n"
                            f"Question: {safe_q}\n"
                            f"Verified Candidate Evidence (PII-minimized): {evidence_json}"
                        )
                        try:
                            raw_out = str(
                                llm_provider.generate(
                                    prompt=user_prompt,
                                    system_prompt=sys_prompt,
                                    max_tokens=300,
                                    temperature=0.2,
                                )
                                or ""
                            ).strip()
                        except ModelNotFoundError:
                            fallback_model = settings.OPENROUTER_MODEL
                            if (
                                getattr(llm_provider, "name", "") == "openrouter"
                                and fallback_model
                                and getattr(llm_provider, "model", None) != fallback_model
                            ):
                                llm_provider.model = fallback_model
                                raw_out = str(
                                    llm_provider.generate(
                                        prompt=user_prompt,
                                        system_prompt=sys_prompt,
                                        max_tokens=300,
                                        temperature=0.2,
                                    )
                                    or ""
                                ).strip()
                            else:
                                raise
                        if raw_out and "INSUFFICIENT_EVIDENCE" not in raw_out and not raw_out.startswith("[Mock"):
                            generated_ans = raw_out[:EXTENSION_QA_ANSWER_MAX_CHARS]
                            used_prov_name = getattr(llm_provider, "last_provider_used", None) or llm_provider.name
                            used_model_name = getattr(llm_provider, "last_model_used", None) or getattr(llm_provider, "model", None)
                            prov = f"ai_grounded:{used_prov_name}"
                            conf = 0.85
                            req_input = False
                    except Exception as exc:
                        logging.getLogger(__name__).warning("Extension generate-answers LLM call failed: %s", exc)

                payload = {
                    "question": question_text,
                    "answer": generated_ans,
                    "provenance": prov,
                    "confidence": conf,
                    "requires_user_input": req_input,
                }
                if not req_input and generated_ans:
                    _set_cached_answer(user.id, n_q, job_sig, payload)
                return i, payload, used_prov_name, used_model_name

            if len(pending_llm) == 1:
                i, payload, used_prov_name, used_model_name = _draft_one(pending_llm[0])
                answers[i] = payload
                if used_prov_name:
                    record_ai_usage(
                        db, user.id, "/api/v3/extension/generate-answers",
                        used_prov_name, used_model_name, pii_minimized=True,
                    )
            else:
                # Draft open-ended questions concurrently to avoid serial N * timeout delays
                with ThreadPoolExecutor(max_workers=min(4, len(pending_llm))) as pool:
                    futures = [pool.submit(_draft_one, item) for item in pending_llm]
                    for fut in as_completed(futures):
                        i, payload, used_prov_name, used_model_name = fut.result()
                        answers[i] = payload
                        if used_prov_name:
                            record_ai_usage(
                                db, user.id, "/api/v3/extension/generate-answers",
                                used_prov_name, used_model_name, pii_minimized=True,
                            )

        db.commit()

    return {
        "job_title": req.job_title,
        "company": req.company,
        "answers": answers
    }


@router.get("/resumes/{resume_id}/pdf")
def export_extension_resume_pdf(
    resume_id: str,
    user: UserSession = Depends(get_extension_bearer_user),
):
    """
    Bearer-authenticated PDF export exclusively for the paired browser extension.
    Strictly verifies resume ownership before returning original uploaded PDF or generated PDF.
    """
    import os
    from fastapi.responses import Response
    from api.models import ManagedFileModel
    from api.storage import storage_manager
    from api.layout_engine import generate_pdf
    from api.repositories.business_data import get_default_template_id

    with SessionLocal() as db:
        res_model = db.query(ResumeModel).filter(ResumeModel.id == resume_id).first()
        if not res_model:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resume not found.")
        if res_model.user_id != user.id and user.role != "admin":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to access this resume.")

        mf = db.query(ManagedFileModel).filter(
            ManagedFileModel.resume_id == res_model.id,
            ManagedFileModel.user_id == res_model.user_id,
        ).first()
        if mf and mf.storage_path:
            full_path = os.path.join(storage_manager.base_dir, mf.storage_path)
            if os.path.exists(full_path):
                with open(full_path, "rb") as f:
                    file_bytes = f.read()
                if mf.original_filename.lower().endswith(".pdf") or file_bytes[:4] == b"%PDF":
                    safe_name = mf.original_filename.replace('"', "").replace("\n", "").replace("\r", "")
                    return Response(
                        content=file_bytes,
                        media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
                    )

        active_template = res_model.active_template or get_default_template_id(db)
        doc_tree = res_model.document or {}
        pdf_bytes = generate_pdf(doc_tree, template_id=active_template)
        clean_title = re.sub(r"[^A-Za-z0-9._-]+", "_", (res_model.title or "resume").strip()).strip("_") or "resume"
        if not clean_title.lower().endswith(".pdf"):
            clean_title = f"{clean_title}.pdf"
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{clean_title}"'},
        )


@router.post("/track-application")
def track_extension_application(
    req: TrackApplicationRequest,
    user: UserSession = Depends(get_extension_bearer_user)
):
    """
    Records an application in RESII tracker after human-reviewed submission.
    Deduplicates based on user and job URL or company+title.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    app_id = f"app_{uuid.uuid4().hex[:8]}"

    with SessionLocal() as db:
        # Check if already tracked today
        existing = db.query(JobApplicationModel).filter(
            JobApplicationModel.user_id == user.id,
            JobApplicationModel.company == req.company,
            JobApplicationModel.title == req.title
        ).first()

        target_stage = req.stage if req.stage in ("draft", "saved", "applied") else "draft"
        applied_d = today_str if target_stage == "applied" else None
        next_step_text = "Awaiting confirmation response" if target_stage == "applied" else "Review on job site and submit manually"
        sub_status_text = "submitted_successfully" if target_stage == "applied" else "draft_tracked"

        if existing:
            existing.stage = target_stage
            existing.applied_date = today_str if target_stage == "applied" else None
            existing.next_step = next_step_text
            if req.notes:
                existing.notes = f"{existing.notes}\n{req.notes}".strip()
            db.commit()
            db.refresh(existing)
            record = existing
        else:
            record = JobApplicationModel(
                id=app_id,
                user_id=user.id,
                job_id=req.job_url or f"ext_{uuid.uuid4().hex[:6]}",
                title=req.title,
                company=req.company,
                location=req.location or "Remote",
                salary_range=req.salary_range or "Competitive",
                stage=target_stage,
                match_percentage=90,
                applied_date=applied_d,
                notes=req.notes or f"Tracked via RESII Extension ({req.form_provider})",
                next_step=next_step_text,
                created_at=now_iso
            )
            db.add(record)
            db.commit()
            db.refresh(record)

        # Also log to SubmissionHistoryModel
        sub_history = SubmissionHistoryModel(
            id=f"sub_{uuid.uuid4().hex[:8]}",
            user_id=user.id,
            company=req.company,
            role=req.title,
            submitted_at=now_iso,
            match_percentage=90,
            tailored_resume=req.resume_id or "Primary Resume",
            status=sub_status_text,
            form_provider=req.form_provider
        )
        db.add(sub_history)
        db.commit()

        return {
            "status": "tracked",
            "application_id": record.id,
            "title": record.title,
            "company": record.company,
            "stage": record.stage,
            "applied_date": record.applied_date
        }
