import os
import json
import time
import zipfile
import tempfile
from typing import Optional, Dict, Any, List
from fastapi import APIRouter, HTTPException, Depends, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
import copy
from api.auth import get_current_user_required, get_current_session_id, mask_ip_address, parse_device_label
from api.schemas import UserSession
from api.db import SessionLocal
from api.models import (
    Base,
    UserProfileModel,
    UserPreferenceModel,
    UserModel,
    OAuthAccountModel,
    SessionModel,
    ExtensionTokenModel,
    ResumeModel,
    TailoredResumeModel,
    TailorReviewModel,
    TailorEventModel,
    JobApplicationModel,
    SavedSearchModel,
    AutoApplyPreferenceModel,
    CandidateFactsModel,
    SubmissionHistoryModel,
    CoverLetterModel,
    UserBillingModel,
    UserSeasonModel,
    AIProviderSettingModel,
    AIUsageLogModel,
    ManagedFileModel,
)
from api.config import settings
from api.constants import EXPORT_JSON_INDENT, EXPORT_SPOOL_MEMORY_BYTES
from api.rate_limiter import check_rate_limit
from api.security import verify_password
from api.timeutil import utc_now_iso
from api.ai.privacy import get_ai_provider_disclosure

router = APIRouter(prefix="/api/account", tags=["Account"])

class UpdateProfileRequest(BaseModel):
    name: Optional[str] = None
    title: Optional[str] = None
    location: Optional[str] = None
    bio: Optional[str] = None
    phone: Optional[str] = None
    website: Optional[str] = None

class UpdatePreferencesRequest(BaseModel):
    email_job_alerts: Optional[bool] = None
    email_weekly_digest: Optional[bool] = None
    marketing_emails: Optional[bool] = None
    theme: Optional[str] = None
    compact_view: Optional[bool] = None

def _get_user_profile(user_id: str, email: str = "") -> Dict[str, Any]:
    with SessionLocal() as db:
        record = db.query(UserProfileModel).filter(UserProfileModel.user_id == user_id).first()
        if record:
            return {
                "name": record.name,
                "email": record.email,
                "title": record.title,
                "location": record.location,
                "bio": record.bio or "",
                "phone": record.phone or "",
                "website": record.website or "",
                "google_drive_connected": record.google_drive_connected,
                "google_account_email": record.google_account_email
            }

        # Query user model to get real name
        user_model = db.query(UserModel).filter(UserModel.id == user_id).first()
        user_name = user_model.name if user_model else (email.split("@")[0].capitalize() if email else "Candidate")
        user_email = user_model.email if user_model else (email or f"{user_id}@resii.dev")

        default_profile = {
            "name": user_name,
            "email": user_email,
            "title": "Software Professional",
            "location": "Remote",
            "bio": "",
            "phone": "",
            "website": "",
            "google_drive_connected": False,
            "google_account_email": None
        }

        try:
            db_record = UserProfileModel(
                user_id=user_id,
                name=user_name,
                email=user_email,
                title="Software Professional",
                location="Remote",
                bio="",
                phone="",
                website="",
                google_drive_connected=False,
                google_account_email=None
            )
            db.add(db_record)
            db.commit()
        except Exception:
            db.rollback()
        return default_profile

def _save_user_profile(user_id: str, profile_data: Dict[str, Any]) -> None:
    with SessionLocal() as db:
        record = db.query(UserProfileModel).filter(UserProfileModel.user_id == user_id).first()
        if record:
            record.name = profile_data.get("name", record.name)
            record.email = profile_data.get("email", record.email)
            record.title = profile_data.get("title", record.title)
            record.location = profile_data.get("location", record.location)
            record.bio = profile_data.get("bio", record.bio)
            record.phone = profile_data.get("phone", record.phone)
            record.website = profile_data.get("website", record.website)
            record.google_drive_connected = profile_data.get("google_drive_connected", record.google_drive_connected)
            record.google_account_email = profile_data.get("google_account_email", record.google_account_email)
            db.commit()
        else:
            try:
                db_record = UserProfileModel(
                    user_id=user_id,
                    name=profile_data.get("name", "User"),
                    email=profile_data.get("email", ""),
                    title=profile_data.get("title"),
                    location=profile_data.get("location"),
                    bio=profile_data.get("bio"),
                    phone=profile_data.get("phone"),
                    website=profile_data.get("website"),
                    google_drive_connected=profile_data.get("google_drive_connected", False),
                    google_account_email=profile_data.get("google_account_email")
                )
                db.add(db_record)
                db.commit()
            except Exception:
                db.rollback()

def _get_user_preferences(user_id: str) -> Dict[str, Any]:
    with SessionLocal() as db:
        record = db.query(UserPreferenceModel).filter(UserPreferenceModel.user_id == user_id).first()
        if record:
            return {
                "email_job_alerts": record.email_job_alerts,
                "email_weekly_digest": record.email_weekly_digest,
                "marketing_emails": record.marketing_emails,
                "theme": record.theme,
                "compact_view": record.compact_view
            }

        default_prefs = {
            "email_job_alerts": True,
            "email_weekly_digest": True,
            "marketing_emails": False,
            "theme": "system",
            "compact_view": False
        }
        try:
            db_record = UserPreferenceModel(
                user_id=user_id,
                email_job_alerts=True,
                email_weekly_digest=True,
                marketing_emails=False,
                theme="system",
                compact_view=False
            )
            db.add(db_record)
            db.commit()
        except Exception:
            db.rollback()
        return default_prefs

def _save_user_preferences(user_id: str, prefs_data: Dict[str, Any]) -> None:
    with SessionLocal() as db:
        record = db.query(UserPreferenceModel).filter(UserPreferenceModel.user_id == user_id).first()
        if record:
            record.email_job_alerts = prefs_data.get("email_job_alerts", record.email_job_alerts)
            record.email_weekly_digest = prefs_data.get("email_weekly_digest", record.email_weekly_digest)
            record.marketing_emails = prefs_data.get("marketing_emails", record.marketing_emails)
            record.theme = prefs_data.get("theme", record.theme)
            record.compact_view = prefs_data.get("compact_view", record.compact_view)
            db.commit()
        else:
            try:
                db_record = UserPreferenceModel(
                    user_id=user_id,
                    email_job_alerts=prefs_data.get("email_job_alerts", True),
                    email_weekly_digest=prefs_data.get("email_weekly_digest", True),
                    marketing_emails=prefs_data.get("marketing_emails", False),
                    theme=prefs_data.get("theme", "system"),
                    compact_view=prefs_data.get("compact_view", False)
                )
                db.add(db_record)
                db.commit()
            except Exception:
                db.rollback()

@router.get("/profile")
def get_profile(user: UserSession = Depends(get_current_user_required)):
    return _get_user_profile(user.id, user.email)

@router.put("/profile")
def update_profile(req: UpdateProfileRequest, user: UserSession = Depends(get_current_user_required)):
    profile = _get_user_profile(user.id, user.email)
    if req.name is not None:
        profile["name"] = req.name
    if req.title is not None:
        profile["title"] = req.title
    if req.location is not None:
        profile["location"] = req.location
    if req.bio is not None:
        profile["bio"] = req.bio
    if req.phone is not None:
        profile["phone"] = req.phone
    if req.website is not None:
        profile["website"] = req.website
    _save_user_profile(user.id, profile)
    return profile

@router.get("/preferences")
def get_preferences(user: UserSession = Depends(get_current_user_required)):
    return _get_user_preferences(user.id)

@router.put("/preferences")
def update_preferences(req: UpdatePreferencesRequest, user: UserSession = Depends(get_current_user_required)):
    prefs = _get_user_preferences(user.id)
    if req.email_job_alerts is not None:
        prefs["email_job_alerts"] = req.email_job_alerts
    if req.email_weekly_digest is not None:
        prefs["email_weekly_digest"] = req.email_weekly_digest
    if req.marketing_emails is not None:
        prefs["marketing_emails"] = req.marketing_emails
    if req.theme is not None:
        prefs["theme"] = req.theme
    if req.compact_view is not None:
        prefs["compact_view"] = req.compact_view
    _save_user_preferences(user.id, prefs)
    return prefs

@router.get("/google-drive/status")
def google_drive_status(user: UserSession = Depends(get_current_user_required)):
    client_id = settings.GOOGLE_CLIENT_ID
    client_secret = settings.GOOGLE_CLIENT_SECRET
    is_configured = bool(client_id and client_secret)

    profile = _get_user_profile(user.id, user.email)
    return {
        "connected": profile.get("google_drive_connected", False) if is_configured else False,
        "email": profile.get("google_account_email") if is_configured else None,
        "configured": is_configured,
        "status": "connected" if (is_configured and profile.get("google_drive_connected")) else ("unconfigured" if not is_configured else "disconnected")
    }

@router.post("/google-drive/connect")
def google_drive_connect(user: UserSession = Depends(get_current_user_required)):
    client_id = settings.GOOGLE_CLIENT_ID
    client_secret = settings.GOOGLE_CLIENT_SECRET
    if not (client_id and client_secret):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Drive integration is unconfigured. Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in production to enable OAuth authorization."
        )

    # In production with OAuth credentials, return the consent URL
    redirect_uri = f"{settings.FRONTEND_URL}/account/google-callback"
    auth_url = (
        f"https://accounts.google.com/o/oauth2/v2/auth?"
        f"client_id={client_id}&"
        f"redirect_uri={redirect_uri}&"
        f"response_type=code&"
        f"scope=https://www.googleapis.com/auth/drive.file&"
        f"access_type=offline&prompt=consent"
    )
    return {
        "status": "auth_required",
        "auth_url": auth_url,
        "message": "Redirect to Google OAuth consent screen."
    }

class AIConsentRequest(BaseModel):
    consented: bool


class DeleteAccountRequest(BaseModel):
    confirmation_phrase: str
    password: Optional[str] = None
    google_id_token: Optional[str] = None


@router.get("/ai-consent")
def get_ai_consent(user: UserSession = Depends(get_current_user_required)):
    """Returns current user's AI consent record, disclosure metadata, and recent provider usage logs."""
    disclosure = get_ai_provider_disclosure()
    with SessionLocal() as db:
        db_user = db.query(UserModel).filter(UserModel.id == user.id).first()
        recent_logs = (
            db.query(AIUsageLogModel)
            .filter(AIUsageLogModel.user_id == user.id)
            .order_by(AIUsageLogModel.created_at.desc())
            .limit(settings.privacy.AI_USAGE_LOG_DISPLAY_LIMIT)
            .all()
        )
        consented_at = db_user.ai_consent_at if db_user else None
        consent_version = db_user.ai_consent_version if db_user else None
        logs_out = [
            {
                "id": log.id,
                "endpoint": log.endpoint,
                "provider": log.provider,
                "model": log.model,
                "consent_version": log.consent_version,
                "pii_minimized": log.pii_minimized,
                "created_at": log.created_at,
            }
            for log in recent_logs
        ]

    required_ver = settings.privacy.AI_CONSENT_VERSION
    return {
        "consented": bool(consented_at and consent_version == required_ver),
        "ai_consent_at": consented_at,
        "ai_consent_version": consent_version,
        "required_version": required_ver,
        "disclosure": disclosure,
        "recent_usage_logs": logs_out,
    }


@router.put("/ai-consent")
def update_ai_consent(req: AIConsentRequest, user: UserSession = Depends(get_current_user_required)):
    """Grants or revokes explicit AI consent for the configured AI_CONSENT_VERSION."""
    now_iso = utc_now_iso()
    required_ver = settings.privacy.AI_CONSENT_VERSION
    with SessionLocal() as db:
        db_user = db.query(UserModel).filter(UserModel.id == user.id).first()
        if not db_user:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.")
        if req.consented:
            db_user.ai_consent_at = now_iso
            db_user.ai_consent_version = required_ver
        else:
            db_user.ai_consent_at = None
            db_user.ai_consent_version = None
        db.commit()
        return {
            "consented": bool(req.consented),
            "ai_consent_at": db_user.ai_consent_at,
            "ai_consent_version": db_user.ai_consent_version,
            "required_version": required_ver,
        }


@router.get("/export")
def export_account_data(request: Request, user: UserSession = Depends(get_current_user_required)):
    """
    Exports all authenticated user data and uploaded/tailored resume files as a size-bounded ZIP stream (GDPR / India DPDP).
    """
    exp_lim, exp_win = settings.rate_limits.get_pair("RATE_LIMIT_ACCOUNT_EXPORT")
    check_rate_limit(request, "account_export", limit=exp_lim, window_seconds=exp_win)

    max_bytes = max(1024, int(settings.privacy.DATA_EXPORT_MAX_BYTES))
    max_files = max(1, int(settings.privacy.DATA_EXPORT_MAX_FILES))
    storage_base = (settings.STORAGE_DIR or "").replace("\\", "/")

    with SessionLocal() as db:
        db_user = db.query(UserModel).filter(UserModel.id == user.id).first()
        if not db_user:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.")

        profile = db.query(UserProfileModel).filter(UserProfileModel.user_id == user.id).first()
        prefs = db.query(UserPreferenceModel).filter(UserPreferenceModel.user_id == user.id).first()
        oauths = db.query(OAuthAccountModel).filter(OAuthAccountModel.user_id == user.id).all()
        sessions = db.query(SessionModel).filter(SessionModel.user_id == user.id).all()
        ext_tokens = db.query(ExtensionTokenModel).filter(ExtensionTokenModel.user_id == user.id).all()
        resumes = db.query(ResumeModel).filter(ResumeModel.user_id == user.id).all()
        tailored = db.query(TailoredResumeModel).filter(TailoredResumeModel.user_id == user.id).all()
        reviews = db.query(TailorReviewModel).filter(TailorReviewModel.user_id == user.id).all()
        events = db.query(TailorEventModel).filter(TailorEventModel.user_id == user.id).all()
        apps = db.query(JobApplicationModel).filter(JobApplicationModel.user_id == user.id).all()
        searches = db.query(SavedSearchModel).filter(SavedSearchModel.user_id == user.id).all()
        auto_pref = db.query(AutoApplyPreferenceModel).filter(AutoApplyPreferenceModel.user_id == user.id).first()
        facts = db.query(CandidateFactsModel).filter(CandidateFactsModel.user_id == user.id).first()
        submissions = db.query(SubmissionHistoryModel).filter(SubmissionHistoryModel.user_id == user.id).all()
        cover_letters = db.query(CoverLetterModel).filter(CoverLetterModel.user_id == user.id).all()
        billing = db.query(UserBillingModel).filter(UserBillingModel.user_id == user.id).first()
        season = db.query(UserSeasonModel).filter(UserSeasonModel.user_id == user.id).first()
        ai_cfg = db.query(AIProviderSettingModel).filter(AIProviderSettingModel.user_id == user.id).first()
        ai_logs = db.query(AIUsageLogModel).filter(AIUsageLogModel.user_id == user.id).all()
        managed_files = db.query(ManagedFileModel).filter(ManagedFileModel.user_id == user.id).all()

        export_payload = {
            "exported_at": utc_now_iso(),
            "user": {
                "id": db_user.id,
                "email": db_user.email,
                "name": db_user.name,
                "role": db_user.role,
                "avatar_url": db_user.avatar_url,
                "created_at": db_user.created_at,
                "entitlements": list(db_user.entitlements or []),
                "email_verified_at": db_user.email_verified_at,
            },
            "consent": {
                "ai_consent_at": db_user.ai_consent_at,
                "ai_consent_version": db_user.ai_consent_version,
                "required_version": settings.privacy.AI_CONSENT_VERSION,
            },
            "profile": {
                "name": profile.name,
                "email": profile.email,
                "title": profile.title,
                "location": profile.location,
                "bio": profile.bio,
                "phone": profile.phone,
                "website": profile.website,
                "google_drive_connected": profile.google_drive_connected,
                "google_account_email": profile.google_account_email,
            } if profile else None,
            "preferences": {
                "email_job_alerts": prefs.email_job_alerts,
                "email_weekly_digest": prefs.email_weekly_digest,
                "marketing_emails": prefs.marketing_emails,
                "theme": prefs.theme,
                "compact_view": prefs.compact_view,
            } if prefs else None,
            "oauth_accounts": [
                {
                    "id": o.id,
                    "provider": o.provider,
                    "email": o.email,
                    "email_verified": o.email_verified,
                    "created_at": o.created_at,
                }
                for o in oauths
            ],
            "sessions": [
                {
                    "id": s.id,
                    "device_label": parse_device_label(s.user_agent or ""),
                    "masked_ip": mask_ip_address(s.ip_address or "unknown"),
                    "created_at": s.created_at,
                    "last_active": s.last_active,
                    "revoked": s.revoked,
                    "revoked_at": s.revoked_at,
                }
                for s in sessions
            ],
            "extension_tokens": [
                {
                    "id": et.id,
                    "name": et.name,
                    "created_at": et.created_at,
                    "expires_at": et.expires_at,
                    "last_used_at": et.last_used_at,
                    "revoked": et.revoked,
                    "revoked_at": et.revoked_at,
                    "scope": et.scope,
                }
                for et in ext_tokens
            ],
            "resumes": [
                {
                    "id": r.id,
                    "title": r.title,
                    "version": r.version,
                    "is_primary": r.is_primary,
                    "ats_score": r.ats_score,
                    "active_template": r.active_template,
                    "target_role": r.target_role,
                    "target_company": r.target_company,
                    "original_format": r.original_format,
                    "created_at": r.created_at,
                    "updated_at": r.updated_at,
                    "document": r.document,
                }
                for r in resumes
            ],
            "tailored_resumes": [
                {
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
                }
                for tr in tailored
            ],
            "tailor_reviews": [
                {
                    "id": rv.id,
                    "resume_id": rv.resume_id,
                    "job_title": rv.job_title,
                    "company_name": rv.company_name,
                    "status": rv.status,
                    "suggestions": rv.suggestions,
                    "created_at": rv.created_at,
                }
                for rv in reviews
            ],
            "tailor_events": [
                {
                    "id": ev.id,
                    "review_id": ev.review_id,
                    "action": ev.action,
                    "line_id": ev.line_id,
                    "original_text": ev.original_text,
                    "new_text": ev.new_text,
                    "reason": ev.reason,
                    "timestamp": ev.timestamp,
                }
                for ev in events
            ],
            "applications": [
                {
                    "id": a.id,
                    "job_id": a.job_id,
                    "title": a.title,
                    "company": a.company,
                    "location": a.location,
                    "salary_range": a.salary_range,
                    "stage": a.stage,
                    "match_percentage": a.match_percentage,
                    "applied_date": a.applied_date,
                    "notes": a.notes,
                    "created_at": a.created_at,
                }
                for a in apps
            ],
            "saved_searches": [
                {
                    "id": ss.id,
                    "name": ss.name,
                    "query": ss.query,
                    "is_remote": ss.is_remote,
                    "created_at": ss.created_at,
                }
                for ss in searches
            ],
            "auto_apply_preferences": {
                "enabled": auto_pref.enabled,
                "target_roles": auto_pref.target_roles,
                "min_salary": auto_pref.min_salary,
                "remote_only": auto_pref.remote_only,
                "min_match_threshold": auto_pref.min_match_threshold,
                "daily_submission_limit": auto_pref.daily_submission_limit,
            } if auto_pref else None,
            "candidate_facts": copy.deepcopy(facts.facts) if facts else {},
            "submission_history": [
                {
                    "id": sh.id,
                    "company": sh.company,
                    "role": sh.role,
                    "submitted_at": sh.submitted_at,
                    "match_percentage": sh.match_percentage,
                    "status": sh.status,
                    "form_provider": sh.form_provider,
                }
                for sh in submissions
            ],
            "cover_letters": [
                {
                    "id": cl.id,
                    "job_title": cl.job_title,
                    "company_name": cl.company_name,
                    "tone": cl.tone,
                    "length": cl.length,
                    "content": cl.content,
                    "paragraphs": cl.paragraphs,
                    "grounded_claims": cl.grounded_claims,
                    "created_at": cl.created_at,
                }
                for cl in cover_letters
            ],
            "billing": {
                "tier": billing.tier,
                "status": billing.status,
                "renewal_date": billing.renewal_date,
                "features": billing.features,
                "quotas": billing.quotas,
                "payment_history": billing.payment_history,
            } if billing else None,
            "season": copy.deepcopy(season.season_data) if season else None,
            "ai_provider_settings": {
                "provider": ai_cfg.provider,
                "model": ai_cfg.model,
                "base_url": ai_cfg.base_url,
                "api_key_redacted": ai_cfg.api_key_redacted,
                "api_key_backup_redacted": ai_cfg.api_key_backup_redacted,
            } if ai_cfg else None,
            "ai_usage_logs": [
                {
                    "id": lg.id,
                    "endpoint": lg.endpoint,
                    "provider": lg.provider,
                    "model": lg.model,
                    "consent_version": lg.consent_version,
                    "pii_minimized": lg.pii_minimized,
                    "created_at": lg.created_at,
                }
                for lg in ai_logs
            ],
        }

        disk_entries: List[Dict[str, str]] = []
        seen_paths = set()
        for mf in managed_files:
            safe_name = os.path.basename((mf.storage_path or "").replace("\\", "/"))
            if safe_name and safe_name not in seen_paths:
                seen_paths.add(safe_name)
                disk_entries.append({
                    "disk_path": os.path.join(storage_base, safe_name),
                    "arcname": f"files/uploads/{mf.id}_{os.path.basename(mf.original_filename or safe_name)}",
                })
        for tr in tailored:
            safe_name = os.path.basename((tr.tailored_file_path or "").replace("\\", "/"))
            if safe_name and safe_name not in seen_paths:
                seen_paths.add(safe_name)
                disk_entries.append({
                    "disk_path": os.path.join(storage_base, safe_name),
                    "arcname": f"files/tailored/{tr.id}_{os.path.basename(tr.tailored_filename or safe_name)}",
                })

    spool = tempfile.SpooledTemporaryFile(max_size=min(max_bytes, EXPORT_SPOOL_MEMORY_BYTES))
    json_bytes = json.dumps(export_payload, indent=EXPORT_JSON_INDENT, default=str).encode("utf-8")
    running_bytes = len(json_bytes)
    if running_bytes > max_bytes:
        spool.close()
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Export JSON payload exceeds configured DATA_EXPORT_MAX_BYTES.",
        )

    files_written = 1  # data.json
    omitted_files: List[str] = []
    with zipfile.ZipFile(spool, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("data.json", json_bytes)
        for item in disk_entries:
            if files_written >= max_files:
                omitted_files.append(item["arcname"])
                continue
            fpath = item["disk_path"]
            if os.path.isfile(fpath):
                fsize = os.path.getsize(fpath)
                if running_bytes + fsize > max_bytes:
                    omitted_files.append(item["arcname"])
                    continue
                zf.write(fpath, arcname=item["arcname"])
                running_bytes += fsize
                files_written += 1
        if omitted_files:
            zf.writestr("OMITTED_FILES.txt", "\n".join(omitted_files))
            files_written += 1

    total_zip_bytes = spool.tell()
    spool.seek(0)

    def _stream_zip():
        try:
            while chunk := spool.read(65536):
                yield chunk
        finally:
            spool.close()

    headers = {
        "Content-Disposition": 'attachment; filename="rezifi-data-export.zip"',
        "X-Export-File-Count": str(files_written),
        "X-Export-Bytes": str(total_zip_bytes),
    }
    return StreamingResponse(_stream_zip(), media_type="application/zip", headers=headers)


@router.post("/delete")
def delete_account(
    req: DeleteAccountRequest,
    request: Request,
    response: Response,
    user: UserSession = Depends(get_current_user_required),
):
    """
    Irreversibly deletes the authenticated account and all user-owned database rows and uploaded artifacts.
    Requires exact confirmation phrase and password (or fresh Google re-auth for OAuth-only users).
    """
    del_lim, del_win = settings.rate_limits.get_pair("RATE_LIMIT_ACCOUNT_DELETE")
    check_rate_limit(request, "account_delete", limit=del_lim, window_seconds=del_win)

    expected_phrase = settings.privacy.ACCOUNT_DELETE_CONFIRMATION_PHRASE
    if (req.confirmation_phrase or "").strip() != expected_phrase:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Confirmation phrase must exactly match '{expected_phrase}'.",
        )

    current_session_id = get_current_session_id(request)
    storage_base = (settings.STORAGE_DIR or "").replace("\\", "/")
    files_to_remove: List[str] = []
    deleted_counts: Dict[str, int] = {}

    with SessionLocal() as db:
        db_user = db.query(UserModel).filter(UserModel.id == user.id).first()
        if not db_user:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.")

        is_oauth_only = (db_user.password_hash or "").startswith("!oauth_")
        if not is_oauth_only:
            if not req.password or not verify_password(db_user.password_hash, req.password):
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid password confirmation.")
        else:
            reauth_ok = False
            if req.google_id_token and settings.GOOGLE_CLIENT_ID:
                try:
                    from google.oauth2 import id_token as google_id_token_lib
                    from google.auth.transport import requests as google_requests
                    id_info = google_id_token_lib.verify_oauth2_token(
                        req.google_id_token,
                        google_requests.Request(),
                        settings.GOOGLE_CLIENT_ID,
                        clock_skew_in_seconds=settings.urls.GOOGLE_ID_TOKEN_CLOCK_SKEW_SECONDS,
                    )
                    sub = id_info.get("sub")
                    linked = db.query(OAuthAccountModel).filter(
                        OAuthAccountModel.user_id == user.id,
                        OAuthAccountModel.provider == "google",
                        OAuthAccountModel.provider_user_id == sub,
                    ).first()
                    if linked and id_info.get("email_verified"):
                        reauth_ok = True
                except Exception:
                    reauth_ok = False

            if not reauth_ok and current_session_id:
                sess_row = db.query(SessionModel).filter(
                    SessionModel.id == current_session_id,
                    SessionModel.user_id == user.id,
                    SessionModel.revoked == False,
                ).first()
                has_oauth = db.query(OAuthAccountModel).filter(OAuthAccountModel.user_id == user.id).first() is not None
                if has_oauth and sess_row and (time.time() - sess_row.created_at) <= float(settings.privacy.OAUTH_REAUTH_MAX_AGE_SECONDS):
                    reauth_ok = True

            if not reauth_ok:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Fresh Google re-authentication is required to delete an OAuth-only account.",
                )

        # Collect uploaded + tailored file basenames before deleting rows
        for mf in db.query(ManagedFileModel).filter(ManagedFileModel.user_id == user.id).all():
            safe_name = os.path.basename((mf.storage_path or "").replace("\\", "/"))
            if safe_name:
                files_to_remove.append(safe_name)
        for tr in db.query(TailoredResumeModel).filter(TailoredResumeModel.user_id == user.id).all():
            safe_name = os.path.basename((tr.tailored_file_path or "").replace("\\", "/"))
            if safe_name:
                files_to_remove.append(safe_name)

        # Introspect Base.metadata.sorted_tables in reverse dependency order so every FK child is deleted first
        for table in reversed(Base.metadata.sorted_tables):
            if table.name == "users":
                continue
            fk_user_cols = [
                col for col in table.columns
                if any(fk.column.table.name == "users" for fk in col.foreign_keys)
            ]
            if not fk_user_cols and "user_id" in table.c:
                fk_user_cols = [table.c["user_id"]]
            for col in fk_user_cols:
                res = db.execute(table.delete().where(col == user.id))
                cnt = int(res.rowcount or 0)
                if cnt > 0:
                    deleted_counts[table.name] = deleted_counts.get(table.name, 0) + cnt

        users_tbl = Base.metadata.tables["users"]
        u_res = db.execute(users_tbl.delete().where(users_tbl.c.id == user.id))
        deleted_counts["users"] = int(u_res.rowcount or 0)
        db.commit()

    # Post-commit disk file removal
    removed_files_count = 0
    for basename in sorted(set(files_to_remove)):
        target_path = os.path.join(storage_base, basename).replace("\\", "/")
        if os.path.isfile(target_path):
            try:
                os.remove(target_path)
                removed_files_count += 1
            except OSError:
                pass

    response.delete_cookie(key=settings.COOKIE_NAME, path="/")
    response.delete_cookie(key=settings.CSRF_COOKIE_NAME, path="/")

    retention_days = settings.privacy.BACKUP_DELETED_USER_RETENTION_DAYS
    return {
        "status": "deleted",
        "user_id": user.id,
        "deleted_at": utc_now_iso(),
        "deleted_rows": deleted_counts,
        "deleted_files_count": removed_files_count,
        "backup_retention_days": retention_days,
        "backup_retention_note": f"Historical backup snapshots retain point-in-time data for up to {retention_days} day(s) before maintenance scrub.",
    }


@router.post("/google-drive/disconnect")
def google_drive_disconnect(user: UserSession = Depends(get_current_user_required)):
    profile = _get_user_profile(user.id, user.email)
    profile["google_drive_connected"] = False
    profile["google_account_email"] = None
    _save_user_profile(user.id, profile)
    return {"status": "disconnected"}
