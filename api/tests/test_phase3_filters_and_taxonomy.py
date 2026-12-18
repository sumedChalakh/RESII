"""
Phase 3 Intelligent Filters & Taxonomy tests:
- Skills normalization & aliases (sklearn, LLM, Gen AI, Postgres, JS, C++, C#, .NET)
- Multi-label Job Function & Industry taxonomy
- Word-boundary experience-level fix (preventing 'internal'/'international' false interns)
- Country/state normalization & optional posting metadata extraction
- Multi-value Simplify-style filters, date filters, unknown-metadata non-strict rule
- `exclude_applied` joined against `JobApplicationModel`
- `POST /api/jobs/search`, `GET /api/jobs/feed`, `GET /api/jobs/taxonomy`
- Idempotent `backfill_job_metadata` & Phase 3 Alembic upgrade/downgrade
"""

import datetime
import os
import uuid
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from api.main import app
from api.db import Base, SessionLocal
from api.models import JobApplicationModel, JobListingModel, UserModel
from api.schemas import UserSession
from api.auth import get_current_user_required
from api.config import settings
from api.security import hash_password, unsign_session_id, generate_csrf_token
from api.jobs_engine.normalizer import (
    enrich_normalized_job,
    extract_skills,
    infer_employment_type,
    infer_experience_level,
)
from api.jobs_engine.taxonomy import (
    classify_job_functions,
    classify_job_industries,
    extract_posting_metadata,
    normalize_country_name,
    normalize_location_fields,
    normalize_skill_name,
)
from api.jobs_engine.backfill import backfill_job_metadata
from api.jobs_engine.search import SearchFilters, SqliteFts5Backend, parse_search_query


# ==============================================================================
# 1. Taxonomy & Normalizer Tests
# ==============================================================================

def test_skill_aliases_and_symbol_extraction():
    assert normalize_skill_name("sklearn") == "scikit-learn"
    assert normalize_skill_name("LLM") == "Large Language Models"
    assert normalize_skill_name("Gen AI") == "Generative AI"
    assert normalize_skill_name("Postgres") == "PostgreSQL"
    assert normalize_skill_name("JS") == "JavaScript"

    extracted = extract_skills("Experience in C++, C#, .NET, Node.js, sklearn, LLM, Gen AI, and CI/CD.")
    for expected in ("C++", "C#", ".NET", "Node.js", "scikit-learn", "Large Language Models", "Generative AI", "CI/CD"):
        assert expected in extracted


def test_function_taxonomy_classifications():
    assert "AI_ML" in classify_job_functions("AI Engineer")
    gen_ai_fns = classify_job_functions("Generative AI Engineer")
    assert "NLP_LLM" in gen_ai_fns and "AI_ML" in gen_ai_fns
    research_fns = classify_job_functions("Machine Learning Research Intern")
    assert "AI_RESEARCH" in research_fns and "AI_ML" in research_fns
    assert "DATA_SCIENCE" in classify_job_functions("Data Scientist")
    assert "DATA_ENGINEERING" in classify_job_functions("Data Engineer")
    cv_fns = classify_job_functions("Computer Vision Engineer")
    assert "COMPUTER_VISION" in cv_fns and "AI_ML" in cv_fns


def test_normalizer_experience_word_boundaries_and_locations():
    # 'internal', 'international', 'internet' must NOT trigger 'internship'
    assert infer_experience_level(
        "Account Executive",
        "Manage international enterprise clients, internal stakeholders, and internet partnerships.",
    ) == "mid"
    assert infer_experience_level("Senior Engineer", "Mentor internal interns across teams.") == "senior"
    assert infer_experience_level("GenAI Intern", "Summer internship in ML.") == "internship"
    assert infer_employment_type("Software Co-op", "6-month co-op program") == "co_op"
    assert infer_employment_type("Engineering Apprenticeship", "12-month apprenticeship") == "apprenticeship"

    assert normalize_country_name("DE") == "Germany"
    assert normalize_country_name("IN") == "India"
    country, state, city = normalize_location_fields("Bengaluru, India", raw_country="Global")
    assert (country, state, city) == ("India", "Karnataka", "Bengaluru")


def test_posting_metadata_extraction_and_unknowns():
    meta = extract_posting_metadata(
        "GenAI Summer Intern",
        "6 months paid internship for B.Tech / Master's 2027 graduates. Visa sponsorship available.",
    )
    assert meta["internship_duration"] == "6 months"
    assert meta["is_paid"] is True
    assert "Bachelors" in meta["degree_requirements"] and "Masters" in meta["degree_requirements"]
    assert meta["graduation_batch"] == "2027"
    assert meta["visa_sponsorship"] is True

    empty_meta = extract_posting_metadata("Software Engineer", "Build APIs in Python.")
    assert empty_meta["internship_duration"] is None
    assert empty_meta["is_paid"] is None
    assert empty_meta["degree_requirements"] == []
    assert empty_meta["graduation_batch"] is None
    assert empty_meta["visa_sponsorship"] is None


# ==============================================================================
# 2. Multi-Value Filters, Strict vs Unknown Metadata & Exclude-Applied Tests
# ==============================================================================

def _make_enriched_job(**overrides) -> JobListingModel:
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    jid = overrides.pop("id", f"job_p3_{uuid.uuid4().hex[:8]}")
    raw = dict(
        id=jid,
        external_job_id=f"ext_{jid}",
        company_name="Acme AI",
        source_name="greenhouse",
        source_job_url=f"https://example.com/jobs/{jid}",
        job_title="GenAI Intern",
        department="AI",
        description="Work on Python and LangGraph.",
        location="Bengaluru, India",
        city="Bengaluru",
        country="India",
        workplace_type="remote",
        employment_type="internship",
        experience_level="internship",
        salary_min=None,
        salary_max=None,
        salary_currency="INR",
        salary_formatted=None,
        required_skills=["Python", "LangGraph"],
        preferred_skills=[],
        posted_at=now_iso,
        application_url=f"https://example.com/apply/{jid}",
        is_active=True,
        verification_status="verified",
        first_seen_at=now_iso,
        last_seen_at=now_iso,
        last_verified_at=now_iso,
        created_at=now_iso,
        updated_at=now_iso,
    )
    raw.update(overrides)
    enriched = enrich_normalized_job(raw)
    return JobListingModel(**enriched)


@pytest.fixture
def phase3_db(tmp_path):
    db_file = tmp_path / "phase3_test.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)
    Session = sessionmaker(bind=eng, autocommit=False, autoflush=False)
    backend = SqliteFts5Backend()
    with Session() as db:
        backend.ensure_schema(db)
    yield Session, backend
    eng.dispose()


def test_multivalue_filters_dates_and_unknown_metadata_rule(phase3_db):
    Session, backend = phase3_db
    now = datetime.datetime.now(datetime.timezone.utc)
    recent = (now - datetime.timedelta(days=2)).isoformat()
    old = (now - datetime.timedelta(days=45)).isoformat()

    with Session() as db:
        j1 = _make_enriched_job(
            id="p3_j1",
            job_title="GenAI Intern",
            company_name="Sarvam AI",
            location="Bengaluru, India",
            workplace_type="remote",
            experience_level="internship",
            employment_type="internship",
            description="6 months paid internship for 2027 graduates with Python and LangGraph.",
            posted_at=recent,
        )
        j2 = _make_enriched_job(
            id="p3_j2",
            job_title="Entry Level Data Engineer",
            company_name="Razorpay",
            location="Mumbai, India",
            workplace_type="hybrid",
            experience_level="fresher",
            employment_type="full_time",
            description="Build PySpark and Airflow pipelines.",
            posted_at=recent,
        )
        j3 = _make_enriched_job(
            id="p3_j3",
            job_title="Senior Backend Engineer",
            company_name="LegacyCorp",
            location="Berlin, Germany",
            country="DE",
            workplace_type="on_site",
            experience_level="senior",
            employment_type="full_time",
            description="Old senior posting.",
            posted_at=old,
        )
        db.add_all([j1, j2, j3])
        db.commit()

        # Multi-value experience + workplace + Bangalore/Bengaluru alias + date filter
        f1 = SearchFilters(
            experience_levels=["INTERNSHIP", "ENTRY_LEVEL"],
            workplace_types=["REMOTE", "HYBRID"],
            locations=["Bangalore", "Mumbai"],
            posted_within_days=7,
        )
        r1 = backend.search(db, None, filters=f1, sort_by="newest")
        assert set(r1.job_ids) == {"p3_j1", "p3_j2"}

        # Function filter + excluded company
        f2 = SearchFilters(function_ids=["NLP_LLM", "DATA_ENGINEERING"], excluded_companies=["Razorpay"])
        r2 = backend.search(db, None, filters=f2)
        assert r2.job_ids == ["p3_j1"]

        # ISO country filter ('Germany' matches 'DE' too)
        f3 = SearchFilters(countries=["Germany"])
        r3 = backend.search(db, None, filters=f3)
        assert r3.job_ids == ["p3_j3"]

        # Unknown metadata rule: is_paid=True without strict_filters keeps j2 (is_paid=None),
        # while strict_filters=True returns only j1 (explicitly paid).
        r_non_strict = backend.search(db, None, filters=SearchFilters(is_paid=True, strict_filters=False))
        assert "p3_j1" in r_non_strict.job_ids and "p3_j2" in r_non_strict.job_ids
        r_strict = backend.search(db, None, filters=SearchFilters(is_paid=True, strict_filters=True))
        assert r_strict.job_ids == ["p3_j1"]


def test_backfill_fixes_misclassified_internships_and_countries(phase3_db):
    Session, backend = phase3_db
    with Session() as db:
        # Insert raw un-enriched job with the Phase 1 false-positive bug
        bad_job = JobListingModel(
            id="p3_bad_1",
            external_job_id="ext_bad_1",
            company_name="EuroTech",
            source_name="smartrecruiters",
            source_job_url="https://example.com/bad1",
            job_title="Account Executive",
            description="Drive international revenue and collaborate with internal sales teams.",
            location="Berlin, Germany",
            country="DE",
            workplace_type="on_site",
            employment_type="full_time",
            experience_level="internship",  # historical false positive
            required_skills=["CRM"],
            preferred_skills=[],
            posted_at="2026-12-10T00:00:00Z",
            application_url="https://example.com/apply/bad1",
            is_active=True,
            verification_status="verified",
            first_seen_at="2026-12-10T00:00:00Z",
            last_seen_at="2026-12-10T00:00:00Z",
            last_verified_at="2026-12-10T00:00:00Z",
            created_at="2026-12-10T00:00:00Z",
            updated_at="2026-12-10T00:00:00Z",
        )
        db.add(bad_job)
        db.commit()

        res1 = backfill_job_metadata(db)
        assert res1["experience_fixed"] >= 1
        assert res1["countries_normalized"] >= 1

        db.refresh(bad_job)
        assert bad_job.experience_level == "mid"
        assert bad_job.country == "Germany"
        assert bad_job.city == "Berlin"

        # Idempotent second run
        res2 = backfill_job_metadata(db)
        assert res2["updated"] == 0


# ==============================================================================
# 3. API Endpoints: POST /api/jobs/search, exclude_applied, GET /api/jobs/taxonomy
# ==============================================================================

def test_structured_search_endpoint_exclude_applied_and_taxonomy():
    uid = f"usr_p3_{uuid.uuid4().hex[:6]}"
    email = f"{uid}@test.com"
    with SessionLocal() as db:
        u = UserModel(
            id=uid,
            email=email,
            name="Phase3 User",
            role="user",
            created_at="2026-12-01T00:00:00Z",
            entitlements=["job_search"],
            password_hash=hash_password("TestPass123!"),
        )
        db.add(u)
        db.commit()

    c = TestClient(app)
    login_r = c.post("/api/auth/login", json={"email": email, "password": "TestPass123!"})
    assert login_r.status_code == 200
    cookie = login_r.cookies.get("resii_session")
    sid = unsign_session_id(cookie, settings.SECRET_KEY)
    csrf = generate_csrf_token(sid, settings.SECRET_KEY)

    authed = TestClient(app, cookies={"resii_session": cookie})

    # 1. Taxonomy endpoint
    tax = authed.get("/api/jobs/taxonomy")
    assert tax.status_code == 200
    tax_data = tax.json()
    assert any(f["id"] == "AI_ML" for f in tax_data["functions"])
    assert "INTERNSHIP" in tax_data["experience_levels"]

    # 2. Structured POST /api/jobs/search
    s1 = authed.post(
        "/api/jobs/search",
        headers={"X-CSRF-Token": csrf},
        json={
            "query": "Python -Sales",
            "workplace_types": ["REMOTE", "HYBRID"],
            "exclude_applied": False,
            "sort_by": "newest",
            "page": 1,
            "page_size": 10,
        },
    )
    assert s1.status_code == 200
    d1 = s1.json()
    assert len(d1["results"]) >= 1
    assert d1["results"] == d1["jobs"]
    target_job = d1["results"][0]

    # 3. Track that job as applied, then verify exclude_applied=True hides it
    app_r = authed.post(
        "/api/jobs/applications",
        headers={"X-CSRF-Token": csrf},
        json={
            "job_id": target_job["id"],
            "title": target_job["title"],
            "company": target_job["company"],
            "stage": "applied",
        },
    )
    assert app_r.status_code in (200, 201)

    s2 = authed.post(
        "/api/jobs/search",
        headers={"X-CSRF-Token": csrf},
        json={
            "query": "Python -Sales",
            "workplace_types": ["REMOTE", "HYBRID"],
            "exclude_applied": True,
            "sort_by": "newest",
            "page": 1,
            "page_size": 25,
        },
    )
    assert s2.status_code == 200
    d2 = s2.json()
    assert d2["applied_filter"] is True
    assert all(j["id"] != target_job["id"] for j in d2["results"])

    # Also verify GET /api/jobs/feed?exclude_applied=true
    g_r = authed.get("/api/jobs/feed?query=Python&exclude_applied=true&workplace_types=REMOTE,HYBRID&sort_by=company")
    assert g_r.status_code == 200
    assert all(j["id"] != target_job["id"] for j in g_r.json()["jobs"])


# ==============================================================================
# 4. Phase 3 Alembic Upgrade & Downgrade Preserves FTS5 Triggers
# ==============================================================================

def test_phase3_alembic_upgrade_and_downgrade_preserves_triggers(tmp_path):
    db_file = tmp_path / "alembic_p3_mig.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    cfg = Config(os.path.join(repo_root, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(repo_root, "api", "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "head")
    command.check(cfg)

    eng = create_engine(db_url)
    with eng.connect() as conn:
        cols = {r[1] for r in conn.execute(text("PRAGMA table_info(job_listings)")).fetchall()}
        assert {"state", "functions", "industries", "normalized_skills", "visa_sponsorship"}.issubset(cols)
        triggers = {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type='trigger'")).fetchall()}
        assert {"trg_job_listings_fts_ai", "trg_job_listings_fts_au", "trg_job_listings_fts_ad"}.issubset(triggers)
    eng.dispose()

    # Downgrade one step to Phase 2 FTS5 revision and verify Phase 2 triggers remain intact
    command.downgrade(cfg, "f7a8b9c0d1e2")
    eng = create_engine(db_url)
    with eng.connect() as conn:
        cols = {r[1] for r in conn.execute(text("PRAGMA table_info(job_listings)")).fetchall()}
        assert "functions" not in cols
        triggers = {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type='trigger'")).fetchall()}
        assert {"trg_job_listings_fts_ai", "trg_job_listings_fts_au", "trg_job_listings_fts_ad"}.issubset(triggers)
    eng.dispose()

    command.upgrade(cfg, "head")
    command.check(cfg)
