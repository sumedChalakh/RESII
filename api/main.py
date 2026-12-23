import os
import time
import hmac
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from api.config import settings, validate_production_config
from api.constants import EXTENSION_CSRF_EXEMPT_PATHS
from api.auth import router as auth_router
from api.public import router as public_router
from api.resumes import router as resumes_router
from api.tailor import router as tailor_router
from api.templates import router as templates_router
from api.jobs import router as jobs_router
from api.auto_apply import router as auto_apply_router
from api.season import router as season_router
from api.billing import router as billing_router
from api.account import router as account_router
from api.extension import router as extension_router
from api.google_docs import router as google_docs_router
from api.google_auth import router as google_auth_router, alias_router as google_auth_alias_router
from api.security import unsign_session_id, generate_csrf_token
from api.database import active_sessions
from api.db import init_db

# Initialize database schema and verify production configuration
init_db()
validate_production_config(settings)

@asynccontextmanager
async def lifespan(_app: FastAPI):
    from api.jobs_engine.scheduler import start_scheduler_task, stop_scheduler_task
    start_scheduler_task()
    try:
        yield
    finally:
        await stop_scheduler_task()


app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    description="RESII Backend API - AI Career Platform (Security Hardened)",
    lifespan=lifespan,
)

# Compress JSON/HTML/text responses >= 500 bytes (cuts large feed/document payloads ~70-85%)
app.add_middleware(GZipMiddleware, minimum_size=500)

# CORS configuration matching Rezifi's exposed headers specification
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.urls.CORS_ORIGINS,
    allow_origin_regex=r"^(chrome-extension|moz-extension)://.*$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[
        "ETag",
        "Retry-After",
        "Server-Timing",
        "X-Page-Count",
        "X-Left-Out",
        "X-Tightened",
        "X-Resume-Version",
        "Content-Disposition"
    ],
)

@app.middleware("http")
async def csrf_protect_middleware(request: Request, call_next):
    """
    Double-submit CSRF protection middleware.
    State-changing methods (POST, PUT, PATCH, DELETE) made by authenticated
    sessions must present a matching, cryptographically valid X-CSRF-Token header.
    """
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        session_cookie = request.cookies.get(settings.COOKIE_NAME)
        if session_cookie:
            path = request.url.path
            exempt_paths = [
                "/api/auth/login",
                "/api/auth/register",
                "/api/auth/demo-login",
                "/api/auth/logout",
                "/api/auth/csrf-token",
                "/api/auth/password-reset/request",
                "/api/auth/password-reset/confirm",
                "/api/auth/email-verification/confirm",
                "/api/v3/extension/pair"
            ]
            is_exempt = (
                path in exempt_paths
                or path in EXTENSION_CSRF_EXEMPT_PATHS
                or path.startswith("/public/")
            )
            if not is_exempt:
                session_id = unsign_session_id(session_cookie, settings.SECRET_KEY)
                if session_id:
                    csrf_header = request.headers.get("x-csrf-token")
                    expected_token = generate_csrf_token(session_id, settings.SECRET_KEY)
                    if not csrf_header or not hmac.compare_digest(
                        csrf_header.encode("utf-8"),
                        expected_token.encode("utf-8"),
                    ):
                        return JSONResponse(
                            status_code=403,
                            content={"detail": "CSRF token missing or invalid."}
                        )

    return await call_next(request)

@app.middleware("http")
async def add_custom_headers_and_timing(request: Request, call_next):
    start_time = time.time()
    response: Response = await call_next(request)
    duration_ms = int((time.time() - start_time) * 1000)
    
    # Server-Timing and default document computation headers
    response.headers["Server-Timing"] = f"app;dur={duration_ms}"
    if "X-Resume-Version" not in response.headers:
        response.headers["X-Resume-Version"] = "1"
    if "X-Page-Count" not in response.headers:
        response.headers["X-Page-Count"] = "1"
    if "X-Tightened" not in response.headers:
        response.headers["X-Tightened"] = "false"
    if "X-Left-Out" not in response.headers:
        response.headers["X-Left-Out"] = "0"
        
    return response

# Include Routers
app.include_router(auth_router)
app.include_router(public_router)
app.include_router(resumes_router)
app.include_router(tailor_router)
app.include_router(templates_router)
app.include_router(jobs_router)
app.include_router(auto_apply_router)
app.include_router(season_router)
app.include_router(billing_router)
app.include_router(account_router)
app.include_router(extension_router)
app.include_router(google_docs_router)
app.include_router(google_auth_router)
app.include_router(google_auth_alias_router)

@app.get("/api/config/public")
def get_public_config():
    """Returns non-secret runtime branding, environment, cookie, and DB-backed billing plan metadata."""
    from api.db import SessionLocal
    from api.repositories.business_data import get_plans
    with SessionLocal() as db:
        plans = get_plans(db)
    return {
        "app_name": settings.branding.APP_NAME,
        "brand_domain": settings.branding.BRAND_DOMAIN,
        "support_email": settings.branding.SUPPORT_EMAIL,
        "environment": settings.security.ENVIRONMENT,
        "demo_mode_enabled": bool(settings.security.DEMO_MODE_ENABLED and settings.security.ENVIRONMENT != "production"),
        "session_cookie_name": settings.security.SESSION_COOKIE_NAME,
        "csrf_cookie_name": settings.security.CSRF_COOKIE_NAME,
        "api_url": settings.urls.API_URL,
        "frontend_url": settings.urls.FRONTEND_URL,
        "marketing_url": settings.urls.MARKETING_URL,
        "privacy": {
            "ai_consent_version": settings.privacy.AI_CONSENT_VERSION,
            "delete_confirmation_phrase": settings.privacy.ACCOUNT_DELETE_CONFIRMATION_PHRASE,
            "require_email_verification": settings.security.REQUIRE_EMAIL_VERIFICATION,
        },
        "extension": {
            "storage_cache_ttl_seconds": settings.extension.EXTENSION_STORAGE_CACHE_TTL_SECONDS,
            "pairing_code_length": settings.extension.EXTENSION_PAIRING_CODE_LENGTH,
        },
        "billing": {
            "stripe_configured": bool(settings.billing.STRIPE_SECRET_KEY),
            "plans": [
                {"id": p["id"], "name": p["name"], "configured": p["id"] == "free" or bool(p["stripe_price_id"])}
                for p in plans
            ],
        },
    }


@app.get("/api/health")
def health():
    db_ok = False
    try:
        from api.db import SessionLocal
        from sqlalchemy import text
        with SessionLocal() as db:
            db.execute(text("SELECT 1")).scalar()
            db_ok = True
    except Exception:
        db_ok = False

    storage_ok = os.path.isdir(settings.STORAGE_DIR) and os.access(settings.STORAGE_DIR, os.W_OK)
    is_healthy = db_ok and storage_ok

    payload = {
        "status": "healthy" if is_healthy else "degraded",
        "service": "resii-api",
        "version": "1.0.0",
        "port": settings.PORT,
        "environment": settings.ENVIRONMENT,
        "checks": {
            "database": "online" if db_ok else "unreachable",
            "storage": "writable" if storage_ok else "unwritable"
        }
    }
    if not is_healthy:
        return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content=payload)
    return payload

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("api.main:app", host=settings.API_HOST, port=settings.PORT, reload=True)
