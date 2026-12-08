import os
import sys
import tempfile
import atexit
import shutil
import pytest

# 1. Enforce isolated temporary test directories and database BEFORE api imports (idempotent across dual imports)
def _load_prod_database_url() -> str:
    env_val = os.environ.get("RESII_PROD_DATABASE_URL") or os.environ.get("DATABASE_URL") or ""
    if not env_val:
        try:
            from dotenv import dotenv_values
            repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            env_file = os.path.join(repo_root, ".env")
            if os.path.isfile(env_file):
                env_val = dotenv_values(env_file).get("DATABASE_URL") or ""
        except Exception:
            pass
    return env_val.strip()


_PROD_DATABASE_URL = _load_prod_database_url()
_TEST_DATABASE_URL = (os.environ.get("TEST_DATABASE_URL") or "").strip()

if _TEST_DATABASE_URL:
    if _PROD_DATABASE_URL and _TEST_DATABASE_URL == _PROD_DATABASE_URL:
        raise RuntimeError(
            "CRITICAL TEST ISOLATION FAILURE: TEST_DATABASE_URL points at the production DATABASE_URL. "
            "Refusing to run tests against production!"
        )

if not os.environ.get("RESII_TEST_ISOLATION_BOOTSTRAPPED"):
    _TEST_TEMP_DIR = tempfile.mkdtemp(prefix="rezifi_test_env_")
    _TEST_DB_PATH = os.path.join(_TEST_TEMP_DIR, "test_resii_isolated.db").replace("\\", "/")
    _TEST_UPLOADS_DIR = os.path.join(_TEST_TEMP_DIR, "uploads")
    _TEST_BACKUP_DIR = os.path.join(_TEST_TEMP_DIR, "backups")
    os.makedirs(_TEST_UPLOADS_DIR, exist_ok=True)
    os.makedirs(_TEST_BACKUP_DIR, exist_ok=True)

    # Set test environment variables (use TEST_DATABASE_URL Neon dev branch if provided, else isolated temp SQLite)
    if _PROD_DATABASE_URL:
        os.environ["RESII_PROD_DATABASE_URL"] = _PROD_DATABASE_URL
    os.environ["DATABASE_URL"] = _TEST_DATABASE_URL or f"sqlite:///{_TEST_DB_PATH}"
    os.environ["RESII_DATA_DIR"] = _TEST_TEMP_DIR
    os.environ["RESII_STORAGE_DIR"] = _TEST_UPLOADS_DIR
    os.environ["RESII_BACKUP_DIR"] = _TEST_BACKUP_DIR
    os.environ["ENVIRONMENT"] = "development"
    os.environ["RESII_DEMO_MODE"] = "true"
    os.environ["SECRET_KEY"] = "test_secret_key_at_least_32_characters_long_for_hmac!"
    os.environ["CREDENTIAL_ENCRYPTION_KEY"] = "test_encryption_key_at_least_32_characters_aes!"
    os.environ.setdefault("DEMO_USER_PASSWORD", "demo123")
    os.environ["RESII_TEST_ISOLATION_BOOTSTRAPPED"] = "1"
else:
    _TEST_TEMP_DIR = os.environ["RESII_DATA_DIR"]
    _TEST_DB_PATH = os.environ["DATABASE_URL"].replace("sqlite:///", "")
    _TEST_UPLOADS_DIR = os.environ["RESII_STORAGE_DIR"]
    _TEST_BACKUP_DIR = os.environ["RESII_BACKUP_DIR"]

# 2. Import api modules and verify isolation guard
from api.config import settings, BASE_DIR
from api.db import engine, Base, SessionLocal, init_db
from api.storage import storage_manager
from api.models import JobListingModel

PROD_DB_PATH = os.path.abspath(os.path.join(BASE_DIR, "data", "resii.db"))
ROOT_DB_PATH = os.path.abspath(os.path.join(BASE_DIR, "rezifi.db"))


def verify_test_db_isolation():
    """
    STRICT SAFETY GUARD:
    Confirms tests never write to production DATABASE_URL, data/resii.db, or rezifi.db.
    Aborts immediately if the resolved database matches production.
    """
    url = str(engine.url)
    if _PROD_DATABASE_URL and url == _PROD_DATABASE_URL:
        raise RuntimeError(
            "CRITICAL TEST ISOLATION FAILURE: Test engine URL matches production DATABASE_URL. "
            "Aborting test execution!"
        )
    if url.startswith("sqlite:///"):
        clean_path = url.replace("sqlite:///", "")
        resolved_path = os.path.abspath(clean_path)
        if resolved_path in (PROD_DB_PATH, ROOT_DB_PATH):
            raise RuntimeError(
                f"CRITICAL TEST ISOLATION FAILURE: Test database path '{resolved_path}' "
                f"matches production DB path '{PROD_DB_PATH}'. Aborting test execution!"
            )
        # Ensure we are operating in temp dir
        if not ("tmp" in resolved_path.lower() or "temp" in resolved_path.lower() or "rezifi_test_env_" in resolved_path.lower()):
            raise RuntimeError(
                f"SAFETY GUARD: Test DB '{resolved_path}' is not within an isolated temp directory!"
            )


# Execute isolation verification immediately upon pytest initialization
verify_test_db_isolation()


@pytest.fixture(scope="session", autouse=True)
def setup_test_suite_environment():
    """Session fixture creating all schema tables and seeding necessary test fixtures."""
    verify_test_db_isolation()
    init_db(engine)
    storage_manager.base_dir = _TEST_UPLOADS_DIR

    with SessionLocal() as db:
        if db.query(JobListingModel).count() == 0:
            sample_jobs = [
                JobListingModel(
                    id="job_test_001",
                    external_job_id="ext_test_001",
                    company_name="InMobi",
                    source_name="greenhouse",
                    source_job_url="https://boards.greenhouse.io/inmobi/jobs/123",
                    job_title="Senior Software Engineer",
                    department="Engineering",
                    description="Seeking Senior Software Engineer with strong Python, distributed systems, and React expertise.",
                    location="Bengaluru, Karnataka, India",
                    city="Bengaluru",
                    country="India",
                    workplace_type="hybrid",
                    employment_type="full_time",
                    experience_level="senior",
                    salary_min=2400000.0,
                    salary_max=3600000.0,
                    salary_currency="INR",
                    salary_formatted="₹24L - ₹36L",
                    required_skills=["Python", "Distributed Systems", "React"],
                    preferred_skills=["Docker", "Kubernetes", "AWS"],
                    posted_at="2026-11-20T10:00:00Z",
                    application_url="https://boards.greenhouse.io/inmobi/jobs/123#apply",
                    is_active=True,
                    verification_status="verified",
                    first_seen_at="2026-11-20T10:00:00Z",
                    last_seen_at="2026-11-20T10:00:00Z",
                    last_verified_at="2026-11-20T10:00:00Z",
                    created_at="2026-11-20T10:00:00Z",
                    updated_at="2026-11-20T10:00:00Z"
                ),
                JobListingModel(
                    id="job_test_002",
                    external_job_id="ext_test_002",
                    company_name="Stripe",
                    source_name="lever",
                    source_job_url="https://jobs.lever.co/stripe/456",
                    job_title="Staff Backend Architect",
                    department="Infrastructure",
                    description="Architecting high-scale global payments infrastructure in Python and Go.",
                    location="Remote",
                    city="Remote",
                    country="United States",
                    workplace_type="remote",
                    employment_type="full_time",
                    experience_level="senior",
                    salary_min=180000.0,
                    salary_max=240000.0,
                    salary_currency="USD",
                    salary_formatted="$180k - $240k",
                    required_skills=["Python", "Go", "Distributed Systems", "SQL"],
                    preferred_skills=["Kafka", "Redis"],
                    posted_at="2026-11-21T10:00:00Z",
                    application_url="https://jobs.lever.co/stripe/456#apply",
                    is_active=True,
                    verification_status="verified",
                    first_seen_at="2026-11-21T10:00:00Z",
                    last_seen_at="2026-11-21T10:00:00Z",
                    last_verified_at="2026-11-21T10:00:00Z",
                    created_at="2026-11-21T10:00:00Z",
                    updated_at="2026-11-21T10:00:00Z"
                ),
                JobListingModel(
                    id="job_test_003",
                    external_job_id="ext_test_003",
                    company_name="HubSpot",
                    source_name="greenhouse",
                    source_job_url="https://boards.greenhouse.io/hubspot/789",
                    job_title="Enterprise Account Director",
                    department="Sales",
                    description="Leading enterprise GTM, B2B SaaS revenue growth, strategic sales leadership, and account management.",
                    location="Remote",
                    city="Remote",
                    country="United States",
                    workplace_type="remote",
                    employment_type="full_time",
                    experience_level="director",
                    salary_min=190000.0,
                    salary_max=260000.0,
                    salary_currency="USD",
                    salary_formatted="$190k - $260k",
                    required_skills=["Enterprise Sales", "B2B SaaS", "GTM", "Revenue Growth"],
                    preferred_skills=["Account Management", "CRM"],
                    posted_at="2026-11-21T11:00:00Z",
                    application_url="https://boards.greenhouse.io/hubspot/789#apply",
                    is_active=True,
                    verification_status="verified",
                    first_seen_at="2026-11-21T11:00:00Z",
                    last_seen_at="2026-11-21T11:00:00Z",
                    last_verified_at="2026-11-21T11:00:00Z",
                    created_at="2026-11-21T11:00:00Z",
                    updated_at="2026-11-21T11:00:00Z"
                ),
                JobListingModel(
                    id="job_test_004",
                    external_job_id="ext_test_004",
                    company_name="CloudScale Systems",
                    source_name="greenhouse",
                    source_job_url="https://boards.greenhouse.io/cloudscale/101",
                    job_title="Senior Full-Stack Engineer",
                    department="Engineering",
                    description="Building modern full-stack systems using Python, FastAPI, React, and PostgreSQL.",
                    location="Remote",
                    city="Remote",
                    country="United States",
                    workplace_type="remote",
                    employment_type="full_time",
                    experience_level="senior",
                    salary_min=160000.0,
                    salary_max=210000.0,
                    salary_currency="USD",
                    salary_formatted="$160k - $210k",
                    required_skills=["Python", "React", "PostgreSQL", "Full-Stack"],
                    preferred_skills=["Docker", "TypeScript"],
                    posted_at="2026-11-21T12:00:00Z",
                    application_url="https://boards.greenhouse.io/cloudscale/101#apply",
                    is_active=True,
                    verification_status="verified",
                    first_seen_at="2026-11-21T12:00:00Z",
                    last_seen_at="2026-11-21T12:00:00Z",
                    last_verified_at="2026-11-21T12:00:00Z",
                    created_at="2026-11-21T12:00:00Z",
                    updated_at="2026-11-21T12:00:00Z"
                )
            ]
            db.add_all(sample_jobs)
            db.commit()

    yield
    # Cleanup on completion
    try:
        shutil.rmtree(_TEST_TEMP_DIR, ignore_errors=True)
    except Exception:
        pass


@atexit.register
def _cleanup():
    try:
        shutil.rmtree(_TEST_TEMP_DIR, ignore_errors=True)
    except Exception:
        pass
