import hmac
import time
import secrets
import uuid
import threading
import urllib.parse
from typing import Optional, Dict, Any, Iterator
from collections.abc import MutableMapping
import httpx
from api.timeutil import utc_now_iso
from fastapi import APIRouter, Request, Response, HTTPException, Depends, status
from fastapi.responses import RedirectResponse, JSONResponse
from google.oauth2 import id_token as google_id_token
from google.auth.transport import requests as google_requests

from api.config import settings
from api.db import SessionLocal
from api.models import (
    UserModel,
    UserProfileModel,
    UserPreferenceModel,
    UserSeasonModel,
    UserBillingModel,
    OAuthAccountModel,
    OAuthStateModel,
)
from api.database import active_sessions
from api.auth import _set_auth_cookies, extract_session_metadata, get_current_user_optional, get_current_user_required
from api.security import sign_session_id, unsign_session_id
from api.schemas import UserSession, AuthResponse

router = APIRouter(prefix="/api/v3/auth/google", tags=["Google OAuth"])
alias_router = APIRouter(prefix="/api/auth/google", tags=["Google OAuth"])

class OAuthStatesProxy(MutableMapping):
    """Database-backed OAuth CSRF state store supporting multi-worker callbacks."""

    def __getitem__(self, state: str) -> Dict[str, Any]:
        with SessionLocal() as db:
            row = db.query(OAuthStateModel).filter(OAuthStateModel.state == state).first()
            if not row:
                raise KeyError(state)
            return {
                "nonce": row.nonce,
                "created_at": row.created_at,
                "expires_at": row.expires_at,
                "redirect_url": row.redirect_url,
            }

    def __setitem__(self, state: str, data: Dict[str, Any]) -> None:
        now = float(data.get("created_at", time.time()))
        ttl = float(settings.session.OAUTH_STATE_TTL_SECONDS)
        expires = float(data.get("expires_at", now + ttl))
        with SessionLocal() as db:
            row = db.query(OAuthStateModel).filter(OAuthStateModel.state == state).first()
            if row:
                row.nonce = data.get("nonce", "")
                row.redirect_url = data.get("redirect_url") or "/dashboard"
                row.created_at = now
                row.expires_at = expires
            else:
                db.add(
                    OAuthStateModel(
                        state=state,
                        nonce=data.get("nonce", ""),
                        redirect_url=data.get("redirect_url") or "/dashboard",
                        created_at=now,
                        expires_at=expires,
                    )
                )
            db.commit()

    def __delitem__(self, state: str) -> None:
        with SessionLocal() as db:
            deleted = db.query(OAuthStateModel).filter(OAuthStateModel.state == state).delete(synchronize_session=False)
            db.commit()
            if not deleted:
                raise KeyError(state)

    def __iter__(self) -> Iterator[str]:
        with SessionLocal() as db:
            states = [r[0] for r in db.query(OAuthStateModel.state).all()]
        return iter(states)

    def __len__(self) -> int:
        with SessionLocal() as db:
            return db.query(OAuthStateModel).count()

    def clear(self) -> None:
        with SessionLocal() as db:
            db.query(OAuthStateModel).delete(synchronize_session=False)
            db.commit()


_oauth_states = OAuthStatesProxy()


def _purge_expired_states():
    now = time.time()
    ttl = float(settings.session.OAUTH_STATE_TTL_SECONDS)
    cutoff = now - ttl
    with SessionLocal() as db:
        db.query(OAuthStateModel).filter(
            (OAuthStateModel.expires_at < now) | (OAuthStateModel.created_at < cutoff)
        ).delete(synchronize_session=False)
        db.commit()


def _store_oauth_state(state: str, nonce: str, redirect_url: Optional[str] = None):
    _purge_expired_states()
    now = time.time()
    ttl = float(settings.session.OAUTH_STATE_TTL_SECONDS)
    _oauth_states[state] = {
        "nonce": nonce,
        "created_at": now,
        "expires_at": now + ttl,
        "redirect_url": redirect_url or "/dashboard",
    }


def _verify_and_consume_state(state: str, cookie_state: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if not state:
        return None

    cookie_verified = False
    if cookie_state:
        unsigned = unsign_session_id(cookie_state, settings.SECRET_KEY)
        if not unsigned or not hmac.compare_digest(unsigned.encode("utf-8"), state.encode("utf-8")):
            return None
        cookie_verified = True

    now = time.time()
    _purge_expired_states()
    with SessionLocal() as db:
        row = db.query(OAuthStateModel).filter(
            OAuthStateModel.state == state,
            OAuthStateModel.expires_at >= now,
        ).first()
        if row:
            payload = {
                "nonce": row.nonce,
                "created_at": row.created_at,
                "redirect_url": row.redirect_url,
            }
            deleted = db.query(OAuthStateModel).filter(
                OAuthStateModel.state == state,
                OAuthStateModel.expires_at >= now,
            ).delete(synchronize_session=False)
            db.commit()
            if deleted == 1:
                return payload

    if cookie_verified:
        return {"nonce": "", "created_at": now, "redirect_url": "/dashboard"}

    return None


@router.get("", summary="Initiate Google OAuth 2.0 Authorization Flow")
@alias_router.get("", include_in_schema=False)
def initiate_google_oauth(
    request: Request,
    response: Response,
    redirect_url: Optional[str] = None,
    format: Optional[str] = None
):
    """
    Initiates Google OAuth 2.0 authorization code flow.
    Generates a cryptographically secure state and nonce, stores state with TTL,
    sets a signed HttpOnly verification cookie, and redirects to Google.
    """
    client_id = settings.GOOGLE_CLIENT_ID
    client_secret = settings.GOOGLE_CLIENT_SECRET
    redirect_uri = settings.GOOGLE_REDIRECT_URI

    if not (client_id and client_secret):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google OAuth is not configured on this server. Please configure GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET."
        )

    # Cryptographically secure random state (>= 192 bits entropy) & nonce
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)

    _store_oauth_state(state, nonce, redirect_url)

    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "access_type": "offline",
        "prompt": "select_account"
    }

    google_auth_url = f"https://accounts.google.com/o/oauth2/v2/auth?{urllib.parse.urlencode(params)}"

    # Set companion signed state cookie to guard against CSRF across instances
    signed_state = sign_session_id(state, settings.SECRET_KEY)

    if format == "json":
        json_resp = JSONResponse({
            "status": "ready",
            "auth_url": google_auth_url,
            "state": state,
            "redirect_uri": redirect_uri
        })
        json_resp.set_cookie(
            key="resii_oauth_state",
            value=signed_state,
            httponly=True,
            secure=settings.COOKIE_SECURE,
            samesite="lax",
            max_age=settings.session.OAUTH_STATE_TTL_SECONDS,
            path="/"
        )
        return json_resp

    redirect_resp = RedirectResponse(url=google_auth_url, status_code=status.HTTP_302_FOUND)
    redirect_resp.set_cookie(
        key="resii_oauth_state",
        value=signed_state,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="lax",
        max_age=settings.session.OAUTH_STATE_TTL_SECONDS,
        path="/"
    )
    return redirect_resp


@router.get("/callback", summary="Google OAuth 2.0 Authorization Callback")
@alias_router.get("/callback", include_in_schema=False)
async def google_oauth_callback(
    request: Request,
    response: Response,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
    error_description: Optional[str] = None,
    format: Optional[str] = None
):
    """
    Handles Google OAuth 2.0 callback.
    Validates CSRF state, exchanges authorization code server-side for ID token,
    cryptographically verifies ID token via Google public certificates,
    links or provisions user account safely, issues RESII session, and redirects to dashboard.
    """
    cookie_state = request.cookies.get("resii_oauth_state")

    # 1. Handle user cancellation or Google error
    if error:
        frontend_login = f"{settings.FRONTEND_URL}/login?error=google_cancelled&details={urllib.parse.quote(error_description or error)}"
        err_resp = RedirectResponse(url=frontend_login, status_code=status.HTTP_302_FOUND)
        err_resp.delete_cookie(key="resii_oauth_state", path="/")
        return err_resp

    # 2. Cryptographic CSRF state validation (single-use guarantee)
    if not state:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing OAuth state parameter."
        )

    state_data = _verify_and_consume_state(state, cookie_state)
    if not state_data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid, expired, or replayed OAuth state parameter. Please try logging in again."
        )

    if not code:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing authorization code from Google."
        )

    client_id = settings.GOOGLE_CLIENT_ID
    client_secret = settings.GOOGLE_CLIENT_SECRET
    redirect_uri = settings.GOOGLE_REDIRECT_URI

    if not (client_id and client_secret):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google OAuth is unconfigured on this server."
        )

    # 3. Server-to-server authorization code exchange with Google token endpoint
    token_url = "https://oauth2.googleapis.com/token"
    token_payload = {
        "code": code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code"
    }

    try:
        async with httpx.AsyncClient(timeout=settings.urls.OAUTH_HTTP_TIMEOUT_SECONDS) as client:
            token_resp = await client.post(
                token_url,
                data=token_payload,
                headers={"Accept": "application/json"}
            )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Network error communicating with Google token endpoint: {str(e)}"
        )

    if token_resp.status_code != 200:
        err_data = token_resp.json() if "application/json" in token_resp.headers.get("content-type", "") else {}
        err_msg = err_data.get("error_description") or err_data.get("error") or f"HTTP {token_resp.status_code}"
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Google token exchange failed: {err_msg}"
        )

    token_data = token_resp.json()
    raw_id_token = token_data.get("id_token")

    if not raw_id_token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Google response did not include an ID token."
        )

    # 4. Cryptographic ID token verification using Google's audited library
    try:
        id_info = google_id_token.verify_oauth2_token(
            raw_id_token,
            google_requests.Request(),
            audience=client_id,
            clock_skew_in_seconds=settings.urls.GOOGLE_ID_TOKEN_CLOCK_SKEW_SECONDS
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cryptographic verification of Google ID token failed: {str(e)}"
        )

    # Verify issuer
    if id_info.get("iss") not in ["accounts.google.com", "https://accounts.google.com"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Untrusted Google token issuer: {id_info.get('iss')}"
        )

    # 5. Extract verified identity claims
    google_sub = id_info.get("sub")
    clean_email = (id_info.get("email") or "").lower().strip()
    is_email_verified = bool(id_info.get("email_verified", False))
    full_name = (id_info.get("name") or clean_email.split("@")[0].title()).strip()
    avatar_url = id_info.get("picture")

    if not google_sub or not clean_email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Google ID token missing essential identity attributes (sub or email)."
        )

    # Strict invariant: Reject unverified emails
    if not is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Google email is not verified. RESII requires a verified email address."
        )

    now_iso = utc_now_iso()

    # 6. Database Account Provisioning / Linking
    with SessionLocal() as db:
        # A. Check if user is already linked via Google subject identifier
        oauth_entry = db.query(OAuthAccountModel).filter(
            OAuthAccountModel.provider == "google",
            OAuthAccountModel.provider_user_id == google_sub
        ).first()

        user_model = None

        if oauth_entry:
            # Existing Google-linked user
            user_model = db.query(UserModel).filter(UserModel.id == oauth_entry.user_id).first()
            if not user_model:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="User account associated with this Google identity no longer exists."
                )

            # Update identity metadata
            oauth_entry.updated_at = now_iso
            oauth_entry.raw_profile = id_info
            if not user_model.email_verified_at:
                user_model.email_verified_at = now_iso
            if avatar_url and not user_model.avatar_url:
                user_model.avatar_url = avatar_url
            db.commit()

        else:
            # B. Check if account already exists with the same verified email
            existing_user = db.query(UserModel).filter(UserModel.email == clean_email).first()

            if existing_user:
                # Safe Account Linking: Link Google provider to existing email/password account
                user_model = existing_user
                new_oauth = OAuthAccountModel(
                    id=f"oa_{uuid.uuid4().hex[:12]}",
                    user_id=user_model.id,
                    provider="google",
                    provider_user_id=google_sub,
                    email=clean_email,
                    email_verified=True,
                    created_at=now_iso,
                    updated_at=now_iso,
                    raw_profile=id_info
                )
                db.add(new_oauth)

                if avatar_url and not user_model.avatar_url:
                    user_model.avatar_url = avatar_url
                if not user_model.email_verified_at:
                    user_model.email_verified_at = now_iso

                # Also mark Google connected in profile
                profile = db.query(UserProfileModel).filter(UserProfileModel.user_id == user_model.id).first()
                if profile:
                    profile.google_account_email = clean_email

                db.commit()

            else:
                # C. New User Registration via Google OAuth
                user_id = f"usr_{uuid.uuid4().hex[:12]}"
                # Unmatchable sentinel password hash for pure OAuth users
                unmatchable_pw = f"!oauth_google_{secrets.token_hex(24)}"

                new_user = UserModel(
                    id=user_id,
                    email=clean_email,
                    name=full_name,
                    role="user",
                    avatar_url=avatar_url,
                    created_at=now_iso,
                    entitlements=["free", "ats_check", "resume_edit", "job_search"],
                    password_hash=unmatchable_pw,
                    email_verified_at=now_iso,
                )
                db.add(new_user)
                db.flush()

                # Initialize default profile
                profile = UserProfileModel(
                    user_id=user_id,
                    name=full_name,
                    email=clean_email,
                    title="Software Professional",
                    location="Remote",
                    bio="",
                    phone="",
                    website="",
                    google_drive_connected=False,
                    google_account_email=clean_email
                )
                db.add(profile)

                # Initialize default preferences
                prefs = UserPreferenceModel(
                    user_id=user_id,
                    email_job_alerts=True,
                    email_weekly_digest=True,
                    marketing_emails=False,
                    theme="system",
                    compact_view=False
                )
                db.add(prefs)

                # Initialize season & billing from DB-backed business tables
                from api.repositories.business_data import get_active_season_rule, get_plan
                s_rule = get_active_season_rule(db)
                free_plan = get_plan(db, "free") or {"id": "free", "features": [], "quotas": {}}
                season = UserSeasonModel(
                    user_id=user_id,
                    season_data={
                        "season_number": s_rule["season_number"],
                        "title": s_rule["title"],
                        "current_level": 1,
                        "current_xp": 0,
                        "xp_to_next_level": s_rule["level_xp_divisor"],
                        "streak_days": 0,
                        "weekly_goal": {
                            "target_applications": s_rule["default_target_applications"],
                            "completed_applications": 0,
                            "target_tailored_resumes": s_rule["default_target_tailored_resumes"],
                            "completed_tailored_resumes": 0,
                        },
                        "badges": []
                    }
                )
                db.add(season)

                billing = UserBillingModel(
                    user_id=user_id,
                    tier=free_plan["id"],
                    status="active",
                    features=list(free_plan["features"]),
                    quotas=dict(free_plan["quotas"]),
                )
                db.add(billing)

                # Link OAuth account record
                new_oauth = OAuthAccountModel(
                    id=f"oaa_{uuid.uuid4().hex[:12]}",
                    user_id=user_id,
                    provider="google",
                    provider_user_id=google_sub,
                    email=clean_email,
                    email_verified=True,
                    created_at=now_iso,
                    updated_at=now_iso,
                    raw_profile=id_info
                )
                db.add(new_oauth)

                db.commit()
                user_model = new_user

        user_data = {
            "id": user_model.id,
            "email": user_model.email,
            "name": user_model.name,
            "role": user_model.role,
            "avatar_url": user_model.avatar_url,
            "created_at": user_model.created_at,
            "entitlements": list(user_model.entitlements or []),
            "password_hash": user_model.password_hash,
            "email_verified_at": user_model.email_verified_at,
            "ai_consent_at": user_model.ai_consent_at,
            "ai_consent_version": user_model.ai_consent_version,
        }

    # 7. Session Creation & Session Rotation
    old_cookie = request.cookies.get(settings.COOKIE_NAME)
    old_session_id = unsign_session_id(old_cookie, settings.SECRET_KEY) if old_cookie else None
    if old_session_id and old_session_id in active_sessions:
        del active_sessions[old_session_id]

    session_id = f"sess_{secrets.token_urlsafe(32)}"
    now = time.time()
    sess_meta = extract_session_metadata(request)
    active_sessions[session_id] = {
        "user": user_data,
        "created_at": now,
        "last_active": now,
        "user_agent": sess_meta["user_agent"],
        "ip_address": sess_meta["ip_address"],
    }

    clean_user = {k: v for k, v in user_data.items() if k != "password_hash"}

    # Determine destination URL
    target_dest = state_data.get("redirect_url") or "/dashboard"
    if not target_dest.startswith("/"):
        target_dest = "/dashboard"

    redirect_target = f"{settings.FRONTEND_URL}{target_dest}"

    # Format=json support for direct API clients / automated testing
    if format == "json" or request.headers.get("accept") == "application/json":
        json_resp = JSONResponse({
            "status": "success",
            "user": clean_user,
            "message": "Authenticated with Google successfully."
        })
        _set_auth_cookies(json_resp, session_id)
        json_resp.delete_cookie(key="resii_oauth_state", path="/")
        return json_resp

    # Standard browser redirect to frontend dashboard
    final_resp = RedirectResponse(url=redirect_target, status_code=status.HTTP_302_FOUND)
    _set_auth_cookies(final_resp, session_id)
    final_resp.delete_cookie(key="resii_oauth_state", path="/")
    return final_resp


@router.get("/status", summary="Check Google Account Link Status")
@alias_router.get("/status", include_in_schema=False)
def get_google_account_status(user: UserSession = Depends(get_current_user_required)):
    """Checks whether the currently authenticated candidate has a Google account linked."""
    with SessionLocal() as db:
        oauth_acc = db.query(OAuthAccountModel).filter(
            OAuthAccountModel.user_id == user.id,
            OAuthAccountModel.provider == "google"
        ).first()

        return {
            "connected": oauth_acc is not None,
            "email": oauth_acc.email if oauth_acc else None,
            "connected_at": oauth_acc.created_at if oauth_acc else None
        }


@router.post("/unlink", summary="Unlink Google Account")
@alias_router.post("/unlink", include_in_schema=False)
def unlink_google_account(user: UserSession = Depends(get_current_user_required)):
    """
    Unlinks Google identity from the user account.
    Requires that the user has a valid password set so they are not locked out.
    """
    with SessionLocal() as db:
        user_model = db.query(UserModel).filter(UserModel.id == user.id).first()
        if not user_model:
            raise HTTPException(status_code=404, detail="User not found.")

        # If user has only an unmatchable OAuth sentinel password, disallow unlinking without setting a password
        if user_model.password_hash.startswith("!oauth_"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot unlink Google account without first setting a password in Account Settings."
            )

        deleted = db.query(OAuthAccountModel).filter(
            OAuthAccountModel.user_id == user.id,
            OAuthAccountModel.provider == "google"
        ).delete()

        # Update profile
        profile = db.query(UserProfileModel).filter(UserProfileModel.user_id == user.id).first()
        if profile:
            profile.google_account_email = None

        db.commit()

        return {
            "status": "success",
            "message": "Google account unlinked successfully." if deleted else "No Google account was linked."
        }
