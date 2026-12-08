import os
import re
import logging
from typing import List, Set, Optional, Dict, Any, Tuple
from pydantic import BaseModel, Field, model_validator

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DATA_DIR = os.path.join(BASE_DIR, "data")

# Load local .env safely without overriding explicitly set environment variables
try:
    from dotenv import load_dotenv
    _env_path = os.path.join(BASE_DIR, ".env")
    if os.path.isfile(_env_path):
        load_dotenv(_env_path, override=False)
except ImportError:
    pass

cfg_logger = logging.getLogger("resii.config")

KNOWN_DEFAULT_SECRETS: Set[str] = {
    "resii_super_secret_development_session_key_2026",
    "change_me_to_a_cryptographically_secure_random_64_char_string_2026",
    "change_me_to_a_secure_encryption_key_min_16_chars",
    "resii_dev_secret",
    "secret",
    "changeme",
    "development"
}


def _default_trusted_proxies() -> List[str]:
    raw = os.getenv("TRUSTED_PROXIES", "127.0.0.1,::1,localhost")
    return [p.strip().lower() for p in raw.split(",") if p.strip()]


def _default_cors_origins() -> List[str]:
    raw = os.getenv("CORS_ORIGINS")
    if raw:
        return [o.strip() for o in raw.split(",") if o.strip()]
    api_url = os.getenv("API_URL", "http://localhost:8100")
    frontend_url = os.getenv("FRONTEND_URL", "http://localhost:5173")
    marketing_url = os.getenv("MARKETING_URL", "http://localhost:3000")
    brand_domain = os.getenv("BRAND_DOMAIN", "rezifi.com")
    origins = [
        frontend_url,
        marketing_url,
        api_url,
        f"https://app.{brand_domain}",
        f"https://{brand_domain}",
    ]
    for u in list(origins):
        if "localhost" in u:
            origins.append(u.replace("localhost", "127.0.0.1"))
    # Preserve order while deduplicating
    return list(dict.fromkeys(origins))


class BrandingConfig(BaseModel):
    APP_NAME: str = Field(default_factory=lambda: os.getenv("APP_NAME", "Rezifi"))
    BRAND_DOMAIN: str = Field(default_factory=lambda: os.getenv("BRAND_DOMAIN", "rezifi.com"))
    SUPPORT_EMAIL: str = Field(default_factory=lambda: os.getenv("SUPPORT_EMAIL", "support@rezifi.com"))


class SecurityConfig(BaseModel):
    ENVIRONMENT: str = Field(default_factory=lambda: os.getenv("ENVIRONMENT", "development"))
    SECRET_KEY: Optional[str] = Field(default_factory=lambda: os.getenv("SECRET_KEY", None))
    CREDENTIAL_ENCRYPTION_KEY: Optional[str] = Field(default_factory=lambda: os.getenv("CREDENTIAL_ENCRYPTION_KEY", None))
    SESSION_COOKIE_NAME: str = Field(default_factory=lambda: os.getenv("SESSION_COOKIE_NAME", "resii_session"))
    CSRF_COOKIE_NAME: str = Field(default_factory=lambda: os.getenv("CSRF_COOKIE_NAME", "resii_csrf"))
    COOKIE_SECURE: Optional[bool] = None
    COOKIE_SAMESITE: str = Field(default_factory=lambda: os.getenv("COOKIE_SAMESITE", "lax"))
    DEMO_MODE_ENABLED: bool = Field(
        default_factory=lambda: False if os.getenv("ENVIRONMENT") == "production" else (os.getenv("RESII_DEMO_MODE", "true").lower() == "true"),
        json_schema_extra={"env_var": "RESII_DEMO_MODE", "description": "Enable development-only demo mode (prohibited in production)."},
    )
    DEMO_USER_ID: str = Field(default_factory=lambda: os.getenv("DEMO_USER_ID", "usr_demo_101"))
    DEMO_USER_EMAIL: str = Field(default_factory=lambda: os.getenv("DEMO_USER_EMAIL", "demo@resii.com"))
    DEMO_USER_PASSWORD: Optional[str] = Field(default_factory=lambda: os.getenv("DEMO_USER_PASSWORD", None))
    REQUIRE_EMAIL_VERIFICATION: bool = Field(
        default_factory=lambda: (
            os.getenv("REQUIRE_EMAIL_VERIFICATION", "true" if os.getenv("ENVIRONMENT") == "production" else "false").lower() == "true"
        ),
        json_schema_extra={"env_var": "REQUIRE_EMAIL_VERIFICATION", "description": "Require verified email before extension pairing or LLM calls."},
    )
    MIN_SECRET_LENGTH: int = Field(default=32, json_schema_extra={"env_var": None, "description": "Minimum cryptographic secret character length enforced at startup."})


class SessionConfig(BaseModel):
    SESSION_MAX_AGE_SECONDS: int = Field(default_factory=lambda: int(os.getenv("SESSION_MAX_AGE_SECONDS", str(60 * 60 * 24 * 7))))
    SESSION_IDLE_TIMEOUT_SECONDS: int = Field(default_factory=lambda: int(os.getenv("SESSION_IDLE_TIMEOUT_SECONDS", str(60 * 60 * 24))))
    SESSION_PURGE_RETENTION_SECONDS: int = Field(default_factory=lambda: int(os.getenv("SESSION_PURGE_RETENTION_SECONDS", str(60 * 60 * 24 * 7))))
    PAIRING_CODE_TTL_SECONDS: int = Field(default_factory=lambda: int(os.getenv("PAIRING_CODE_TTL_SECONDS", "300")))
    PAIRING_CODE_PURGE_RETENTION_SECONDS: int = Field(default_factory=lambda: int(os.getenv("PAIRING_CODE_PURGE_RETENTION_SECONDS", str(60 * 60 * 24))))
    EXTENSION_TOKEN_TTL_SECONDS: int = Field(default_factory=lambda: int(os.getenv("EXTENSION_TOKEN_TTL_SECONDS", str(60 * 60 * 24 * 30))))
    OAUTH_STATE_TTL_SECONDS: int = Field(default_factory=lambda: int(os.getenv("OAUTH_STATE_TTL_SECONDS", "600")))


class RateLimitConfig(BaseModel):
    RATE_LIMIT_LOGIN: str = Field(default_factory=lambda: os.getenv("RATE_LIMIT_LOGIN", "5/60s"))
    RATE_LIMIT_REGISTER: str = Field(default_factory=lambda: os.getenv("RATE_LIMIT_REGISTER", "5/60s"))
    RATE_LIMIT_DEMO_LOGIN: str = Field(default_factory=lambda: os.getenv("RATE_LIMIT_DEMO_LOGIN", "10/60s"))
    RATE_LIMIT_PUBLIC_CHECKS: str = Field(default_factory=lambda: os.getenv("RATE_LIMIT_PUBLIC_CHECKS", "10/60s"))
    RATE_LIMIT_EXT_PAIR_EMAIL: str = Field(default_factory=lambda: os.getenv("RATE_LIMIT_EXT_PAIR_EMAIL", "5/60s"))
    RATE_LIMIT_EXT_PAIR_IP: str = Field(default_factory=lambda: os.getenv("RATE_LIMIT_EXT_PAIR_IP", "10/60s"))
    RATE_LIMIT_BILLING_PROMO: str = Field(default_factory=lambda: os.getenv("RATE_LIMIT_BILLING_PROMO", "10/60s"))
    RATE_LIMIT_PASSWORD_RESET_IP: str = Field(default_factory=lambda: os.getenv("RATE_LIMIT_PASSWORD_RESET_IP", "10/300s"))
    RATE_LIMIT_PASSWORD_RESET_EMAIL: str = Field(default_factory=lambda: os.getenv("RATE_LIMIT_PASSWORD_RESET_EMAIL", "3/300s"))
    RATE_LIMIT_EMAIL_VERIFY_IP: str = Field(default_factory=lambda: os.getenv("RATE_LIMIT_EMAIL_VERIFY_IP", "10/300s"))
    RATE_LIMIT_EMAIL_VERIFY_USER: str = Field(default_factory=lambda: os.getenv("RATE_LIMIT_EMAIL_VERIFY_USER", "3/300s"))
    RATE_LIMIT_ACCOUNT_EXPORT: str = Field(default_factory=lambda: os.getenv("RATE_LIMIT_ACCOUNT_EXPORT", "3/3600s"))
    RATE_LIMIT_ACCOUNT_DELETE: str = Field(default_factory=lambda: os.getenv("RATE_LIMIT_ACCOUNT_DELETE", "5/300s"))
    RATE_LIMIT_EXT_TOKEN_REFRESH: str = Field(default_factory=lambda: os.getenv("RATE_LIMIT_EXT_TOKEN_REFRESH", "10/60s"))
    RATE_LIMIT_EXT_DEVICES: str = Field(default_factory=lambda: os.getenv("RATE_LIMIT_EXT_DEVICES", "30/60s"))
    RATE_LIMIT_BACKEND: str = Field(default_factory=lambda: os.getenv("RATE_LIMIT_BACKEND", "memory"))
    RATE_LIMIT_FAIL_CLOSED: bool = Field(default_factory=lambda: os.getenv("RATE_LIMIT_FAIL_CLOSED", "true").lower() == "true")
    RATE_LIMIT_GC_INTERVAL_SECONDS: int = Field(default_factory=lambda: int(os.getenv("RATE_LIMIT_GC_INTERVAL_SECONDS", "300")))
    RATE_LIMIT_GC_MAX_AGE_SECONDS: float = Field(default_factory=lambda: float(os.getenv("RATE_LIMIT_GC_MAX_AGE_SECONDS", "600.0")))
    REDIS_URL: Optional[str] = Field(default_factory=lambda: os.getenv("REDIS_URL", None))

    @staticmethod
    def parse_spec(spec: str) -> Tuple[int, int]:
        """Parse '<count>/<seconds>s' (e.g. '5/60s') into (limit, window_seconds)."""
        match = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*s?\s*", spec or "")
        if not match:
            raise ValueError(f"Invalid rate limit specification: {spec!r}")
        limit, window = int(match.group(1)), int(match.group(2))
        if limit <= 0 or window <= 0:
            raise ValueError(f"Rate limit values must be positive: {spec!r}")
        return limit, window

    def get_pair(self, attr: str) -> Tuple[int, int]:
        return self.parse_spec(getattr(self, attr))

    @property
    def BILLING_PROMO_MAX(self) -> int:
        return self.parse_spec(self.RATE_LIMIT_BILLING_PROMO)[0]

    @property
    def BILLING_PROMO_WINDOW_SECONDS(self) -> int:
        return self.parse_spec(self.RATE_LIMIT_BILLING_PROMO)[1]


class BillingConfig(BaseModel):
    STRIPE_SECRET_KEY: Optional[str] = Field(default_factory=lambda: os.getenv("STRIPE_SECRET_KEY", None))
    STRIPE_WEBHOOK_SECRET: Optional[str] = Field(default_factory=lambda: os.getenv("STRIPE_WEBHOOK_SECRET", None))
    STRIPE_WEBHOOK_TOLERANCE_SECONDS: int = Field(default_factory=lambda: int(os.getenv("STRIPE_WEBHOOK_TOLERANCE_SECONDS", "300")))
    STRIPE_PRICE_ID_PRO: Optional[str] = Field(default_factory=lambda: os.getenv("STRIPE_PRICE_ID_PRO", None))
    STRIPE_PRICE_ID_UNLIMITED: Optional[str] = Field(default_factory=lambda: os.getenv("STRIPE_PRICE_ID_UNLIMITED", None))
    PLAN_CACHE_TTL_SECONDS: int = Field(default_factory=lambda: int(os.getenv("PLAN_CACHE_TTL_SECONDS", "300")))


class EmailConfig(BaseModel):
    EMAIL_FEATURES_ENABLED: Optional[bool] = Field(
        default_factory=lambda: (
            os.getenv("EMAIL_FEATURES_ENABLED", "").lower() == "true"
            if os.getenv("EMAIL_FEATURES_ENABLED") is not None
            else None
        )
    )
    EMAIL_BACKEND: str = Field(default_factory=lambda: os.getenv("EMAIL_BACKEND", "console"))
    EMAIL_FROM_ADDRESS: Optional[str] = Field(default_factory=lambda: os.getenv("EMAIL_FROM_ADDRESS", None))
    EMAIL_FROM_NAME: str = Field(default_factory=lambda: os.getenv("EMAIL_FROM_NAME", ""))
    SMTP_HOST: Optional[str] = Field(default_factory=lambda: os.getenv("SMTP_HOST", None))
    SMTP_PORT: int = Field(default_factory=lambda: int(os.getenv("SMTP_PORT", "587")))
    SMTP_USERNAME: Optional[str] = Field(default_factory=lambda: os.getenv("SMTP_USERNAME", None))
    SMTP_PASSWORD: Optional[str] = Field(default_factory=lambda: os.getenv("SMTP_PASSWORD", None))
    SMTP_USE_TLS: bool = Field(default_factory=lambda: os.getenv("SMTP_USE_TLS", "true").lower() == "true")
    SMTP_TIMEOUT_SECONDS: float = Field(default_factory=lambda: float(os.getenv("SMTP_TIMEOUT_SECONDS", "15.0")))


class PrivacyConfig(BaseModel):
    PASSWORD_RESET_TOKEN_TTL_SECONDS: int = Field(default_factory=lambda: int(os.getenv("PASSWORD_RESET_TOKEN_TTL_SECONDS", "1800")))
    PASSWORD_RESET_TIMING_FLOOR_MS: int = Field(default_factory=lambda: int(os.getenv("PASSWORD_RESET_TIMING_FLOOR_MS", "120")))
    EMAIL_VERIFICATION_TOKEN_TTL_SECONDS: int = Field(default_factory=lambda: int(os.getenv("EMAIL_VERIFICATION_TOKEN_TTL_SECONDS", "86400")))
    TOKEN_PURGE_RETENTION_SECONDS: int = Field(default_factory=lambda: int(os.getenv("TOKEN_PURGE_RETENTION_SECONDS", str(60 * 60 * 24 * 7))))
    OAUTH_STATE_PURGE_RETENTION_SECONDS: int = Field(default_factory=lambda: int(os.getenv("OAUTH_STATE_PURGE_RETENTION_SECONDS", "3600")))
    AI_CONSENT_VERSION: str = Field(default_factory=lambda: os.getenv("AI_CONSENT_VERSION", "2026-12-01"))
    AI_USAGE_LOG_RETENTION_SECONDS: int = Field(default_factory=lambda: int(os.getenv("AI_USAGE_LOG_RETENTION_SECONDS", str(60 * 60 * 24 * 90))))
    AI_USAGE_LOG_DISPLAY_LIMIT: int = Field(default_factory=lambda: int(os.getenv("AI_USAGE_LOG_DISPLAY_LIMIT", "20")))
    DATA_EXPORT_MAX_BYTES: int = Field(default_factory=lambda: int(os.getenv("DATA_EXPORT_MAX_BYTES", str(50 * 1024 * 1024))))
    DATA_EXPORT_MAX_FILES: int = Field(default_factory=lambda: int(os.getenv("DATA_EXPORT_MAX_FILES", "200")))
    ACCOUNT_DELETE_CONFIRMATION_PHRASE: str = Field(default_factory=lambda: os.getenv("ACCOUNT_DELETE_CONFIRMATION_PHRASE", "DELETE MY ACCOUNT"))
    BACKUP_DELETED_USER_RETENTION_DAYS: int = Field(default_factory=lambda: int(os.getenv("BACKUP_DELETED_USER_RETENTION_DAYS", "30")))
    OAUTH_REAUTH_MAX_AGE_SECONDS: int = Field(default_factory=lambda: int(os.getenv("OAUTH_REAUTH_MAX_AGE_SECONDS", "300")))


class UploadConfig(BaseModel):
    MAX_UPLOAD_SIZE_BYTES: int = Field(default_factory=lambda: int(os.getenv("MAX_UPLOAD_SIZE_BYTES", str(10 * 1024 * 1024))))
    DOCX_MAX_UNCOMPRESSED_SIZE_BYTES: int = Field(default_factory=lambda: int(os.getenv("DOCX_MAX_UNCOMPRESSED_SIZE_BYTES", "52428800")))
    DOCX_MAX_COMPRESSION_RATIO: float = Field(default_factory=lambda: float(os.getenv("DOCX_MAX_COMPRESSION_RATIO", "100.0")))
    DATA_DIR: str = Field(default_factory=lambda: os.getenv("RESII_DATA_DIR", DEFAULT_DATA_DIR), json_schema_extra={"env_var": "RESII_DATA_DIR"})
    STORAGE_DIR: Optional[str] = Field(default_factory=lambda: os.getenv("RESII_STORAGE_DIR", None), json_schema_extra={"env_var": "RESII_STORAGE_DIR"})
    BACKUP_DIR: Optional[str] = Field(default_factory=lambda: os.getenv("RESII_BACKUP_DIR", None), json_schema_extra={"env_var": "RESII_BACKUP_DIR"})


class URLConfig(BaseModel):
    API_HOST: str = Field(default_factory=lambda: os.getenv("API_HOST", "0.0.0.0"))
    PORT: int = Field(default_factory=lambda: int(os.getenv("PORT", "8100")))
    API_URL: str = Field(default_factory=lambda: os.getenv("API_URL", "http://localhost:8100"))
    FRONTEND_URL: str = Field(default_factory=lambda: os.getenv("FRONTEND_URL", "http://localhost:5173"))
    MARKETING_URL: str = Field(default_factory=lambda: os.getenv("MARKETING_URL", "http://localhost:3000"))
    CORS_ORIGINS: List[str] = Field(default_factory=_default_cors_origins)
    TRUSTED_PROXIES: List[str] = Field(default_factory=_default_trusted_proxies)
    LOGO_PROVIDER_URL_TEMPLATE: Optional[str] = Field(default_factory=lambda: os.getenv("LOGO_PROVIDER_URL_TEMPLATE", None))
    OAUTH_HTTP_TIMEOUT_SECONDS: float = Field(default_factory=lambda: float(os.getenv("OAUTH_HTTP_TIMEOUT_SECONDS", "15.0")))
    GOOGLE_ID_TOKEN_CLOCK_SKEW_SECONDS: int = Field(default_factory=lambda: int(os.getenv("GOOGLE_ID_TOKEN_CLOCK_SKEW_SECONDS", "10")))


class AIProviderConfig(BaseModel):
    LLM_PROVIDER: str = Field(default_factory=lambda: os.getenv("LLM_PROVIDER", "openrouter"))
    LLM_MODEL: Optional[str] = Field(default_factory=lambda: os.getenv("LLM_MODEL", None))
    OPENROUTER_API_KEY: Optional[str] = Field(default_factory=lambda: os.getenv("OPENROUTER_API_KEY", None))
    OPENROUTER_API_KEY_BACKUP: Optional[str] = Field(default_factory=lambda: os.getenv("OPENROUTER_API_KEY_BACKUP", None))
    OPENROUTER_MODEL: str = Field(default_factory=lambda: os.getenv("OPENROUTER_MODEL", "openrouter/free"))
    OPENROUTER_BASE_URL: str = Field(default_factory=lambda: os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"))
    HUGGINGFACE_API_KEY: Optional[str] = Field(default_factory=lambda: os.getenv("HUGGINGFACE_API_KEY", None))
    HUGGINGFACE_API_KEY_BACKUP: Optional[str] = Field(default_factory=lambda: os.getenv("HUGGINGFACE_API_KEY_BACKUP", None))
    HUGGINGFACE_MODEL: str = Field(default_factory=lambda: os.getenv("HUGGINGFACE_MODEL", "meta-llama/Llama-3.2-3B-Instruct"))
    HUGGINGFACE_BASE_URL: str = Field(default_factory=lambda: os.getenv("HUGGINGFACE_BASE_URL", "https://api-inference.huggingface.co/models"))
    GEMINI_API_KEY: Optional[str] = Field(default_factory=lambda: os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"))
    GEMINI_MODEL: str = Field(default_factory=lambda: os.getenv("GEMINI_MODEL", "gemini-2.5-flash"))
    OPENAI_API_KEY: Optional[str] = Field(default_factory=lambda: os.getenv("OPENAI_API_KEY", None))
    OPENAI_BASE_URL: str = Field(default_factory=lambda: os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    OPENAI_MODEL: str = Field(default_factory=lambda: os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    ANTHROPIC_API_KEY: Optional[str] = Field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY", None))
    FREEFLOW_API_URL: str = Field(default_factory=lambda: os.getenv("FREEFLOW_API_URL", "http://127.0.0.1:8000/v1"))
    OLLAMA_API_URL: str = Field(default_factory=lambda: os.getenv("OLLAMA_API_URL", "http://127.0.0.1:11434"))
    OLLAMA_MODEL: str = Field(default_factory=lambda: os.getenv("OLLAMA_MODEL", "llama3.2"))
    LLM_TIMEOUT_SECONDS: float = Field(default_factory=lambda: float(os.getenv("LLM_TIMEOUT_SECONDS", "60.0")))
    LLM_HEALTH_TIMEOUT_SECONDS: float = Field(default_factory=lambda: float(os.getenv("LLM_HEALTH_TIMEOUT_SECONDS", "5.0")))
    LLM_LOCAL_HEALTH_TIMEOUT_SECONDS: float = Field(default_factory=lambda: float(os.getenv("LLM_LOCAL_HEALTH_TIMEOUT_SECONDS", "3.0")))
    LLM_DEFAULT_MAX_TOKENS: int = Field(default_factory=lambda: int(os.getenv("LLM_DEFAULT_MAX_TOKENS", "2048")))


class JobSyncConfig(BaseModel):
    JOB_SYNC_INTERVAL_HOURS: int = Field(default_factory=lambda: int(os.getenv("JOB_SYNC_INTERVAL_HOURS", "24")))
    JOB_SYNC_LEASE_DURATION_SECONDS: float = Field(default_factory=lambda: float(os.getenv("JOB_SYNC_LEASE_DURATION_SECONDS", "600.0")))
    MAINTENANCE_LEASE_DURATION_SECONDS: float = Field(default_factory=lambda: float(os.getenv("MAINTENANCE_LEASE_DURATION_SECONDS", "3600.0")))
    MAINTENANCE_AUTO_DELETE_ORPHANS: bool = Field(default_factory=lambda: os.getenv("MAINTENANCE_AUTO_DELETE_ORPHANS", "false").lower() == "true")
    ADZUNA_APP_ID: Optional[str] = Field(default_factory=lambda: os.getenv("ADZUNA_APP_ID", None))
    ADZUNA_APP_KEY: Optional[str] = Field(default_factory=lambda: os.getenv("ADZUNA_APP_KEY", None))
    ADZUNA_DEFAULT_COUNTRY: str = Field(default_factory=lambda: os.getenv("ADZUNA_DEFAULT_COUNTRY", "in"))
    ADZUNA_DEFAULT_QUERY: str = Field(default_factory=lambda: os.getenv("ADZUNA_DEFAULT_QUERY", "software engineer"))
    REMOTIVE_SYNC_LIMIT: int = Field(default_factory=lambda: int(os.getenv("REMOTIVE_SYNC_LIMIT", "100")))
    ARBEITNOW_SYNC_PAGES: int = Field(default_factory=lambda: int(os.getenv("ARBEITNOW_SYNC_PAGES", "1")))
    JOBICY_SYNC_COUNT: int = Field(default_factory=lambda: int(os.getenv("JOBICY_SYNC_COUNT", "50")))
    LINKEDIN_CONNECTOR_ENABLED: bool = Field(default_factory=lambda: os.getenv("LINKEDIN_CONNECTOR_ENABLED", "false").lower() == "true")
    LINKEDIN_JOBS_BASE_URL: str = Field(default_factory=lambda: os.getenv("LINKEDIN_JOBS_BASE_URL", "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"))
    LINKEDIN_DEFAULT_QUERY: str = Field(default_factory=lambda: os.getenv("LINKEDIN_DEFAULT_QUERY", "software engineer"))
    LINKEDIN_DEFAULT_LOCATION: str = Field(default_factory=lambda: os.getenv("LINKEDIN_DEFAULT_LOCATION", "India"))
    LINKEDIN_SYNC_PAGES: int = Field(default_factory=lambda: int(os.getenv("LINKEDIN_SYNC_PAGES", "2")))
    LINKEDIN_PAGE_SIZE: int = Field(default_factory=lambda: int(os.getenv("LINKEDIN_PAGE_SIZE", "25")))
    CONNECTOR_HEAD_TIMEOUT_SECONDS: float = Field(default_factory=lambda: float(os.getenv("CONNECTOR_HEAD_TIMEOUT_SECONDS", "8.0")))
    CONNECTOR_REQUEST_TIMEOUT_SECONDS: float = Field(default_factory=lambda: float(os.getenv("CONNECTOR_REQUEST_TIMEOUT_SECONDS", "12.0")))
    CONNECTOR_MAX_RETRIES: int = Field(default_factory=lambda: int(os.getenv("CONNECTOR_MAX_RETRIES", "2")))
    JOB_FEED_UNFILTERED_POOL_LIMIT: int = Field(default_factory=lambda: int(os.getenv("JOB_FEED_UNFILTERED_POOL_LIMIT", "200")))
    JOB_FEED_FILTERED_POOL_LIMIT: int = Field(default_factory=lambda: int(os.getenv("JOB_FEED_FILTERED_POOL_LIMIT", "100")))
    TOP_MATCHES_PREVIEW_LIMIT: int = Field(default_factory=lambda: int(os.getenv("TOP_MATCHES_PREVIEW_LIMIT", "5")))


class ExtensionConfig(BaseModel):
    EXTENSION_TOKEN_REFRESH_GRACE_SECONDS: int = Field(default_factory=lambda: int(os.getenv("EXTENSION_TOKEN_REFRESH_GRACE_SECONDS", "60")))
    EXTENSION_LAST_USED_THROTTLE_SECONDS: int = Field(default_factory=lambda: int(os.getenv("EXTENSION_LAST_USED_THROTTLE_SECONDS", "60")))
    EXTENSION_PAIRING_CODE_LENGTH: int = Field(default_factory=lambda: int(os.getenv("EXTENSION_PAIRING_CODE_LENGTH", "16")))
    EXTENSION_PAIRING_CODE_ALPHABET: str = Field(default_factory=lambda: os.getenv("EXTENSION_PAIRING_CODE_ALPHABET", "0123456789ABCDEFGHJKMNPQRSTVWXYZ"))
    EXTENSION_PAIRING_MAX_ATTEMPTS_PER_CODE: int = Field(default_factory=lambda: int(os.getenv("EXTENSION_PAIRING_MAX_ATTEMPTS_PER_CODE", "5")))
    EXTENSION_PAIRING_LOCKOUT_THRESHOLD: int = Field(default_factory=lambda: int(os.getenv("EXTENSION_PAIRING_LOCKOUT_THRESHOLD", "3")))
    EXTENSION_PAIRING_BACKOFF_BASE_SECONDS: float = Field(default_factory=lambda: float(os.getenv("EXTENSION_PAIRING_BACKOFF_BASE_SECONDS", "2.0")))
    EXTENSION_PAIRING_BACKOFF_MAX_SECONDS: float = Field(default_factory=lambda: float(os.getenv("EXTENSION_PAIRING_BACKOFF_MAX_SECONDS", "60.0")))
    EXTENSION_PAIRING_GLOBAL_LOCKOUT_MAX: int = Field(default_factory=lambda: int(os.getenv("EXTENSION_PAIRING_GLOBAL_LOCKOUT_MAX", "20")))
    EXTENSION_PAIRING_GLOBAL_WINDOW_SECONDS: int = Field(default_factory=lambda: int(os.getenv("EXTENSION_PAIRING_GLOBAL_WINDOW_SECONDS", "300")))
    EXTENSION_PAIRING_TIMING_FLOOR_MS: int = Field(default_factory=lambda: int(os.getenv("EXTENSION_PAIRING_TIMING_FLOOR_MS", "40")))
    EXTENSION_STORAGE_CACHE_TTL_SECONDS: int = Field(default_factory=lambda: int(os.getenv("EXTENSION_STORAGE_CACHE_TTL_SECONDS", "900")))


class Settings(BaseModel):
    """Unified application settings with modular sub-model hierarchy and backwards-compatible delegation."""
    branding: BrandingConfig = Field(default_factory=BrandingConfig)
    security: SecurityConfig = Field(default_factory=SecurityConfig)
    session: SessionConfig = Field(default_factory=SessionConfig)
    rate_limits: RateLimitConfig = Field(default_factory=RateLimitConfig)
    billing: BillingConfig = Field(default_factory=BillingConfig)
    uploads: UploadConfig = Field(default_factory=UploadConfig)
    urls: URLConfig = Field(default_factory=URLConfig)
    ai: AIProviderConfig = Field(default_factory=AIProviderConfig)
    jobs: JobSyncConfig = Field(default_factory=JobSyncConfig)
    email: EmailConfig = Field(default_factory=EmailConfig)
    privacy: PrivacyConfig = Field(default_factory=PrivacyConfig)
    extension: ExtensionConfig = Field(default_factory=ExtensionConfig)

    # Database URL
    DATABASE_URL: Optional[str] = None

    # Google OAuth
    GOOGLE_CLIENT_ID: Optional[str] = Field(default_factory=lambda: os.getenv("GOOGLE_CLIENT_ID", None))
    GOOGLE_CLIENT_SECRET: Optional[str] = Field(default_factory=lambda: os.getenv("GOOGLE_CLIENT_SECRET", None))
    GOOGLE_REDIRECT_URI: str = Field(default_factory=lambda: os.getenv("GOOGLE_REDIRECT_URI", "http://localhost:8100/api/v3/auth/google/callback"))

    def __init__(self, **data):
        # Map top-level legacy kwargs to submodels if passed directly
        sec_keys = {"ENVIRONMENT", "SECRET_KEY", "CREDENTIAL_ENCRYPTION_KEY", "COOKIE_NAME", "COOKIE_SECURE", "COOKIE_SAMESITE", "RESII_DEMO_MODE", "DEMO_USER_ID", "DEMO_USER_EMAIL", "DEMO_USER_PASSWORD"}
        brand_keys = {"APP_NAME", "BRAND_DOMAIN", "SUPPORT_EMAIL"}
        url_keys = {"API_HOST", "PORT", "API_URL", "FRONTEND_URL", "MARKETING_URL", "TRUSTED_PROXIES", "LOGO_PROVIDER_URL_TEMPLATE"}
        upload_keys = {"MAX_UPLOAD_SIZE", "MAX_UPLOAD_SIZE_BYTES", "DATA_DIR", "STORAGE_DIR", "BACKUP_DIR"}
        billing_keys = {"STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET", "STRIPE_WEBHOOK_TOLERANCE_SECONDS", "STRIPE_PRICE_ID_PRO", "STRIPE_PRICE_ID_UNLIMITED", "PLAN_CACHE_TTL_SECONDS"}
        ai_keys = {"LLM_PROVIDER", "LLM_MODEL", "OPENROUTER_MODEL", "OPENROUTER_BASE_URL", "OPENROUTER_API_KEY", "OPENROUTER_API_KEY_BACKUP", "HUGGINGFACE_API_KEY", "HUGGINGFACE_API_KEY_BACKUP", "FREEFLOW_API_URL", "OLLAMA_API_URL", "LLM_TIMEOUT_SECONDS"}
        job_keys = {"JOB_SYNC_INTERVAL_HOURS", "JOB_SYNC_LEASE_DURATION_SECONDS", "MAINTENANCE_LEASE_DURATION_SECONDS", "MAINTENANCE_AUTO_DELETE_ORPHANS", "ADZUNA_APP_ID", "ADZUNA_APP_KEY", "ADZUNA_DEFAULT_COUNTRY", "ADZUNA_DEFAULT_QUERY", "LINKEDIN_CONNECTOR_ENABLED", "LINKEDIN_JOBS_BASE_URL", "LINKEDIN_DEFAULT_QUERY", "LINKEDIN_DEFAULT_LOCATION", "LINKEDIN_SYNC_PAGES", "LINKEDIN_PAGE_SIZE"}

        sec_data = dict(data.get("security", {}))
        for k in sec_keys:
            if k in data:
                val = data.pop(k)
                if k == "RESII_DEMO_MODE":
                    sec_data["DEMO_MODE_ENABLED"] = val
                else:
                    sec_data[k] = val

        # In production, default demo mode to False unless explicitly requested in kwargs
        if (sec_data.get("ENVIRONMENT") == "production" or data.get("ENVIRONMENT") == "production") and "DEMO_MODE_ENABLED" not in sec_data:
            sec_data["DEMO_MODE_ENABLED"] = False

        if sec_data:
            data["security"] = sec_data

        brand_data = dict(data.get("branding", {}))
        for k in brand_keys:
            if k in data:
                brand_data[k] = data.pop(k)
        if brand_data:
            data["branding"] = brand_data

        url_data = dict(data.get("urls", {}))
        for k in url_keys:
            if k in data:
                url_data[k] = data.pop(k)
        if url_data:
            data["urls"] = url_data

        upload_data = dict(data.get("uploads", {}))
        for k in upload_keys:
            if k in data:
                val = data.pop(k)
                if k == "MAX_UPLOAD_SIZE":
                    upload_data["MAX_UPLOAD_SIZE_BYTES"] = val
                else:
                    upload_data[k] = val
        if upload_data:
            data["uploads"] = upload_data

        billing_data = dict(data.get("billing", {}))
        for k in billing_keys:
            if k in data:
                billing_data[k] = data.pop(k)
        if billing_data:
            data["billing"] = billing_data

        ai_data = dict(data.get("ai", {}))
        for k in ai_keys:
            if k in data:
                ai_data[k] = data.pop(k)
        if ai_data:
            data["ai"] = ai_data

        job_data = dict(data.get("jobs", {}))
        for k in job_keys:
            if k in data:
                job_data[k] = data.pop(k)
        if job_data:
            data["jobs"] = job_data

        super().__init__(**data)

    @model_validator(mode="after")
    def resolve_paths_and_cookies(self):
        # Resolve directories
        data_dir = self.uploads.DATA_DIR or DEFAULT_DATA_DIR
        os.makedirs(data_dir, exist_ok=True)

        if not self.DATABASE_URL:
            db_path = os.path.join(data_dir, "resii.db").replace("\\", "/")
            self.DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{db_path}")

        if not self.uploads.STORAGE_DIR:
            self.uploads.STORAGE_DIR = os.getenv("RESII_STORAGE_DIR", os.path.join(data_dir, "uploads"))
        os.makedirs(self.uploads.STORAGE_DIR, exist_ok=True)

        if not self.uploads.BACKUP_DIR:
            self.uploads.BACKUP_DIR = os.getenv("RESII_BACKUP_DIR", os.path.join(data_dir, "backups"))
        os.makedirs(self.uploads.BACKUP_DIR, exist_ok=True)

        # Resolve cookie secure flag
        if self.security.COOKIE_SECURE is None:
            if self.security.ENVIRONMENT == "production":
                self.security.COOKIE_SECURE = True
            else:
                env_val = os.getenv("COOKIE_SECURE")
                self.security.COOKIE_SECURE = env_val.lower() == "true" if env_val is not None else False

        # In production, default demo mode to False unless explicitly configured
        if self.security.ENVIRONMENT == "production" and "RESII_DEMO_MODE" not in os.environ:
            self.security.DEMO_MODE_ENABLED = False

        # Resolve email features flag: enabled by default in dev; in production opt-in unless EMAIL_FEATURES_ENABLED=true
        if self.email.EMAIL_FEATURES_ENABLED is None:
            if self.security.ENVIRONMENT == "production":
                self.email.EMAIL_FEATURES_ENABLED = False
            else:
                env_email = os.getenv("EMAIL_FEATURES_ENABLED")
                self.email.EMAIL_FEATURES_ENABLED = env_email.lower() == "true" if env_email is not None else True

        return self

    def __delattr__(self, item: str):
        prop = getattr(type(self), item, None)
        if isinstance(prop, property) and prop.fdel is not None:
            prop.fdel(self)
            return
        try:
            super().__delattr__(item)
        except (AttributeError, KeyError):
            pass

    # =========================================================================
    # Backwards-compatibility property delegates for existing call sites
    # =========================================================================
    @property
    def APP_NAME(self) -> str: return self.branding.APP_NAME
    @property
    def ENVIRONMENT(self) -> str: return self.security.ENVIRONMENT
    @ENVIRONMENT.setter
    def ENVIRONMENT(self, val: str): self.security.ENVIRONMENT = val
    @ENVIRONMENT.deleter
    def ENVIRONMENT(self): self.security.ENVIRONMENT = os.getenv("ENVIRONMENT", "development")
    @property
    def SECRET_KEY(self) -> str: return self.security.SECRET_KEY or ""
    @SECRET_KEY.setter
    def SECRET_KEY(self, val: str): self.security.SECRET_KEY = val
    @SECRET_KEY.deleter
    def SECRET_KEY(self): self.security.SECRET_KEY = os.getenv("SECRET_KEY", None)
    @property
    def CREDENTIAL_ENCRYPTION_KEY(self) -> Optional[str]: return self.security.CREDENTIAL_ENCRYPTION_KEY
    @CREDENTIAL_ENCRYPTION_KEY.setter
    def CREDENTIAL_ENCRYPTION_KEY(self, val: Optional[str]): self.security.CREDENTIAL_ENCRYPTION_KEY = val
    @CREDENTIAL_ENCRYPTION_KEY.deleter
    def CREDENTIAL_ENCRYPTION_KEY(self): self.security.CREDENTIAL_ENCRYPTION_KEY = os.getenv("CREDENTIAL_ENCRYPTION_KEY", None)
    @property
    def COOKIE_NAME(self) -> str: return self.security.SESSION_COOKIE_NAME
    @property
    def CSRF_COOKIE_NAME(self) -> str: return self.security.CSRF_COOKIE_NAME
    @property
    def COOKIE_SECURE(self) -> bool: return bool(self.security.COOKIE_SECURE)
    @COOKIE_SECURE.setter
    def COOKIE_SECURE(self, val: bool): self.security.COOKIE_SECURE = val
    @COOKIE_SECURE.deleter
    def COOKIE_SECURE(self): self.security.COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"
    @property
    def COOKIE_SAMESITE(self) -> str: return self.security.COOKIE_SAMESITE
    @property
    def RESII_DEMO_MODE(self) -> bool: return self.security.DEMO_MODE_ENABLED
    @RESII_DEMO_MODE.setter
    def RESII_DEMO_MODE(self, val: bool): self.security.DEMO_MODE_ENABLED = val
    @RESII_DEMO_MODE.deleter
    def RESII_DEMO_MODE(self): self.security.DEMO_MODE_ENABLED = os.getenv("RESII_DEMO_MODE", "true").lower() == "true"
    @property
    def MIN_SECRET_LENGTH(self) -> int: return self.security.MIN_SECRET_LENGTH
    @property
    def MAX_UPLOAD_SIZE(self) -> int: return self.uploads.MAX_UPLOAD_SIZE_BYTES
    @property
    def DATA_DIR(self) -> str: return self.uploads.DATA_DIR
    @property
    def STORAGE_DIR(self) -> str: return self.uploads.STORAGE_DIR or ""
    @property
    def BACKUP_DIR(self) -> str: return self.uploads.BACKUP_DIR or ""
    @property
    def FRONTEND_URL(self) -> str: return self.urls.FRONTEND_URL
    @property
    def MARKETING_URL(self) -> str: return self.urls.MARKETING_URL
    @property
    def API_HOST(self) -> str: return self.urls.API_HOST
    @property
    def PORT(self) -> int: return self.urls.PORT
    @property
    def API_URL(self) -> str: return self.urls.API_URL
    @property
    def TRUSTED_PROXIES(self) -> List[str]: return self.urls.TRUSTED_PROXIES
    @property
    def trusted_proxies_set(self) -> Set[str]: return {p.lower() for p in self.urls.TRUSTED_PROXIES}
    @property
    def SESSION_MAX_AGE_SECONDS(self) -> int: return self.session.SESSION_MAX_AGE_SECONDS
    @property
    def SESSION_IDLE_TIMEOUT_SECONDS(self) -> int: return self.session.SESSION_IDLE_TIMEOUT_SECONDS
    @property
    def SESSION_PURGE_RETENTION_SECONDS(self) -> int: return self.session.SESSION_PURGE_RETENTION_SECONDS
    @property
    def PAIRING_CODE_PURGE_RETENTION_SECONDS(self) -> int: return self.session.PAIRING_CODE_PURGE_RETENTION_SECONDS
    @property
    def RATE_LIMIT_BACKEND(self) -> str: return self.rate_limits.RATE_LIMIT_BACKEND
    @property
    def RATE_LIMIT_FAIL_CLOSED(self) -> bool: return self.rate_limits.RATE_LIMIT_FAIL_CLOSED
    @property
    def REDIS_URL(self) -> Optional[str]: return self.rate_limits.REDIS_URL
    @property
    def LLM_PROVIDER(self) -> str: return self.ai.LLM_PROVIDER
    @property
    def LLM_MODEL(self) -> Optional[str]: return self.ai.LLM_MODEL
    @property
    def OPENROUTER_MODEL(self) -> str: return self.ai.OPENROUTER_MODEL
    @property
    def OPENROUTER_BASE_URL(self) -> str: return self.ai.OPENROUTER_BASE_URL
    @property
    def OPENROUTER_API_KEY(self) -> Optional[str]: return self.ai.OPENROUTER_API_KEY
    @property
    def OPENROUTER_API_KEY_BACKUP(self) -> Optional[str]: return self.ai.OPENROUTER_API_KEY_BACKUP
    @property
    def HUGGINGFACE_API_KEY(self) -> Optional[str]: return self.ai.HUGGINGFACE_API_KEY
    @property
    def HUGGINGFACE_API_KEY_BACKUP(self) -> Optional[str]: return self.ai.HUGGINGFACE_API_KEY_BACKUP
    @property
    def FREEFLOW_API_URL(self) -> str: return self.ai.FREEFLOW_API_URL
    @property
    def OLLAMA_API_URL(self) -> str: return self.ai.OLLAMA_API_URL
    @property
    def JOB_SYNC_INTERVAL_HOURS(self) -> int: return self.jobs.JOB_SYNC_INTERVAL_HOURS
    @property
    def JOB_SYNC_LEASE_DURATION_SECONDS(self) -> float: return self.jobs.JOB_SYNC_LEASE_DURATION_SECONDS
    @property
    def MAINTENANCE_LEASE_DURATION_SECONDS(self) -> float: return self.jobs.MAINTENANCE_LEASE_DURATION_SECONDS
    @property
    def MAINTENANCE_AUTO_DELETE_ORPHANS(self) -> bool: return self.jobs.MAINTENANCE_AUTO_DELETE_ORPHANS
    @property
    def ADZUNA_APP_ID(self) -> Optional[str]: return self.jobs.ADZUNA_APP_ID
    @property
    def ADZUNA_APP_KEY(self) -> Optional[str]: return self.jobs.ADZUNA_APP_KEY
    @property
    def ADZUNA_DEFAULT_COUNTRY(self) -> str: return self.jobs.ADZUNA_DEFAULT_COUNTRY
    @property
    def ADZUNA_DEFAULT_QUERY(self) -> str: return self.jobs.ADZUNA_DEFAULT_QUERY
    @property
    def STRIPE_SECRET_KEY(self) -> Optional[str]: return self.billing.STRIPE_SECRET_KEY
    @property
    def STRIPE_WEBHOOK_SECRET(self) -> Optional[str]: return self.billing.STRIPE_WEBHOOK_SECRET
    @property
    def STRIPE_WEBHOOK_TOLERANCE_SECONDS(self) -> int: return self.billing.STRIPE_WEBHOOK_TOLERANCE_SECONDS
    @property
    def STRIPE_PRICE_ID_PRO(self) -> Optional[str]: return self.billing.STRIPE_PRICE_ID_PRO
    @property
    def STRIPE_PRICE_ID_UNLIMITED(self) -> Optional[str]: return self.billing.STRIPE_PRICE_ID_UNLIMITED
    @property
    def PLAN_CACHE_TTL_SECONDS(self) -> int: return self.billing.PLAN_CACHE_TTL_SECONDS


settings = Settings()


def validate_production_config(s: Settings = settings):
    """
    Enforces strict security invariants in production.
    Fails fast if production deployment uses insecure defaults or weak configurations.
    Warns in development mode.
    """
    if s.ENVIRONMENT == "production":
        # 1. Require strong, non-default SECRET_KEY
        if not s.SECRET_KEY or s.SECRET_KEY in KNOWN_DEFAULT_SECRETS or len(s.SECRET_KEY) < s.MIN_SECRET_LENGTH:
            raise RuntimeError(
                f"Production deployment requires a strong, non-default SECRET_KEY of at least {s.MIN_SECRET_LENGTH} characters."
            )

        # 2. Require COOKIE_SECURE=True
        if not s.COOKIE_SECURE:
            raise RuntimeError(
                "Production deployment requires COOKIE_SECURE=True to prevent cleartext session transmission."
            )

        # 3. Disallow insecure testclient in trusted proxies for production
        if "testclient" in s.trusted_proxies_set:
            raise RuntimeError(
                "Production deployment cannot include 'testclient' in TRUSTED_PROXIES."
            )

        # 4. Require explicit, strong, non-default CREDENTIAL_ENCRYPTION_KEY in production
        if not s.CREDENTIAL_ENCRYPTION_KEY or s.CREDENTIAL_ENCRYPTION_KEY in KNOWN_DEFAULT_SECRETS or len(s.CREDENTIAL_ENCRYPTION_KEY) < s.MIN_SECRET_LENGTH:
            raise RuntimeError(
                f"Production deployment requires an explicit, non-default CREDENTIAL_ENCRYPTION_KEY of at least {s.MIN_SECRET_LENGTH} characters."
            )

        # 5. Prohibit DEMO_MODE in production
        if s.RESII_DEMO_MODE:
            raise RuntimeError(
                "Production deployment prohibits RESII_DEMO_MODE=True. Demo accounts must be disabled."
            )

        # 6. Require explicit branding in production
        if not s.branding.APP_NAME or not s.branding.BRAND_DOMAIN or not s.branding.SUPPORT_EMAIL:
            raise RuntimeError(
                "Production deployment requires explicit APP_NAME, BRAND_DOMAIN, and SUPPORT_EMAIL."
            )
        if "localhost" in s.branding.BRAND_DOMAIN:
            raise RuntimeError(
                "Production deployment cannot use localhost as BRAND_DOMAIN."
            )

        for model_val in (s.ai.LLM_MODEL, s.ai.OPENROUTER_MODEL):
            if model_val and ("gemini-1.5-" in model_val or ":free" in model_val or model_val == "openrouter/free"):
                cfg_logger.warning(
                    f"[Config Deprecation Warning] Model '{model_val}' uses a stale or free-tier identifier; configure an explicit production model."
                )

        # 7. Require real email transport configuration in production when email features are enabled
        if s.email.EMAIL_FEATURES_ENABLED:
            if not s.email.EMAIL_FROM_ADDRESS:
                raise RuntimeError(
                    "Production deployment with EMAIL_FEATURES_ENABLED=true requires EMAIL_FROM_ADDRESS."
                )
            if s.email.EMAIL_BACKEND.lower() != "smtp":
                raise RuntimeError(
                    "Production deployment with EMAIL_FEATURES_ENABLED=true requires EMAIL_BACKEND=smtp."
                )
            if not s.email.SMTP_HOST or s.email.SMTP_PORT <= 0:
                raise RuntimeError(
                    "Production deployment with EMAIL_BACKEND=smtp requires valid SMTP_HOST and SMTP_PORT."
                )

        if not s.privacy.AI_CONSENT_VERSION or not s.privacy.ACCOUNT_DELETE_CONFIRMATION_PHRASE:
            raise RuntimeError(
                "Production deployment requires non-empty AI_CONSENT_VERSION and ACCOUNT_DELETE_CONFIRMATION_PHRASE."
            )
    else:
        if not s.SECRET_KEY or s.SECRET_KEY in KNOWN_DEFAULT_SECRETS or len(s.SECRET_KEY) < s.MIN_SECRET_LENGTH:
            raise RuntimeError(
                f"SECRET_KEY is not configured or too weak (min {s.MIN_SECRET_LENGTH} chars). Run 'python scripts/init_env.py' to generate .env."
            )
        if not s.CREDENTIAL_ENCRYPTION_KEY or s.CREDENTIAL_ENCRYPTION_KEY in KNOWN_DEFAULT_SECRETS or len(s.CREDENTIAL_ENCRYPTION_KEY) < s.MIN_SECRET_LENGTH:
            raise RuntimeError(
                f"CREDENTIAL_ENCRYPTION_KEY is not configured or too weak (min {s.MIN_SECRET_LENGTH} chars). Run 'python scripts/init_env.py' to generate .env."
            )
