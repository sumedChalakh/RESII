import os
import sqlite3
import datetime
from typing import Generator
from sqlalchemy import create_engine, event, or_, and_, inspect as sa_inspect
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker, Session
from api.config import settings
from api.models import (
    Base,
    UserModel,
    OAuthAccountModel,
    SessionModel,
    AuthTokenModel,
    OAuthStateModel,
    AIUsageLogModel,
    JobSyncLockModel,
    ResumeModel,
    JobApplicationModel,
    SavedSearchModel,
    AutoApplyPreferenceModel,
    CandidateFactsModel,
    SubmissionHistoryModel,
    UserProfileModel,
    UserPreferenceModel,
    UserSeasonModel,
    UserBillingModel,
    StripeEventModel,
    CoverLetterModel,
    AIProviderSettingModel,
    ExtensionPairingCodeModel,
    CompanyRegistryModel,
    JobListingModel,
    JobSyncLogModel,
    JobVerificationLogModel,
    TailoredResumeModel,
)
from api.security import hash_password
from api.ingestion import parse_text_into_document_tree

# Ensure engine is configured with WAL, foreign keys, and busy timeout
def create_app_engine(database_url: str = None):
    url = database_url or settings.DATABASE_URL
    # For SQLite, connect_args to check same thread = False for multi-threaded FastAPI
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False})
    return create_engine(url, pool_pre_ping=True, pool_recycle=300)

engine = create_app_engine()

@event.listens_for(Engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    """Enforces SQLite PRAGMAs: WAL mode, foreign keys, busy timeout."""
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.execute("PRAGMA busy_timeout=5000;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a database session with guaranteed closure."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def get_db_context(custom_engine=None):
    """Context manager for standalone / background database operations."""
    sm = sessionmaker(autocommit=False, autoflush=False, bind=custom_engine or engine)
    return sm()


def seed_demo_data(db: Session):
    """
    Idempotent development / demo seeder loaded from api/seed/demo_account.json.
    Creates demo user, resumes, applications, and account state from configuration.
    Strictly skipped in production environments, if RESII_DEMO_MODE is False,
    or if DEMO_USER_PASSWORD is not configured.
    """
    if settings.ENVIRONMENT == "production" or not settings.RESII_DEMO_MODE:
        return
    demo_uid = settings.security.DEMO_USER_ID
    demo_email = settings.security.DEMO_USER_EMAIL
    demo_password = settings.security.DEMO_USER_PASSWORD
    if not demo_password:
        return

    import json
    seed_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "seed", "demo_account.json")
    if not os.path.isfile(seed_path):
        return
    with open(seed_path, "r", encoding="utf-8") as f:
        seed = json.load(f)

    # Check if demo user already exists
    user_spec = seed["user"]
    try:
        demo_user = db.query(UserModel).filter(UserModel.id == demo_uid).first()
        if not demo_user:
            demo_user = UserModel(
                id=demo_uid,
                email=demo_email,
                name=user_spec["name"],
                role=user_spec["role"],
                avatar_url=None,
                created_at=user_spec["created_at"],
                entitlements=user_spec["entitlements"],
                password_hash=hash_password(demo_password),
            )
            db.add(demo_user)
            db.flush()
    except Exception:
        db.rollback()

    resume_text = seed["resume_text"]
    for res_spec in seed.get("resumes", []):
        existing = db.query(ResumeModel).filter(ResumeModel.id == res_spec["id"]).first()
        if not existing:
            doc_tree = parse_text_into_document_tree(resume_text, res_spec["filename"])
            kwargs = {
                "id": res_spec["id"],
                "user_id": demo_uid,
                "title": res_spec["title"],
                "version": res_spec["version"],
                "is_primary": res_spec["is_primary"],
                "ats_score": res_spec["ats_score"],
                "active_template": res_spec["active_template"],
                "document": doc_tree,
                "target_role": res_spec["target_role"],
                "target_company": res_spec["target_company"],
                "created_at": res_spec["created_at"],
                "updated_at": res_spec["updated_at"],
            }
            if res_spec.get("template_meta") is not None:
                kwargs["template_meta"] = res_spec["template_meta"]
            db.add(ResumeModel(**kwargs))

    if not db.query(UserProfileModel).filter(UserProfileModel.user_id == demo_uid).first():
        prof_spec = seed["profile"]
        db.add(UserProfileModel(user_id=demo_uid, email=demo_email, **prof_spec))

    if not db.query(UserPreferenceModel).filter(UserPreferenceModel.user_id == demo_uid).first():
        db.add(UserPreferenceModel(user_id=demo_uid, **seed["preferences"]))

    if not db.query(CandidateFactsModel).filter(CandidateFactsModel.user_id == demo_uid).first():
        db.add(CandidateFactsModel(user_id=demo_uid, facts=seed["facts"]))

    if not db.query(AutoApplyPreferenceModel).filter(AutoApplyPreferenceModel.user_id == demo_uid).first():
        db.add(AutoApplyPreferenceModel(user_id=demo_uid, **seed["auto_apply"]))

    if not db.query(UserSeasonModel).filter(UserSeasonModel.user_id == demo_uid).first():
        db.add(UserSeasonModel(user_id=demo_uid, season_data=seed["season_data"]))

    if not db.query(UserBillingModel).filter(UserBillingModel.user_id == demo_uid).first():
        db.add(UserBillingModel(user_id=demo_uid, **seed["billing"]))

    if db.query(JobApplicationModel).filter(JobApplicationModel.user_id == demo_uid).count() == 0:
        for app_spec in seed.get("applications", []):
            db.add(JobApplicationModel(user_id=demo_uid, **app_spec))

    try:
        db.commit()
    except Exception:
        db.rollback()


def seed_initial_companies(db: Session):
    """
    Seeds initial curated company registry for ATS job discovery.
    Prioritizes verified Indian technology companies and global tech leaders with active public ATS boards.
    """
    initial_registry = [
        # Greenhouse Boards (Empirically Verified Live Endpoints)
        {
            "id": "comp_gh_inmobi",
            "name": "InMobi",
            "career_page_url": "https://www.inmobi.com/company/careers",
            "ats_provider": "greenhouse",
            "ats_board_token": "inmobi",
            "website_url": "https://inmobi.com",
            "country": "India"
        },
        {
            "id": "comp_gh_stripe",
            "name": "Stripe",
            "career_page_url": "https://stripe.com/jobs",
            "ats_provider": "greenhouse",
            "ats_board_token": "stripe",
            "website_url": "https://stripe.com",
            "country": "Global"
        },
        {
            "id": "comp_gh_datadog",
            "name": "Datadog",
            "career_page_url": "https://www.datadoghq.com/careers",
            "ats_provider": "greenhouse",
            "ats_board_token": "datadog",
            "website_url": "https://datadoghq.com",
            "country": "Global"
        },
        {
            "id": "comp_gh_cloudflare",
            "name": "Cloudflare",
            "career_page_url": "https://www.cloudflare.com/careers/jobs",
            "ats_provider": "greenhouse",
            "ats_board_token": "cloudflare",
            "website_url": "https://cloudflare.com",
            "country": "Global"
        },
        # Lever Boards (Empirically Verified Live Endpoints)
        {
            "id": "comp_lev_meesho",
            "name": "Meesho",
            "career_page_url": "https://www.meesho.io/jobs",
            "ats_provider": "lever",
            "ats_board_token": "meesho",
            "website_url": "https://meesho.io",
            "country": "India"
        },
        {
            "id": "comp_lev_freshworks",
            "name": "Freshworks",
            "career_page_url": "https://www.freshworks.com/company/careers",
            "ats_provider": "lever",
            "ats_board_token": "freshworks",
            "website_url": "https://freshworks.com",
            "country": "India"
        },
        {
            "id": "comp_lev_spotify",
            "name": "Spotify",
            "career_page_url": "https://www.lifeatspotify.com/jobs",
            "ats_provider": "lever",
            "ats_board_token": "spotify",
            "website_url": "https://spotify.com",
            "country": "Global"
        },
        # Ashby Boards (Empirically Verified Live Endpoints)
        {
            "id": "comp_ash_signoz",
            "name": "SigNoz",
            "career_page_url": "https://signoz.io/careers",
            "ats_provider": "ashby",
            "ats_board_token": "signoz",
            "website_url": "https://signoz.io",
            "country": "India"
        },
        {
            "id": "comp_ash_openai",
            "name": "OpenAI",
            "career_page_url": "https://openai.com/careers",
            "ats_provider": "ashby",
            "ats_board_token": "openai",
            "website_url": "https://openai.com",
            "country": "Global"
        },
        {
            "id": "comp_ash_ramp",
            "name": "Ramp",
            "career_page_url": "https://ramp.com/careers",
            "ats_provider": "ashby",
            "ats_board_token": "ramp",
            "website_url": "https://ramp.com",
            "country": "Global"
        },
        {
            "id": "comp_ash_ashby",
            "name": "Ashby",
            "career_page_url": "https://www.ashbyhq.com/careers",
            "ats_provider": "ashby",
            "ats_board_token": "ashby",
            "website_url": "https://ashbyhq.com",
            "country": "Global"
        },
        {
            "id": "comp_ash_vapi",
            "name": "Vapi",
            "career_page_url": "https://vapi.ai/careers",
            "ats_provider": "ashby",
            "ats_board_token": "vapi",
            "website_url": "https://vapi.ai",
            "country": "Global"
        }
    ]

    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    for item in initial_registry:
        existing = db.query(CompanyRegistryModel).filter(
            or_(
                CompanyRegistryModel.id == item["id"],
                and_(
                    CompanyRegistryModel.ats_provider == item["ats_provider"],
                    CompanyRegistryModel.ats_board_token == item["ats_board_token"]
                )
            )
        ).first()
        if not existing:
            new_comp = CompanyRegistryModel(
                id=item["id"],
                name=item["name"],
                career_page_url=item["career_page_url"],
                ats_provider=item["ats_provider"],
                ats_board_token=item["ats_board_token"],
                website_url=item["website_url"],
                country=item["country"],
                status="active",
                sync_frequency_hours=settings.JOB_SYNC_INTERVAL_HOURS,
                is_active=True,
                created_at=now_iso,
                updated_at=now_iso
            )
            db.add(new_comp)
    try:
        db.commit()
    except Exception:
        db.rollback()


def init_db(custom_engine=None):
    """
    Initializes database schema and executes idempotent seeding.
    In production, on non-SQLite databases (e.g. PostgreSQL), or when Alembic
    already tracks the database (`alembic_version` exists), schema DDL is owned
    exclusively by Alembic so startup never creates tables out-of-band.
    """
    target_engine = custom_engine or engine
    try:
        has_alembic = sa_inspect(target_engine).has_table("alembic_version")
    except Exception:
        has_alembic = False

    allow_create_all = (
        os.getenv("RESII_AUTO_CREATE_TABLES") == "1"
        or (
            not has_alembic
            and settings.ENVIRONMENT != "production"
            and target_engine.dialect.name == "sqlite"
        )
    )
    if allow_create_all:
        try:
            Base.metadata.create_all(bind=target_engine, checkfirst=True)
        except Exception:
            pass

    # Idempotent SQLite-only schema compatibility checks
    if target_engine.dialect.name == "sqlite":
        try:
            from sqlalchemy import text
            with target_engine.connect() as conn:
                r = conn.execute(text("PRAGMA table_info(ai_provider_settings)")).fetchall()
                cols = [row[1] for row in r]
                if "api_key_encrypted" not in cols and len(cols) > 0:
                    conn.execute(text("ALTER TABLE ai_provider_settings ADD COLUMN api_key_encrypted TEXT"))
                    conn.commit()
                if "api_key_backup_encrypted" not in cols and len(cols) > 0:
                    conn.execute(text("ALTER TABLE ai_provider_settings ADD COLUMN api_key_backup_encrypted TEXT"))
                    conn.commit()
                if "api_key_backup_redacted" not in cols and len(cols) > 0:
                    conn.execute(text("ALTER TABLE ai_provider_settings ADD COLUMN api_key_backup_redacted VARCHAR(128)"))
                    conn.commit()

                r_ep = conn.execute(text("PRAGMA table_info(extension_pairing_codes)")).fetchall()
                cols_ep = [row[1] for row in r_ep]
                if "code" in cols_ep:
                    # Migrate to hash-only table: drop legacy table with NOT NULL code column
                    conn.execute(text("DROP TABLE extension_pairing_codes"))
                    conn.commit()
                    Base.metadata.create_all(bind=target_engine)
                elif "code_hash" not in cols_ep and len(cols_ep) > 0:
                    conn.execute(text("ALTER TABLE extension_pairing_codes ADD COLUMN code_hash VARCHAR(128)"))
                    conn.commit()

                # Immutability & Layout Preservation migrations for resumes & managed_files
                r_res = conn.execute(text("PRAGMA table_info(resumes)")).fetchall()
                cols_res = [row[1] for row in r_res]
                if "original_format" not in cols_res and len(cols_res) > 0:
                    conn.execute(text("ALTER TABLE resumes ADD COLUMN original_format VARCHAR(32) DEFAULT 'docx'"))
                if "original_file_hash" not in cols_res and len(cols_res) > 0:
                    conn.execute(text("ALTER TABLE resumes ADD COLUMN original_file_hash VARCHAR(64)"))
                if "original_page_count" not in cols_res and len(cols_res) > 0:
                    conn.execute(text("ALTER TABLE resumes ADD COLUMN original_page_count INTEGER DEFAULT 1"))
                conn.commit()

                r_mf = conn.execute(text("PRAGMA table_info(managed_files)")).fetchall()
                cols_mf = [row[1] for row in r_mf]
                if "file_hash" not in cols_mf and len(cols_mf) > 0:
                    conn.execute(text("ALTER TABLE managed_files ADD COLUMN file_hash VARCHAR(64)"))
                if "is_immutable" not in cols_mf and len(cols_mf) > 0:
                    conn.execute(text("ALTER TABLE managed_files ADD COLUMN is_immutable BOOLEAN DEFAULT 1"))
                conn.commit()

                # Account lifecycle, privacy & extension security columns (P4 & P5 migrations)
                r_usr = conn.execute(text("PRAGMA table_info(users)")).fetchall()
                cols_usr = [row[1] for row in r_usr]
                if len(cols_usr) > 0:
                    if "email_verified_at" not in cols_usr:
                        conn.execute(text("ALTER TABLE users ADD COLUMN email_verified_at VARCHAR(64)"))
                    if "ai_consent_at" not in cols_usr:
                        conn.execute(text("ALTER TABLE users ADD COLUMN ai_consent_at VARCHAR(64)"))
                    if "ai_consent_version" not in cols_usr:
                        conn.execute(text("ALTER TABLE users ADD COLUMN ai_consent_version VARCHAR(32)"))
                    conn.commit()

                r_sess = conn.execute(text("PRAGMA table_info(sessions)")).fetchall()
                cols_sess = [row[1] for row in r_sess]
                if len(cols_sess) > 0:
                    if "revoked_at" not in cols_sess:
                        conn.execute(text("ALTER TABLE sessions ADD COLUMN revoked_at VARCHAR(64)"))
                    if "user_agent" not in cols_sess:
                        conn.execute(text("ALTER TABLE sessions ADD COLUMN user_agent VARCHAR(512)"))
                    if "ip_address" not in cols_sess:
                        conn.execute(text("ALTER TABLE sessions ADD COLUMN ip_address VARCHAR(64)"))
                    conn.commit()

                r_et = conn.execute(text("PRAGMA table_info(extension_tokens)")).fetchall()
                cols_et = [row[1] for row in r_et]
                if len(cols_et) > 0:
                    if "revoked_at" not in cols_et:
                        conn.execute(text("ALTER TABLE extension_tokens ADD COLUMN revoked_at VARCHAR(64)"))
                    if "device_label" not in cols_et:
                        conn.execute(text("ALTER TABLE extension_tokens ADD COLUMN device_label VARCHAR(128)"))
                    conn.commit()

                r_ep2 = conn.execute(text("PRAGMA table_info(extension_pairing_codes)")).fetchall()
                cols_ep2 = [row[1] for row in r_ep2]
                if len(cols_ep2) > 0:
                    if "failed_attempts" not in cols_ep2:
                        conn.execute(text("ALTER TABLE extension_pairing_codes ADD COLUMN failed_attempts INTEGER NOT NULL DEFAULT 0"))
                    if "locked_until" not in cols_ep2:
                        conn.execute(text("ALTER TABLE extension_pairing_codes ADD COLUMN locked_until FLOAT"))
                    conn.commit()

                # Phase 3 job taxonomy & structured metadata columns
                r_jl = conn.execute(text("PRAGMA table_info(job_listings)")).fetchall()
                cols_jl = [row[1] for row in r_jl]
                if len(cols_jl) > 0:
                    if "state" not in cols_jl:
                        conn.execute(text("ALTER TABLE job_listings ADD COLUMN state VARCHAR(128)"))
                        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_job_listings_state ON job_listings (state)"))
                    if "functions" not in cols_jl:
                        conn.execute(text("ALTER TABLE job_listings ADD COLUMN functions JSON NOT NULL DEFAULT '[]'"))
                    if "industries" not in cols_jl:
                        conn.execute(text("ALTER TABLE job_listings ADD COLUMN industries JSON NOT NULL DEFAULT '[]'"))
                    if "normalized_skills" not in cols_jl:
                        conn.execute(text("ALTER TABLE job_listings ADD COLUMN normalized_skills JSON NOT NULL DEFAULT '[]'"))
                    if "internship_duration" not in cols_jl:
                        conn.execute(text("ALTER TABLE job_listings ADD COLUMN internship_duration VARCHAR(64)"))
                    if "is_paid" not in cols_jl:
                        conn.execute(text("ALTER TABLE job_listings ADD COLUMN is_paid BOOLEAN"))
                    if "degree_requirements" not in cols_jl:
                        conn.execute(text("ALTER TABLE job_listings ADD COLUMN degree_requirements JSON NOT NULL DEFAULT '[]'"))
                    if "graduation_batch" not in cols_jl:
                        conn.execute(text("ALTER TABLE job_listings ADD COLUMN graduation_batch VARCHAR(64)"))
                    if "visa_sponsorship" not in cols_jl:
                        conn.execute(text("ALTER TABLE job_listings ADD COLUMN visa_sponsorship BOOLEAN"))
                    conn.commit()
        except Exception:
            pass

    # Seed business data, demo data, and company registry if schema tables are present
    try:
        insp_after = sa_inspect(target_engine)
        has_core_tables = insp_after.has_table("users") and insp_after.has_table("companies")
    except Exception:
        has_core_tables = False
    if not has_core_tables:
        return

    sm = sessionmaker(autocommit=False, autoflush=False, bind=target_engine)
    with sm() as db:
        try:
            from api.seed.loader import seed_business_data
            seed_business_data(db)
        except Exception:
            db.rollback()
        seed_demo_data(db)
        seed_initial_companies(db)
        try:
            from api.jobs_engine.search import get_search_backend
            get_search_backend(db).ensure_schema(db)
        except Exception:
            db.rollback()
