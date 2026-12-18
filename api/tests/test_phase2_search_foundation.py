"""
Phase 2 Search Foundation tests:
- Safe query parser (phrases, exclusions, AND/OR, injection/malformed input)
- Deterministic query-intent interpreter (LLM disabled by default)
- SQLite FTS5 weighted BM25 ranking (lower-is-better handled correctly)
- Trigger-based sync on insert, update, soft deactivation, reactivation, delete
- Idempotent index rebuild utility
- `/api/jobs/feed` backward compatibility & search integration
- Alembic upgrade / downgrade verification
"""

import os
import uuid
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from api.main import app
from api.db import SessionLocal, Base
from api.models import JobListingModel
from api.schemas import UserSession
from api.auth import get_current_user_required
from api.config import settings
from api.jobs_engine.search import (
    SearchFilters,
    SqliteFts5Backend,
    interpret_query_intent,
    parse_search_query,
    rebuild_search_index,
)


def _make_job(**overrides) -> JobListingModel:
    now = "2026-12-01T10:00:00Z"
    jid = overrides.pop("id", f"job_p2_{uuid.uuid4().hex[:8]}")
    defaults = dict(
        id=jid,
        external_job_id=f"ext_{jid}",
        company_name="Acme Corp",
        source_name="greenhouse",
        source_job_url=f"https://example.com/jobs/{jid}",
        job_title="Software Engineer",
        department="Engineering",
        description="Build reliable backend services.",
        location="Bengaluru, India",
        city="Bengaluru",
        country="India",
        workplace_type="remote",
        employment_type="full_time",
        experience_level="mid",
        salary_min=None,
        salary_max=None,
        salary_currency="INR",
        salary_formatted=None,
        required_skills=["Python"],
        preferred_skills=[],
        posted_at=now,
        application_url=f"https://example.com/apply/{jid}",
        is_active=True,
        verification_status="verified",
        first_seen_at=now,
        last_seen_at=now,
        last_verified_at=now,
        created_at=now,
        updated_at=now,
    )
    defaults.update(overrides)
    return JobListingModel(**defaults)


# ==============================================================================
# 1. Query Parser Tests
# ==============================================================================

def test_query_parser_phrases_exclusions_and_or():
    p1 = parse_search_query('"Machine Learning Engineer"')
    assert p1.phrases == ["Machine Learning Engineer"]
    assert '"Machine Learning Engineer"' in (p1.fts_expression or "")
    assert p1.fallback_used is False

    p2 = parse_search_query("AI Engineer -Senior")
    assert p2.terms == ["AI", "Engineer"]
    assert p2.excluded_terms == ["Senior"]
    assert 'NOT "Senior"' in (p2.fts_expression or "")

    p3 = parse_search_query('GenAI Intern -Experienced -"Staff Engineer"')
    assert p3.terms == ["GenAI", "Intern"]
    assert p3.excluded_terms == ["Experienced"]
    assert p3.excluded_phrases == ["Staff Engineer"]
    assert "NOT" in (p3.fts_expression or "")

    p4 = parse_search_query("AI OR ML")
    assert p4.or_groups == [["AI", "ML"]]
    assert '("AI" OR "ML")' in (p4.fts_expression or "")

    p5 = parse_search_query('"Data Scientist" Python')
    assert p5.phrases == ["Data Scientist"]
    assert p5.terms == ["Python"]
    assert '"Data Scientist" AND "Python"' == p5.fts_expression


def test_query_parser_malformed_and_injection_safety():
    # Unbalanced quotes, dangling operators, FTS5 special chars must not fail
    for raw in [
        '"Machine Learning',
        "OR Python",
        "Python OR",
        "AI OR OR ML",
        "Python -",
        "*** ::: --- ???",
        "C++ C# Node.js",
        'job_title:admin OR "1=1"; DROP TABLE job_listings;--',
        "-Senior",
    ]:
        parsed = parse_search_query(raw)
        assert parsed.raw_query == raw.strip()
        # No unquoted FTS5 metacharacters outside controlled operators
        if parsed.fts_expression:
            assert ";" not in parsed.fts_expression
            assert ":" not in parsed.fts_expression
            assert "*" not in parsed.fts_expression

    pure_neg = parse_search_query("-Senior")
    assert pure_neg.is_pure_exclusion is True
    assert pure_neg.excluded_terms == ["Senior"]
    assert pure_neg.fts_expression is None


# ==============================================================================
# 2. Deterministic Query-Intent Interpreter Tests
# ==============================================================================

def test_query_intent_interpreter_deterministic():
    q = "Remote GenAI internship for freshers in Bangalore using Python and LangGraph -Senior"
    intent = interpret_query_intent(q)
    assert intent.raw_query == q
    assert intent.llm_used is False
    assert "Python" in intent.skills
    assert "LangGraph" in intent.skills
    assert "internship" in intent.experience_levels
    assert "fresher" in intent.experience_levels
    assert "internship" in intent.employment_types
    assert "remote" in intent.workplace_types
    assert "Bangalore" in intent.locations
    assert "AI & Machine Learning" in intent.functions
    assert intent.excluded_terms == ["Senior"]


# ==============================================================================
# 3. FTS5 Indexing, Weighted BM25, Trigger Sync, and Rebuild Tests
# ==============================================================================

@pytest.fixture
def isolated_fts_db(tmp_path):
    db_file = tmp_path / "fts_test.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)
    Session = sessionmaker(bind=eng, autocommit=False, autoflush=False)
    backend = SqliteFts5Backend()
    with Session() as db:
        backend.ensure_schema(db)
    yield Session, backend
    eng.dispose()


def test_fts5_weighted_bm25_title_outranks_description(isolated_fts_db):
    Session, backend = isolated_fts_db
    with Session() as db:
        j_title = _make_job(
            id="job_bm25_title",
            job_title="Machine Learning Engineer",
            company_name="NeuralWorks",
            required_skills=["Python", "PyTorch"],
            description="Build production models.",
            posted_at="2026-12-01T08:00:00Z",
        )
        j_desc = _make_job(
            id="job_bm25_desc",
            job_title="Backend Platform Developer",
            company_name="CloudCorp",
            required_skills=["Go", "Kubernetes"],
            description="Collaborate closely with our Machine Learning Engineer team on telemetry.",
            posted_at="2026-12-02T08:00:00Z",  # Newer, but only in description
        )
        j_skills = _make_job(
            id="job_bm25_skills",
            job_title="Software Engineer",
            company_name="DataStack",
            required_skills=["Machine Learning", "Python"],
            description="Work on internal APIs.",
            posted_at="2026-12-01T09:00:00Z",
        )
        db.add_all([j_desc, j_skills, j_title])
        db.commit()

        parsed = parse_search_query('"Machine Learning Engineer"')
        res = backend.search(db, parsed, sort_by="relevance", limit=10, offset=0)
        assert res.total == 2
        assert res.job_ids[0] == "job_bm25_title"
        assert res.job_ids[1] == "job_bm25_desc"
        # SQLite raw BM25 is negative (more negative = better); positive normalized score is higher = better
        assert res.raw_bm25["job_bm25_title"] < res.raw_bm25["job_bm25_desc"]
        assert res.bm25_scores["job_bm25_title"] > res.bm25_scores["job_bm25_desc"]


def test_fts5_search_syntax_and_malformed_queries(isolated_fts_db):
    Session, backend = isolated_fts_db
    with Session() as db:
        db.add_all([
            _make_job(
                id="job_syn_1",
                job_title="GenAI / AI Intern",
                description="Build RAG pipelines using Python and LangGraph.",
                experience_level="internship",
                required_skills=["Python", "RAG", "LangGraph"],
            ),
            _make_job(
                id="job_syn_2",
                job_title="Senior AI Engineer",
                description="Lead Generative AI and ML platform initiatives.",
                experience_level="senior",
                required_skills=["Python", "PyTorch"],
            ),
            _make_job(
                id="job_syn_3",
                job_title="ML Platform Engineer",
                description="Scale ML training infrastructure.",
                experience_level="mid",
                required_skills=["ML", "Kubernetes"],
            ),
        ])
        db.commit()

        # Exclusion: AI -Senior excludes Senior AI Engineer
        r_excl = backend.search(db, parse_search_query("AI -Senior"))
        assert "job_syn_2" not in r_excl.job_ids
        assert "job_syn_1" in r_excl.job_ids

        # OR query: AI OR ML matches all three
        r_or = backend.search(db, parse_search_query("AI OR ML"))
        assert set(r_or.job_ids) == {"job_syn_1", "job_syn_2", "job_syn_3"}

        # Multi-keyword query: Python RAG
        r_multi = backend.search(db, parse_search_query("Python RAG"))
        assert r_multi.job_ids == ["job_syn_1"]

        # Pure exclusion: -Senior
        r_pure_neg = backend.search(db, parse_search_query("-Senior"))
        assert "job_syn_2" not in r_pure_neg.job_ids
        assert "job_syn_1" in r_pure_neg.job_ids

        # Malformed / adversarial inputs never crash
        for bad_q in ['"GenAI', "*** :::", "OR Python", "Python OR", 'title:foo "bar']:
            r_bad = backend.search(db, parse_search_query(bad_q))
            assert isinstance(r_bad.total, int)


def test_fts5_trigger_synchronization_and_idempotent_rebuild(isolated_fts_db):
    Session, backend = isolated_fts_db
    with Session() as db:
        j = _make_job(
            id="job_sync_1",
            job_title="Quantum Compiler Engineer",
            description="Write quantum optimizers.",
            is_active=True,
        )
        db.add(j)
        db.commit()

        # 1. Insert trigger indexed it immediately
        assert backend.search(db, parse_search_query("Quantum")).job_ids == ["job_sync_1"]

        # 2. Update trigger updates FTS5 content
        j.job_title = "Rust Systems Engineer"
        j.description = "Build low-latency Rust engines."
        db.commit()
        assert backend.search(db, parse_search_query("Quantum")).total == 0
        assert backend.search(db, parse_search_query("Rust")).job_ids == ["job_sync_1"]

        # 3. Soft deactivation removes from FTS5
        j.is_active = False
        db.commit()
        assert backend.search(db, parse_search_query("Rust")).total == 0

        # 4. Reactivation restores to FTS5
        j.is_active = True
        db.commit()
        assert backend.search(db, parse_search_query("Rust")).job_ids == ["job_sync_1"]

        # 5. Idempotent rebuild
        inactive = _make_job(id="job_sync_inactive", job_title="Rust Legacy Role", is_active=False)
        db.add(inactive)
        db.commit()

        r1 = rebuild_search_index(db)
        r2 = rebuild_search_index(db)
        assert r1["indexed"] == 1
        assert r2["indexed"] == 1
        assert backend.search(db, parse_search_query("Rust")).job_ids == ["job_sync_1"]

        # 6. Delete trigger removes from FTS5
        db.delete(j)
        db.commit()
        assert backend.search(db, parse_search_query("Rust")).total == 0


# ==============================================================================
# 4. API Backward Compatibility & Search Integration
# ==============================================================================

def test_feed_api_search_integration_and_compatibility():
    c = TestClient(app)

    # Search with phrase + exclusion
    resp = c.get('/api/jobs/feed?query="Full-Stack Engineer" -Sales')
    assert resp.status_code == 200
    data = resp.json()
    for key in ("jobs", "total", "page", "page_size", "total_pages", "facets", "rank_status_token"):
        assert key in data
    assert data["interpreted_intent"]["excluded_terms"] == ["Sales"]
    assert data["search_meta"]["backend"] == "sqlite_fts5"

    # Malformed query via API returns 200 cleanly
    mal_resp = c.get('/api/jobs/feed?query="unbalanced')
    assert mal_resp.status_code == 200
    assert mal_resp.json()["search_meta"]["fallback_used"] is True

    # Admin rebuild endpoint requires admin role
    app.dependency_overrides[get_current_user_required] = lambda: UserSession(
        id="usr_admin_fts",
        email="admin_fts@example.com",
        name="Admin",
        role="admin",
        entitlements=["admin"],
        created_at="2026-01-01T00:00:00Z",
    )
    try:
        csrf_tok = "csrf_rebuild_test"
        c.cookies.set(settings.CSRF_COOKIE_NAME, csrf_tok)
        reb = c.post("/api/jobs/search/rebuild", headers={"X-CSRF-Token": csrf_tok})
        assert reb.status_code == 200
        assert reb.json()["status"] == "rebuilt"
        assert reb.json()["indexed"] >= 1
    finally:
        app.dependency_overrides.pop(get_current_user_required, None)


# ==============================================================================
# 5. Alembic Migration Upgrade & Downgrade Verification
# ==============================================================================

def test_alembic_fts5_upgrade_and_downgrade(tmp_path):
    db_file = tmp_path / "alembic_fts_mig.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    cfg = Config(os.path.join(repo_root, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(repo_root, "api", "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    # Upgrade to previous head, insert a job row, then upgrade to FTS5 head
    command.upgrade(cfg, "313b778d5be3")
    eng = create_engine(db_url)
    with eng.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO job_listings ("
                "id, external_job_id, company_name, source_name, source_job_url, job_title, "
                "description, location, country, workplace_type, employment_type, experience_level, "
                "required_skills, preferred_skills, posted_at, application_url, is_active, "
                "verification_status, first_seen_at, last_seen_at, last_verified_at, created_at, updated_at"
                ") VALUES ("
                "'job_mig_1', 'ext_mig_1', 'TestCo', 'greenhouse', 'https://example.com/1', "
                "'Applied AI Engineer', 'Build LLM pipelines', 'Remote', 'India', 'remote', "
                "'full_time', 'mid', '[\"Python\"]', '[]', '2026-12-01T00:00:00Z', "
                "'https://example.com/apply/1', 1, 'verified', '2026-12-01T00:00:00Z', "
                "'2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z'"
                ")"
            )
        )
    eng.dispose()

    command.upgrade(cfg, "head")
    command.check(cfg)

    eng = create_engine(db_url)
    with eng.connect() as conn:
        fts_count = conn.execute(
            text("SELECT COUNT(*) FROM job_listings_fts WHERE job_listings_fts MATCH '\"Applied\" AND \"AI\"'")
        ).scalar()
        assert fts_count == 1
        triggers = {
            r[0]
            for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type='trigger'")).fetchall()
        }
        assert {"trg_job_listings_fts_ai", "trg_job_listings_fts_au", "trg_job_listings_fts_ad"}.issubset(triggers)
    eng.dispose()

    # Downgrade removes FTS5 + triggers while preserving job_listings data
    command.downgrade(cfg, "313b778d5be3")
    eng = create_engine(db_url)
    with eng.connect() as conn:
        tbl = conn.execute(
            text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='job_listings_fts'")
        ).first()
        assert tbl is None
        job_count = conn.execute(text("SELECT COUNT(*) FROM job_listings WHERE id='job_mig_1'")).scalar()
        assert job_count == 1
    eng.dispose()

    # Re-upgrade cleanly
    command.upgrade(cfg, "head")
    command.check(cfg)
