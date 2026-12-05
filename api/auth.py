import time
import secrets
import uuid
import hashlib
import hmac
import ipaddress
import logging
from fastapi import APIRouter, Request, Response, HTTPException, Depends, status
from pydantic import BaseModel, EmailStr
from typing import Optional, Dict, Any
from sqlalchemy.exc import IntegrityError
from sqlalchemy import update
from sqlalchemy.orm import Session
from api.config import settings
from api.constants import (
    CODE_EMAIL_NOT_VERIFIED,
    TOKEN_PURPOSE_EMAIL_VERIFICATION,
    TOKEN_PURPOSE_PASSWORD_RESET,
)
from api.schemas import UserSession, LoginRequest, RegisterRequest, AuthResponse, EnabledProvidersResponse
from api.database import active_sessions, users_db, DEMO_USER
from api.db import SessionLocal
from api.models import (
    UserModel,
    UserProfileModel,
    UserPreferenceModel,
    ExtensionTokenModel,
    SessionModel,
    AuthTokenModel,
)
from api.security import (
    verify_password,
    hash_password,
    sign_session_id,
    unsign_session_id,
    generate_csrf_token,
)
from api.rate_limiter import check_rate_limit, limiter, resolve_client_ip
from api.timeutil import utc_now_iso
from api.email_service import send_transactional_email

router = APIRouter(prefix="/api/auth", tags=["auth"])
auth_logger = logging.getLogger("resii.auth")


class PasswordResetRequestBody(BaseModel):
    email: EmailStr


class PasswordResetConfirmBody(BaseModel):
    token: str
    new_password: str


class EmailVerifyRequestBody(BaseModel):
    email: Optional[EmailStr] = None


class EmailVerifyConfirmBody(BaseModel):
    token: str


class ChangePasswordBody(BaseModel):
    current_password: str
    new_password: str


def mask_ip_address(raw_ip: str) -> str:
    """Masks client IP to network prefix for privacy-safe session display and storage."""
    clean = (raw_ip or "").strip()
    if not clean or clean in ("unknown", "testclient"):
        return clean or "unknown"
    try:
        addr = ipaddress.ip_address(clean)
        if isinstance(addr, ipaddress.IPv4Address):
            parts = clean.split(".")
            return f"{parts[0]}.{parts[1]}.{parts[2]}.xxx"
        hextets = addr.exploded.split(":")
        return f"{':'.join(hextets[:4])}::xxx"
    except ValueError:
        return "unknown"


def parse_device_label(user_agent: str) -> str:
    """Derives a readable browser/OS device label from User-Agent without external deps."""
    ua = (user_agent or "").strip()
    if not ua:
        return "Unknown Device"
    ua_l = ua.lower()
    if "testclient" in ua_l or "httpx" in ua_l:
        return "Automated Test Client"
    if "edg/" in ua_l:
        browser = "Edge"
    elif "chrome/" in ua_l or "chromium" in ua_l:
        browser = "Chrome"
    elif "firefox/" in ua_l:
        browser = "Firefox"
    elif "safari/" in ua_l:
        browser = "Safari"
    else:
        browser = "Browser"

    if "windows" in ua_l:
        os_name = "Windows"
    elif "mac os" in ua_l or "macintosh" in ua_l:
        os_name = "macOS"
    elif "android" in ua_l:
        os_name = "Android"
    elif "iphone" in ua_l or "ipad" in ua_l or "ios" in ua_l:
        os_name = "iOS"
    elif "linux" in ua_l:
        os_name = "Linux"
    else:
        os_name = "Unknown OS"
    return f"{browser} on {os_name}"


def extract_session_metadata(request: Optional[Request]) -> Dict[str, Optional[str]]:
    if not request:
        return {"user_agent": None, "ip_address": None}
    ua = (request.headers.get("user-agent") or "")[:512] or None
    client_ip = resolve_client_ip(request)
    return {"user_agent": ua, "ip_address": mask_ip_address(client_ip)}


def validate_password_policy(password: str) -> None:
    """Enforces minimum length and character diversity across registration, reset, and password change."""
    if not password or len(password) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 8 characters long.",
        )
    if not any(c.isalpha() for c in password) or not any(c.isdigit() or not c.isalnum() for c in password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must contain at least one letter and one number or special character.",
        )


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_auth_token(db: Session, user_id: str, purpose: str, ttl_seconds: int) -> str:
    """Generates a single-use cryptographic token, storing only its SHA-256 hash."""
    now = time.time()
    raw_token = secrets.token_urlsafe(32)
    token_row = AuthTokenModel(
        id=f"tok_{uuid.uuid4().hex[:14]}",
        user_id=user_id,
        purpose=purpose,
        token_hash=_hash_token(raw_token),
        created_at=now,
        expires_at=now + float(ttl_seconds),
        consumed_at=None,
    )
    db.add(token_row)
    return raw_token


def consume_auth_token(db: Session, raw_token: str, purpose: str) -> AuthTokenModel:
    """Atomically verifies and marks a single-use auth token consumed."""
    clean_tok = (raw_token or "").strip()
    if not clean_tok:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired token.")
    now = time.time()
    tok_hash = _hash_token(clean_tok)
    token_row = db.query(AuthTokenModel).filter(
        AuthTokenModel.token_hash == tok_hash,
        AuthTokenModel.purpose == purpose,
    ).first()
    if not token_row or token_row.consumed_at is not None or token_row.expires_at < now:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Token is invalid, expired, or already used.")

    updated = db.execute(
        update(AuthTokenModel)
        .where(
            AuthTokenModel.id == token_row.id,
            AuthTokenModel.consumed_at.is_(None),
            AuthTokenModel.expires_at >= now,
        )
        .values(consumed_at=now)
    )
    if updated.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Token has already been used.")
    return token_row


def revoke_all_user_auth(
    db: Session,
    user_id: str,
    exclude_session_id: Optional[str] = None,
) -> Dict[str, int]:
    """Revokes user web sessions (optionally keeping current session) and all extension tokens."""
    now_iso = utc_now_iso()
    sess_stmt = (
        update(SessionModel)
        .where(SessionModel.user_id == user_id, SessionModel.revoked == False)
    )
    if exclude_session_id:
        sess_stmt = sess_stmt.where(SessionModel.id != exclude_session_id)
    sess_res = db.execute(sess_stmt.values(revoked=True, revoked_at=now_iso))

    ext_res = db.execute(
        update(ExtensionTokenModel)
        .where(ExtensionTokenModel.user_id == user_id, ExtensionTokenModel.revoked == False)
        .values(revoked=True, revoked_at=now_iso)
    )
    return {
        "revoked_sessions": int(sess_res.rowcount or 0),
        "revoked_extension_tokens": int(ext_res.rowcount or 0),
    }


def get_current_session_id(request: Request) -> Optional[str]:
    """Extracts the verified web session_id if the request uses a signed cookie or signed bearer session."""
    auth_hdr = request.headers.get("authorization")
    if auth_hdr and auth_hdr.lower().startswith("bearer "):
        raw_token = auth_hdr.split(" ", 1)[1].strip()
        signed = unsign_session_id(raw_token, settings.SECRET_KEY)
        if signed:
            return signed
    cookie_val = request.cookies.get(settings.COOKIE_NAME)
    if cookie_val:
        return unsign_session_id(cookie_val, settings.SECRET_KEY)
    return None

def _set_auth_cookies(response: Response, session_id: str):
    """Sets both signed session cookie and companion CSRF cookie."""
    signed_session = sign_session_id(session_id, settings.SECRET_KEY)
    csrf_token = generate_csrf_token(session_id, settings.SECRET_KEY)

    # 1. HttpOnly signed session cookie
    response.set_cookie(
        key=settings.COOKIE_NAME,
        value=signed_session,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
        max_age=settings.SESSION_MAX_AGE_SECONDS,
        path="/"
    )

    # 2. Companion double-submit CSRF cookie (frontend readable)
    response.set_cookie(
        key=settings.CSRF_COOKIE_NAME,
        value=csrf_token,
        httponly=False,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
        max_age=settings.SESSION_MAX_AGE_SECONDS,
        path="/"
    )

def get_cookie_user(request: Request) -> Optional[UserSession]:
    """
    Validates ONLY signed web session cookies via database-backed active_sessions.
    Never accepts Bearer or X-Extension-Token headers (strict cookie-vs-Bearer separation).
    """
    cookie_val = request.cookies.get(settings.COOKIE_NAME)
    if not cookie_val:
        return None

    session_id = unsign_session_id(cookie_val, settings.SECRET_KEY)
    if not session_id:
        return None

    now = time.time()
    if session_id in active_sessions:
        session_entry = active_sessions[session_id]
        if session_entry.get("revoked", False):
            del active_sessions[session_id]
            return None

        created_at = session_entry.get("created_at", now)
        last_active = session_entry.get("last_active", now)
        if (now - created_at > settings.SESSION_MAX_AGE_SECONDS) or (now - last_active > settings.SESSION_IDLE_TIMEOUT_SECONDS):
            del active_sessions[session_id]
            return None

        session_entry["last_active"] = now
        user_dict = session_entry["user"]
        clean_user = {k: v for k, v in user_dict.items() if k != "password_hash"}
        return UserSession(**clean_user)

    return None


get_current_user = get_cookie_user
get_current_user_optional = get_cookie_user


def extract_extension_token(request: Request) -> Optional[str]:
    """Extracts Bearer or X-Extension-Token credential from request headers."""
    auth_hdr = request.headers.get("authorization")
    if auth_hdr and auth_hdr.lower().startswith("bearer "):
        return auth_hdr.split(" ", 1)[1].strip()
    ext_hdr = request.headers.get("x-extension-token")
    if ext_hdr:
        return ext_hdr.strip()
    return None


def get_extension_bearer_user(request: Request) -> UserSession:
    """
    Authenticates extension requests strictly via Bearer or X-Extension-Token against DB ExtensionTokenModel.
    Never accepts web session cookies. Enforces expires_at, revoked, and throttled last_used_at updates.
    """
    raw_token = extract_extension_token(request)
    if not raw_token or unsign_session_id(raw_token, settings.SECRET_KEY):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Valid extension Bearer token required.",
        )

    now = time.time()
    tok_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    throttle_sec = float(settings.extension.EXTENSION_LAST_USED_THROTTLE_SECONDS)

    try:
        with SessionLocal() as db:
            ext_tok = db.query(ExtensionTokenModel).filter(
                ExtensionTokenModel.token_hash == tok_hash,
                ExtensionTokenModel.revoked == False,
                ExtensionTokenModel.expires_at > now,
            ).first()
            if ext_tok and hmac.compare_digest(ext_tok.token_hash.encode("utf-8"), tok_hash.encode("utf-8")):
                db_user = db.query(UserModel).filter(UserModel.id == ext_tok.user_id).first()
                if db_user:
                    if ext_tok.last_used_at is None or (now - ext_tok.last_used_at) >= throttle_sec:
                        ext_tok.last_used_at = now
                        db.commit()
                    return UserSession(
                        id=db_user.id,
                        email=db_user.email,
                        name=db_user.name,
                        role=db_user.role,
                        avatar_url=db_user.avatar_url,
                        created_at=db_user.created_at,
                        entitlements=db_user.entitlements,
                        email_verified_at=db_user.email_verified_at,
                        ai_consent_at=db_user.ai_consent_at,
                        ai_consent_version=db_user.ai_consent_version,
                    )
    except HTTPException:
        raise
    except Exception:
        pass

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Extension token invalid, expired, or revoked.",
    )


def get_current_user_required(user: Optional[UserSession] = Depends(get_cookie_user)) -> UserSession:
    """Dependency that strictly requires an authenticated web cookie session."""
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required."
        )
    return user


def check_verified_email(user: UserSession) -> UserSession:
    """Enforces REQUIRE_EMAIL_VERIFICATION policy against a resolved UserSession."""
    if settings.security.REQUIRE_EMAIL_VERIFICATION and not user.email_verified_at:
        with SessionLocal() as db:
            db_user = db.query(UserModel).filter(UserModel.id == user.id).first()
            verified_at = db_user.email_verified_at if db_user else None
        if not verified_at:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": CODE_EMAIL_NOT_VERIFIED,
                    "detail": "Email verification is required before using this feature.",
                },
            )
    return user


def require_verified_email(user: UserSession = Depends(get_current_user_required)) -> UserSession:
    """Configurable cookie-auth dependency requiring verified email before extension pairing or LLM use."""
    return check_verified_email(user)


def require_extension_verified_user(user: UserSession = Depends(get_extension_bearer_user)) -> UserSession:
    """Extension Bearer-auth dependency enforcing REQUIRE_EMAIL_VERIFICATION."""
    return check_verified_email(user)

@router.get("/csrf-token")
def get_csrf_token(request: Request, response: Response):
    """
    Issues a CSRF token for the current session or a secure anonymous token.
    Sets the resii_csrf cookie.
    """
    cookie_val = request.cookies.get(settings.COOKIE_NAME)
    session_id = unsign_session_id(cookie_val, settings.SECRET_KEY) if cookie_val else None
    token_seed = session_id if session_id else "anon"
    token = generate_csrf_token(token_seed, settings.SECRET_KEY)

    response.set_cookie(
        key=settings.CSRF_COOKIE_NAME,
        value=token,
        httponly=False,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
        max_age=settings.SESSION_MAX_AGE_SECONDS,
        path="/"
    )
    return {"csrf_token": token}

@router.get("/get-session", response_model=Optional[UserSession])
def get_session(request: Request):
    """
    Returns the authenticated user session, or null if unauthenticated.
    Exact match for Rezifi's GET /api/auth/get-session contract.
    """
    return get_current_user(request)

@router.get("/enabled-providers", response_model=EnabledProvidersResponse)
def enabled_providers():
    providers = ["email"]
    if settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET:
        providers.append("google")
    if settings.RESII_DEMO_MODE and settings.ENVIRONMENT == "development":
        providers.append("demo")
    return EnabledProvidersResponse(
        providers=providers,
        registration_open=True
    )

@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def register(reg_req: RegisterRequest, request: Request, response: Response):
    reg_limit, reg_win = settings.rate_limits.get_pair("RATE_LIMIT_REGISTER")
    check_rate_limit(request, "auth_register", limit=reg_limit, window_seconds=reg_win)

    clean_email = reg_req.email.lower().strip()
    password = reg_req.password
    validate_password_policy(password)

    # Check for existing account
    with SessionLocal() as db:
        existing = db.query(UserModel).filter(UserModel.email == clean_email).first()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email address already exists."
            )

        user_id = f"usr_{uuid.uuid4().hex[:12]}"
        clean_name = (reg_req.name or clean_email.split("@")[0].title()).strip()
        now_iso = utc_now_iso()
        pw_hash = hash_password(password)

        new_user = UserModel(
            id=user_id,
            email=clean_email,
            name=clean_name,
            role="user",
            avatar_url=None,
            created_at=now_iso,
            entitlements=["free", "ats_check", "resume_edit", "job_search"],
            password_hash=pw_hash
        )
        db.add(new_user)

        # Initialize default user profile
        profile = UserProfileModel(
            user_id=user_id,
            name=clean_name,
            email=clean_email,
            title="Software Professional",
            location="Remote",
            bio="",
            phone="",
            website="",
            google_drive_connected=False,
            google_account_email=None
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

        try:
            db.commit()
        except IntegrityError as e:
            db.rollback()
            orig_str = str(getattr(e, "orig", e)).lower()
            err_str = str(e).lower()
            # Enforce duplicate-email mapping ONLY when the email uniqueness constraint failed
            is_email_unique = (
                "users.email" in orig_str
                or "users.email" in err_str
                or ("email" in orig_str and "unique" in orig_str)
            )
            if is_email_unique:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="An account with this email address already exists."
                )
            # Unrelated integrity failure (e.g. check constraint, primary key, null constraint)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Account creation could not be completed due to a database integrity constraint."
            )
        except Exception:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="An unexpected error occurred during account creation."
            )

        user_record = {
            "id": user_id,
            "email": clean_email,
            "name": clean_name,
            "role": "user",
            "avatar_url": None,
            "created_at": now_iso,
            "entitlements": ["free", "ats_check", "resume_edit", "job_search"],
            "password_hash": pw_hash,
            "email_verified_at": None,
            "ai_consent_at": None,
            "ai_consent_version": None,
        }

        if settings.email.EMAIL_FEATURES_ENABLED:
            try:
                verify_tok = create_auth_token(
                    db,
                    user_id=user_id,
                    purpose=TOKEN_PURPOSE_EMAIL_VERIFICATION,
                    ttl_seconds=settings.privacy.EMAIL_VERIFICATION_TOKEN_TTL_SECONDS,
                )
                db.commit()
                verify_url = f"{settings.urls.FRONTEND_URL.rstrip('/')}/verify-email?token={verify_tok}"
                send_transactional_email(
                    to_email=clean_email,
                    purpose=TOKEN_PURPOSE_EMAIL_VERIFICATION,
                    subject="Verify your email address",
                    template_base_name="email_verification",
                    action_url=verify_url,
                    ttl_seconds=settings.privacy.EMAIL_VERIFICATION_TOKEN_TTL_SECONDS,
                )
            except Exception as exc:
                db.rollback()
                auth_logger.warning("Failed to dispatch initial verification email: %s", exc)

    # Session rotation: invalidate existing session if present
    old_cookie = request.cookies.get(settings.COOKIE_NAME)
    old_session_id = unsign_session_id(old_cookie, settings.SECRET_KEY) if old_cookie else None
    if old_session_id and old_session_id in active_sessions:
        del active_sessions[old_session_id]

    session_id = f"sess_{secrets.token_urlsafe(32)}"
    now = time.time()
    sess_meta = extract_session_metadata(request)
    active_sessions[session_id] = {
        "user": user_record,
        "created_at": now,
        "last_active": now,
        "user_agent": sess_meta["user_agent"],
        "ip_address": sess_meta["ip_address"],
    }

    _set_auth_cookies(response, session_id)

    clean_user = {k: v for k, v in user_record.items() if k != "password_hash"}
    return AuthResponse(
        status="success",
        user=UserSession(**clean_user),
        message="Account registered successfully"
    )

@router.post("/login", response_model=AuthResponse)
def login(login_req: LoginRequest, request: Request, response: Response):
    login_limit, login_win = settings.rate_limits.get_pair("RATE_LIMIT_LOGIN")
    check_rate_limit(request, "auth_login", limit=login_limit, window_seconds=login_win)

    email = login_req.email.lower()
    user_record = users_db.get(email)

    if not user_record:
        # Uniform rejection prevents user enumeration and halts auto-registration bypass
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password"
        )

    # Argon2id password verification
    stored_hash = user_record.get("password_hash")
    if not stored_hash or not verify_password(stored_hash, login_req.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password"
        )

    # Session rotation: invalidate existing session if present
    old_cookie = request.cookies.get(settings.COOKIE_NAME)
    old_session_id = unsign_session_id(old_cookie, settings.SECRET_KEY) if old_cookie else None
    if old_session_id and old_session_id in active_sessions:
        del active_sessions[old_session_id]

    # Generate fresh cryptographically secure session ID
    session_id = f"sess_{secrets.token_urlsafe(32)}"
    now = time.time()
    sess_meta = extract_session_metadata(request)
    active_sessions[session_id] = {
        "user": user_record,
        "created_at": now,
        "last_active": now,
        "user_agent": sess_meta["user_agent"],
        "ip_address": sess_meta["ip_address"],
    }

    _set_auth_cookies(response, session_id)

    clean_user = {k: v for k, v in user_record.items() if k != "password_hash"}
    return AuthResponse(
        status="success",
        user=UserSession(**clean_user),
        message="Logged in successfully"
    )

@router.post("/demo-login", response_model=AuthResponse)
def demo_login(request: Request, response: Response):
    """One-click instant login as Alex Rivera (demo account, dev mode only)"""
    # Demo login restricted strictly to dev environment with RESII_DEMO_MODE=true
    if not settings.RESII_DEMO_MODE or settings.ENVIRONMENT != "development":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo login is disabled in this environment."
        )

    demo_limit, demo_win = settings.rate_limits.get_pair("RATE_LIMIT_DEMO_LOGIN")
    check_rate_limit(request, "auth_demo_login", limit=demo_limit, window_seconds=demo_win)

    # Rotate old session if present
    old_cookie = request.cookies.get(settings.COOKIE_NAME)
    old_session_id = unsign_session_id(old_cookie, settings.SECRET_KEY) if old_cookie else None
    if old_session_id and old_session_id in active_sessions:
        del active_sessions[old_session_id]

    session_id = f"sess_{secrets.token_urlsafe(32)}"
    now = time.time()
    sess_meta = extract_session_metadata(request)
    active_sessions[session_id] = {
        "user": DEMO_USER,
        "created_at": now,
        "last_active": now,
        "user_agent": sess_meta["user_agent"],
        "ip_address": sess_meta["ip_address"],
    }

    _set_auth_cookies(response, session_id)

    clean_user = {k: v for k, v in DEMO_USER.items() if k != "password_hash"}
    return AuthResponse(
        status="success",
        user=UserSession(**clean_user),
        message="Logged in as Demo User"
    )

@router.post("/logout")
def logout(response: Response, request: Request):
    cookie_val = request.cookies.get(settings.COOKIE_NAME)
    session_id = unsign_session_id(cookie_val, settings.SECRET_KEY) if cookie_val else None
    if session_id and session_id in active_sessions:
        del active_sessions[session_id]

    response.delete_cookie(key=settings.COOKIE_NAME, path="/")
    response.delete_cookie(key=settings.CSRF_COOKIE_NAME, path="/")
    return {"status": "success", "message": "Logged out"}


@router.post("/password-reset/request")
def request_password_reset(body: PasswordResetRequestBody, request: Request):
    """
    Initiates a password reset link via email.
    Enumeration-safe: rate-limited per IP and per email, always returns an identical payload and padded timing.
    """
    ip_lim, ip_win = settings.rate_limits.get_pair("RATE_LIMIT_PASSWORD_RESET_IP")
    check_rate_limit(request, "auth_pw_reset_ip", limit=ip_lim, window_seconds=ip_win)

    clean_email = body.email.lower().strip()
    em_lim, em_win = settings.rate_limits.get_pair("RATE_LIMIT_PASSWORD_RESET_EMAIL")
    allowed, retry_after = limiter.is_allowed(f"auth_pw_reset_email:{clean_email}", limit=em_lim, window_seconds=em_win)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many password reset requests for this email. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    start_ms = time.monotonic() * 1000.0
    try:
        with SessionLocal() as db:
            user = db.query(UserModel).filter(UserModel.email == clean_email).first()
            if user:
                raw_tok = create_auth_token(
                    db,
                    user_id=user.id,
                    purpose=TOKEN_PURPOSE_PASSWORD_RESET,
                    ttl_seconds=settings.privacy.PASSWORD_RESET_TOKEN_TTL_SECONDS,
                )
                db.commit()
                reset_url = f"{settings.urls.FRONTEND_URL.rstrip('/')}/reset-password?token={raw_tok}"
                send_transactional_email(
                    to_email=clean_email,
                    purpose=TOKEN_PURPOSE_PASSWORD_RESET,
                    subject="Reset your password",
                    template_base_name="password_reset",
                    action_url=reset_url,
                    ttl_seconds=settings.privacy.PASSWORD_RESET_TOKEN_TTL_SECONDS,
                )
    except Exception as exc:
        auth_logger.warning("Password reset dispatch suppressed/logged safely: %s", exc)

    floor_ms = max(0, int(settings.privacy.PASSWORD_RESET_TIMING_FLOOR_MS))
    elapsed_ms = time.monotonic() * 1000.0 - start_ms
    if elapsed_ms < floor_ms:
        time.sleep((floor_ms - elapsed_ms) / 1000.0)

    return {
        "status": "ok",
        "message": "If an account with that email exists, a password reset link has been sent.",
    }


@router.post("/password-reset/confirm")
def confirm_password_reset(body: PasswordResetConfirmBody, response: Response):
    """Validates single-use reset token, updates password, and revokes all sessions & extension tokens."""
    validate_password_policy(body.new_password)

    with SessionLocal() as db:
        token_row = consume_auth_token(db, body.token, TOKEN_PURPOSE_PASSWORD_RESET)
        user = db.query(UserModel).filter(UserModel.id == token_row.user_id).first()
        if not user:
            db.rollback()
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.")

        user.password_hash = hash_password(body.new_password)
        revoked = revoke_all_user_auth(db, user.id, exclude_session_id=None)
        db.commit()

    response.delete_cookie(key=settings.COOKIE_NAME, path="/")
    response.delete_cookie(key=settings.CSRF_COOKIE_NAME, path="/")
    return {
        "status": "password_reset",
        "message": "Password has been reset and all active sessions and extension tokens were revoked.",
        **revoked,
    }


@router.post("/email-verification/request")
def request_email_verification(
    request: Request,
    body: Optional[EmailVerifyRequestBody] = None,
    user: Optional[UserSession] = Depends(get_current_user_optional),
):
    """Requests a fresh single-use email verification link for authenticated users or by email."""
    ip_lim, ip_win = settings.rate_limits.get_pair("RATE_LIMIT_EMAIL_VERIFY_IP")
    check_rate_limit(request, "auth_verify_ip", limit=ip_lim, window_seconds=ip_win)

    target_email = (user.email if user else (body.email.lower().strip() if body and body.email else "")).strip().lower()
    if not target_email:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Authentication or email address required.")

    usr_lim, usr_win = settings.rate_limits.get_pair("RATE_LIMIT_EMAIL_VERIFY_USER")
    allowed, retry_after = limiter.is_allowed(f"auth_verify_user:{target_email}", limit=usr_lim, window_seconds=usr_win)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many verification requests. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    with SessionLocal() as db:
        db_user = db.query(UserModel).filter(UserModel.email == target_email).first()
        if db_user and not db_user.email_verified_at:
            raw_tok = create_auth_token(
                db,
                user_id=db_user.id,
                purpose=TOKEN_PURPOSE_EMAIL_VERIFICATION,
                ttl_seconds=settings.privacy.EMAIL_VERIFICATION_TOKEN_TTL_SECONDS,
            )
            db.commit()
            verify_url = f"{settings.urls.FRONTEND_URL.rstrip('/')}/verify-email?token={raw_tok}"
            send_transactional_email(
                to_email=target_email,
                purpose=TOKEN_PURPOSE_EMAIL_VERIFICATION,
                subject="Verify your email address",
                template_base_name="email_verification",
                action_url=verify_url,
                ttl_seconds=settings.privacy.EMAIL_VERIFICATION_TOKEN_TTL_SECONDS,
            )

    return {
        "status": "ok",
        "message": "If this account requires email verification, a verification link has been sent.",
    }


@router.post("/email-verification/confirm")
def confirm_email_verification(body: EmailVerifyConfirmBody):
    """Consumes single-use verification token and marks user email as verified."""
    now_iso = utc_now_iso()
    with SessionLocal() as db:
        token_row = consume_auth_token(db, body.token, TOKEN_PURPOSE_EMAIL_VERIFICATION)
        db_user = db.query(UserModel).filter(UserModel.id == token_row.user_id).first()
        if not db_user:
            db.rollback()
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.")
        if not db_user.email_verified_at:
            db_user.email_verified_at = now_iso
        db.commit()
        verified_at = db_user.email_verified_at

    return {"status": "verified", "email_verified_at": verified_at}


@router.post("/change-password")
def change_password(
    body: ChangePasswordBody,
    request: Request,
    user: UserSession = Depends(get_current_user_required),
):
    """Changes authenticated user's password and invalidates all other sessions and extension tokens."""
    validate_password_policy(body.new_password)
    current_session_id = get_current_session_id(request)

    with SessionLocal() as db:
        db_user = db.query(UserModel).filter(UserModel.id == user.id).first()
        if not db_user:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.")
        if db_user.password_hash.startswith("!oauth_") or not verify_password(db_user.password_hash, body.current_password):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Current password is incorrect.")

        db_user.password_hash = hash_password(body.new_password)
        revoked = revoke_all_user_auth(db, user.id, exclude_session_id=current_session_id)
        db.commit()

    return {
        "status": "password_changed",
        "message": "Password updated. Other web sessions and all extension tokens have been revoked.",
        **revoked,
    }


@router.get("/sessions")
def list_sessions(
    request: Request,
    user: UserSession = Depends(get_current_user_required),
):
    """Lists active, unrevoked web sessions for the authenticated user."""
    now = time.time()
    current_session_id = get_current_session_id(request)
    min_created = now - float(settings.SESSION_MAX_AGE_SECONDS)
    min_active = now - float(settings.SESSION_IDLE_TIMEOUT_SECONDS)

    with SessionLocal() as db:
        rows = (
            db.query(SessionModel)
            .filter(
                SessionModel.user_id == user.id,
                SessionModel.revoked == False,
                SessionModel.created_at >= min_created,
                SessionModel.last_active >= min_active,
            )
            .order_by(SessionModel.last_active.desc())
            .all()
        )
        sessions_out = [
            {
                "id": s.id,
                "device_label": parse_device_label(s.user_agent or ""),
                "masked_ip": mask_ip_address(s.ip_address or "unknown"),
                "created_at": s.created_at,
                "last_active": s.last_active,
                "is_current": bool(current_session_id and s.id == current_session_id),
            }
            for s in rows
        ]
    return {"sessions": sessions_out}


@router.post("/sessions/revoke-others")
def revoke_other_sessions(
    request: Request,
    user: UserSession = Depends(get_current_user_required),
):
    """Revokes all sessions for the user except the current active web session."""
    current_session_id = get_current_session_id(request)
    now_iso = utc_now_iso()
    with SessionLocal() as db:
        stmt = update(SessionModel).where(
            SessionModel.user_id == user.id,
            SessionModel.revoked == False,
        )
        if current_session_id:
            stmt = stmt.where(SessionModel.id != current_session_id)
        res = db.execute(stmt.values(revoked=True, revoked_at=now_iso))
        db.commit()
    return {"status": "revoked", "revoked_count": int(res.rowcount or 0)}


@router.delete("/sessions/{session_id}")
def revoke_session_by_id(
    session_id: str,
    request: Request,
    response: Response,
    user: UserSession = Depends(get_current_user_required),
):
    """Revokes a specific session owned by the authenticated user."""
    current_session_id = get_current_session_id(request)
    now_iso = utc_now_iso()
    with SessionLocal() as db:
        sess = db.query(SessionModel).filter(
            SessionModel.id == session_id,
            SessionModel.user_id == user.id,
        ).first()
        if not sess:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found.")
        sess.revoked = True
        sess.revoked_at = now_iso
        db.commit()

    if current_session_id and session_id == current_session_id:
        response.delete_cookie(key=settings.COOKIE_NAME, path="/")
        response.delete_cookie(key=settings.CSRF_COOKIE_NAME, path="/")

    return {"status": "revoked", "session_id": session_id, "was_current": bool(current_session_id == session_id)}


def purge_expired_sessions(db: Session, max_age_seconds: Optional[int] = None) -> int:
    """
    Purges revoked sessions and sessions inactive past max_age_seconds from the database.
    Safe to call periodically from a background scheduler.
    """
    retention = max_age_seconds if max_age_seconds is not None else settings.SESSION_PURGE_RETENTION_SECONDS
    cutoff = time.time() - retention
    deleted = db.query(SessionModel).filter(
        (SessionModel.revoked == True) | (SessionModel.last_active < cutoff)
    ).delete(synchronize_session=False)
    db.commit()
    return deleted
