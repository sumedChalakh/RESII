import datetime
import os
import shutil
import sqlite3
import tempfile
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from api.config import BASE_DIR, settings
from api.db import SessionLocal
from api.jobs_engine.search import (
    CandidateProjection,
    SearchFilters,
    clear_candidate_context_cache,
    get_cached_candidate_context,
    get_search_backend,
    interpret_query_intent,
    parse_search_query,
    rank_candidates,
    run_fuzzy_fallback,
)
from api.main import app
from api.models import JobListingModel, ResumeModel, UserModel
from api.security import generate_csrf_token, hash_password, unsign_session_id


def _make_job(
    *,
    job_id: str,
    title: str,
    company: str = "Acme AI",
    description: str = "Build scalable systems.",
    required_skills=None,
    preferred_skills=None,
    experience_level: str = "mid",
    employment_type: str = "full_time",
    workplace_type: str = "remote",
    location: str = "Bengaluru, India",
    city: str = "Bengaluru",
    country: str = "India",
    posted_at: str = "2026-12-15T00:00:00Z",
) -> JobListingModel:
    return JobListingModel(
        id=job_id,
        external_job_id=f"ext_{job_id}",
        source_name="greenhouse",
        source_job_url=f"https://acme.example.com/jobs/{job_id}",
        company_name=company,
        company_website="https://acme.example.com",
        job_title=title,
        location=location,
        city=city,
        state="Karnataka" if country == "India" else None,
        country=country,
        workplace_type=workplace_type,
        employment_type=employment_type,
        experience_level=experience_level,
        department="Engineering",
        description=description,
        required_skills=list(required_skills or []),
        preferred_skills=list(preferred_skills or []),
        normalized_skills=list((required_skills or []) + (preferred_skills or [])),
        functions=["AI_ML"],
        industries=["AI_SAAS"],
        posted_at=posted_at,
        application_url=f"https://acme.example.com/jobs/{job_id}",
        is_active=True,
        verification_status="verified",
        first_seen_at=posted_at,
        last_seen_at=posted_at,
        last_verified_at=posted_at,
        created_at=posted_at,
        updated_at=posted_at,
    )


def _create_authed_client(resume_doc=None, target_role=None):
    uid = f"usr_p4_{uuid.uuid4().hex[:8]}"
    email = f"{uid}@test.com"
    with SessionLocal() as db:
        u = UserModel(
            id=uid,
            email=email,
            name="Phase4 Tester",
            role="user",
            created_at="2026-12-01T00:00:00Z",
            entitlements=["job_search"],
            password_hash=hash_password("TestPass123!"),
        )
        db.add(u)
        if resume_doc is not None:
            r = ResumeModel(
                id=f"res_{uid}",
                user_id=uid,
                title="Primary Resume",
                target_role=target_role,
                is_primary=True,
                ats_score=82,
                document=resume_doc,
                created_at="2026-12-01T00:00:00Z",
                updated_at="2026-12-10T00:00:00Z",
            )
            db.add(r)
        db.commit()

    anon = TestClient(app)
    login_r = anon.post("/api/auth/login", json={"email": email, "password": "TestPass123!"})
    assert login_r.status_code == 200
    cookie = login_r.cookies.get("resii_session")
    sid = unsign_session_id(cookie, settings.SECRET_KEY)
    csrf = generate_csrf_token(sid, settings.SECRET_KEY)
    return TestClient(app, cookies={"resii_session": cookie}), csrf, uid


def test_typo_correction_and_trigram_fallback():
    job_ids = [
        f"p4_ml_{uuid.uuid4().hex[:6]}",
        f"p4_py_{uuid.uuid4().hex[:6]}",
        f"p4_gen_{uuid.uuid4().hex[:6]}",
        f"p4_noise_{uuid.uuid4().hex[:6]}",
    ]
    with SessionLocal() as db:
        get_search_backend(db).ensure_schema(db)
        jobs = [
            _make_job(
                job_id=job_ids[0],
                title="Machine Learning Engineer",
                required_skills=["Python", "PyTorch", "TensorFlow"],
            ),
            _make_job(
                job_id=job_ids[1],
                title="Python Developer",
                required_skills=["Python", "FastAPI", "PostgreSQL"],
            ),
            _make_job(
                job_id=job_ids[2],
                title="Generative AI Engineer",
                required_skills=["Large Language Models", "LangGraph", "Python"],
            ),
            _make_job(
                job_id=job_ids[3],
                title="Facilities Coordinator",
                company="Office Ops",
                description="Manage vending machne maintenance and building badge access.",
                required_skills=["Operations"],
            ),
        ]
        db.add_all(jobs)
        db.commit()

    client = TestClient(app)
    try:
        # 1. Exact query should NOT trigger fuzzy fallback
        r_exact = client.get("/api/jobs/feed", params={"query": "Machine Learning Engineer"})
        assert r_exact.status_code == 200
        d_exact = r_exact.json()
        assert d_exact["search_meta"]["fuzzy_used"] is False
        assert any(j["id"] == job_ids[0] for j in d_exact["results"])

        # 2. Typo: Machne Learning -> finds Machine Learning Engineer, excludes Facilities prose noise
        r_ml = client.get("/api/jobs/feed", params={"query": "Machne Learning"})
        assert r_ml.status_code == 200
        d_ml = r_ml.json()
        assert d_ml["search_meta"]["fuzzy_used"] is True
        ml_ids = [j["id"] for j in d_ml["results"]]
        assert job_ids[0] in ml_ids
        assert job_ids[3] not in ml_ids

        # 3. Typo: Pythn Developer -> Python Developer
        r_py = client.get("/api/jobs/feed", params={"query": "Pythn Developer"})
        assert r_py.status_code == 200
        d_py = r_py.json()
        assert d_py["search_meta"]["fuzzy_used"] is True
        assert any(j["id"] == job_ids[1] for j in d_py["results"])

        # 4. Typo: Genarative AI -> Generative AI Engineer
        r_gen = client.get("/api/jobs/feed", params={"query": "Genarative AI"})
        assert r_gen.status_code == 200
        d_gen = r_gen.json()
        assert d_gen["search_meta"]["fuzzy_used"] is True
        assert any(j["id"] == job_ids[2] for j in d_gen["results"])

        # 5. Direct trigram isolation check: trigram column covers title/company/skills only
        with SessionLocal() as db:
            backend = get_search_backend(db)
            tri = backend.search_trigram(db, '"vending" OR "machne"')
            assert all(c.id != job_ids[3] for c in tri)
    finally:
        with SessionLocal() as db:
            db.query(JobListingModel).filter(JobListingModel.id.in_(job_ids)).delete(synchronize_session=False)
            db.commit()


def test_full_database_retrieval_beyond_pool_limit():
    needle_id = f"p4_needle_{uuid.uuid4().hex[:6]}"
    filler_ids = [f"p4_fill_{i}_{uuid.uuid4().hex[:4]}" for i in range(230)]

    with SessionLocal() as db:
        get_search_backend(db).ensure_schema(db)
        rows = [
            _make_job(
                job_id=needle_id,
                title="Robotics Controls Engineer",
                company="DeepMotion Labs",
                description="Autonomous mobile robotics navigation with ROS2 and C++.",
                required_skills=["ROS2", "C++", "Control Systems"],
                posted_at="2026-10-01T00:00:00Z",  # older than all 230 filler jobs
            )
        ]
        for i, fid in enumerate(filler_ids):
            rows.append(
                _make_job(
                    job_id=fid,
                    title=f"Retail Store Supervisor {i}",
                    company="RetailCorp",
                    description="Store inventory and point of sale management.",
                    required_skills=["Retail", "Merchandising"],
                    posted_at="2026-12-18T00:00:00Z",
                )
            )
        db.add_all(rows)
        db.commit()

    resume_doc = {
        "header": {"title": "Robotics Controls Engineer", "location": "Bengaluru, India"},
        "sections": [
            {
                "id": "sec_skills",
                "type": "skills",
                "title": "Technical Skills",
                "blocks": [{"lines": [{"text": "ROS2, C++, Control Systems, Python"}]}],
            },
            {
                "id": "sec_exp",
                "type": "experience",
                "title": "Experience",
                "items": [{"title": "Robotics Engineer", "subtitle": "AutoBot", "bullets": ["Built ROS2 stack"]}],
            },
        ],
    }
    authed, _, _ = _create_authed_client(resume_doc=resume_doc, target_role="Robotics Controls Engineer")

    try:
        # Unfiltered authenticated best_match across >200 jobs must still locate the older #1 fit
        resp = authed.get("/api/jobs/feed", params={"sort_by": "best_match", "page_size": 10})
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] >= 231
        assert data["search_meta"]["retrieval_scope"] == "full_database"
        assert data["results"][0]["id"] == needle_id
        assert data["results"][0]["match_percentage"] >= 80
        assert data["results"][0]["score_breakdown"]["score_type"] == "ranking_relevance"
    finally:
        with SessionLocal() as db:
            db.query(JobListingModel).filter(
                JobListingModel.id.in_([needle_id] + filler_ids)
            ).delete(synchronize_session=False)
            db.commit()


def test_multi_component_ranking_rules():
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    old_iso = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=25)).isoformat()

    # Junior / Intern candidate seeking GenAI internship
    clear_candidate_context_cache()
    ctx = get_cached_candidate_context(
        user_id="u_rank",
        resume_id="r_rank",
        resume_updated_at="2026-12-10T00:00:00Z",
        resume_doc={
            "header": {"title": "AI Intern", "location": "Bengaluru, India"},
            "sections": [
                {
                    "id": "sec_skills",
                    "type": "skills",
                    "title": "Technical Skills",
                    "blocks": [{"lines": [{"text": "Python, LangGraph, scikit-learn, PostgreSQL"}]}],
                },
                {
                    "id": "sec_exp",
                    "type": "experience",
                    "title": "Experience",
                    "items": [{"title": "ML Intern", "subtitle": "Lab", "bullets": ["Built RAG pipeline"]}],
                },
            ],
        },
        target_role="GenAI Intern",
        auto_apply_prefs={"remote_only": True, "target_roles": ["GenAI Intern"]},
    )

    q = "Remote GenAI internship in Bangalore using Python and LangGraph"
    parsed = parse_search_query(q)
    intent = interpret_query_intent(q, parsed=parsed, llm_enabled=False)

    exact_intern_remote = CandidateProjection(
        id="job_exact_remote",
        job_title="GenAI Intern",
        company_name="NovaAI",
        location="Bengaluru, India",
        city="Bengaluru",
        country="India",
        workplace_type="remote",
        employment_type="internship",
        experience_level="internship",
        posted_at=now_iso,
        required_skills=["Python", "LangGraph", "sklearn"],
        preferred_skills=["scikit-learn", "Postgres"],  # duplicate alias shouldn't double-count
        normalized_skills=["Python", "LangGraph", "scikit-learn", "PostgreSQL"],
        functions=["AI_ML", "NLP_LLM"],
        industries=["AI_SAAS"],
        bm25_pos=14.0,
    )
    hybrid_intern_older = CandidateProjection(
        id="job_hybrid_older",
        job_title="GenAI Intern",
        company_name="NovaAI 2",
        location="Bengaluru, India",
        city="Bengaluru",
        country="India",
        workplace_type="hybrid",
        employment_type="internship",
        experience_level="internship",
        posted_at=old_iso,
        required_skills=["Python", "LangGraph"],
        preferred_skills=[],
        normalized_skills=["Python", "LangGraph"],
        functions=["AI_ML"],
        industries=["AI_SAAS"],
        bm25_pos=14.0,
    )
    senior_genai = CandidateProjection(
        id="job_senior",
        job_title="Senior GenAI Architect",
        company_name="MegaCorp",
        location="Bengaluru, India",
        city="Bengaluru",
        country="India",
        workplace_type="remote",
        employment_type="full_time",
        experience_level="senior",
        posted_at=now_iso,
        required_skills=["Python", "LangGraph"],
        preferred_skills=[],
        normalized_skills=["Python", "LangGraph"],
        functions=["AI_ML", "NLP_LLM"],
        industries=["AI_SAAS"],
        bm25_pos=15.0,
    )
    missing_skills_neutral = CandidateProjection(
        id="job_missing_meta",
        job_title="AI Intern",
        company_name="MinimalMeta",
        location="Bengaluru, India",
        city="Bengaluru",
        country="India",
        workplace_type="remote",
        employment_type="internship",
        experience_level="",
        posted_at=now_iso,
        required_skills=[],
        preferred_skills=[],
        normalized_skills=[],
        functions=["AI_ML"],
        industries=[],
        bm25_pos=10.0,
    )

    ranked = rank_candidates(
        [senior_genai, hybrid_intern_older, missing_skills_neutral, exact_intern_remote],
        parsed_query=parsed,
        intent=intent,
        candidate_ctx=ctx,
    )
    by_id = {rc.projection.id: rc for rc in ranked}

    # 1. Remote exact intern beats hybrid older intern AND senior role
    assert ranked[0].projection.id == "job_exact_remote"
    assert by_id["job_exact_remote"].overall_score > by_id["job_hybrid_older"].overall_score
    # 2. Seniority guardrail keeps senior role below internship for intern-seeking user
    assert by_id["job_senior"].seniority_mismatch is True
    assert by_id["job_senior"].overall_score < by_id["job_exact_remote"].overall_score
    assert by_id["job_senior"].overall_score <= 49
    # 3. Remote preference does NOT hard-exclude hybrid jobs
    assert "job_hybrid_older" in by_id
    # 4. No skill double-counting: scikit-learn only listed once in matched_skills
    canon_matched = [s.lower() for s in by_id["job_exact_remote"].matched_skills]
    assert sum(1 for s in canon_matched if s in ("sklearn", "scikit-learn")) == 1
    # 5. Missing metadata stays eligible with reasonable neutral score
    assert by_id["job_missing_meta"].overall_score > by_id["job_senior"].overall_score
    # 6. Component breakdown transparency
    bd = by_id["job_exact_remote"].score_breakdown
    assert bd["score_type"] == "ranking_relevance"
    assert "not a hiring probability" in bd["disclaimer"].lower()
    for key in (
        "query_relevance",
        "skills_match",
        "role_title_match",
        "experience_compatibility",
        "resume_compatibility",
        "preference_compatibility",
        "posting_freshness",
    ):
        assert bd[key] is not None


def test_candidate_context_caching_avoids_reparsing(monkeypatch):
    import api.jobs_engine.search.ranker as ranker_mod

    clear_candidate_context_cache()
    call_count = {"n": 0}
    real_builder = ranker_mod.build_evidence_ledger

    def counting_builder(**kwargs):
        call_count["n"] += 1
        return real_builder(**kwargs)

    monkeypatch.setattr(ranker_mod, "build_evidence_ledger", counting_builder)

    doc = {"header": {"title": "ML Engineer"}, "skills": {"technical": ["Python", "PyTorch"]}}
    ctx1 = get_cached_candidate_context("u1", "res1", "2026-12-01T00:00:00Z", doc)
    ctx2 = get_cached_candidate_context("u1", "res1", "2026-12-01T00:00:00Z", doc)
    assert ctx1 is ctx2
    assert call_count["n"] == 1

    # Cache invalidates when updated_at changes
    ctx3 = get_cached_candidate_context("u1", "res1", "2026-12-02T00:00:00Z", doc)
    assert ctx3 is not ctx1
    assert call_count["n"] == 2


def test_phase4_trigram_alembic_upgrade_downgrade(tmp_path):
    temp_db = tmp_path / "alembic_p4.db"
    cfg = Config(os.path.join(BASE_DIR, "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{temp_db.as_posix()}")

    command.upgrade(cfg, "head")
    command.check(cfg)

    conn = sqlite3.connect(str(temp_db))
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    triggers = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()}
    conn.close()

    assert "job_listings_trigram" in tables
    assert {"trg_job_listings_tri_ai", "trg_job_listings_tri_au", "trg_job_listings_tri_ad"}.issubset(triggers)

    command.downgrade(cfg, "a9b8c7d6e5f4")
    conn = sqlite3.connect(str(temp_db))
    tables_after = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    triggers_after = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()}
    conn.close()

    assert "job_listings_trigram" not in tables_after
    assert "trg_job_listings_tri_ai" not in triggers_after

    # Clean re-upgrade to current head
    command.upgrade(cfg, "head")
    command.check(cfg)
