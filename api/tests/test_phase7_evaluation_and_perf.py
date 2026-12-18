import datetime
import os
import sqlite3

from alembic import command
from alembic.config import Config

from api.config import BASE_DIR
from api.db import SessionLocal
from api.jobs_engine.search import (
    CandidateContext,
    get_search_backend,
    interpret_query_intent,
    parse_search_query,
    rank_candidates,
)
from api.jobs_engine.search.backend import CandidateProjection
from api.jobs_engine.search.evaluation import EVAL_QUERIES, evaluate_search_modes
from api.models import JobListingModel


def test_eval_dataset_size_categories_and_rubric_metadata():
    assert len(EVAL_QUERIES) >= 100
    categories = {q.category for q in EVAL_QUERIES}
    expected_cats = {
        "ai_engineer",
        "ml_engineer",
        "data_scientist",
        "genai_engineer",
        "rag_engineer",
        "agentic_ai",
        "data_engineer",
        "internships_fresher",
        "seniority_constraints",
        "location_remote",
        "skills_and_exclusions",
        "phrases_and_or",
        "typos",
        "ambiguous_malformed",
    }
    assert expected_cats.issubset(categories)
    assert all(q.judgment_source == "deterministic_rubric" for q in EVAL_QUERIES)


def test_phase7_query_skill_recall_does_not_penalize_multi_skill_jobs():
    """Searching `AI Engineer Python` without a resume must not let a single-skill non-AI role beat an AI Engineer."""
    pq = parse_search_query("AI Engineer Python")
    intent = interpret_query_intent("AI Engineer Python", parsed=pq, llm_enabled=False)

    ai_job = CandidateProjection(
        id="j_ai",
        job_title="AI Engineer",
        company_name="DeepMinded",
        location="Bengaluru, India",
        country="India",
        workplace_type="hybrid",
        employment_type="full_time",
        experience_level="mid",
        required_skills=("Python", "PyTorch", "LangChain", "Docker", "FastAPI"),
        preferred_skills=("Kubernetes",),
        normalized_skills=("Python", "PyTorch", "LangChain", "Docker", "FastAPI"),
        functions=("AI_ML",),
        industries=("AI_ML",),
        posted_at="2026-12-10T00:00:00Z",
        bm25_pos=8.0,
    )
    pm_job = CandidateProjection(
        id="j_pm",
        job_title="Enterprise Solutions Manager",
        company_name="BizCorp",
        location="Bengaluru, India",
        country="India",
        workplace_type="remote",
        employment_type="full_time",
        experience_level="mid",
        required_skills=("Python",),
        preferred_skills=(),
        normalized_skills=("Python",),
        functions=("SALES",),
        industries=("ENTERPRISE",),
        posted_at="2026-12-17T00:00:00Z",
        bm25_pos=8.2,
    )

    ranked = rank_candidates([pm_job, ai_job], parsed_query=pq, intent=intent, candidate_ctx=None)
    assert ranked[0].projection.id == "j_ai"


def test_phase7_location_and_title_seniority_guardrails():
    # 1. Explicit location in query outranks mismatched-country remote jobs
    pq_loc = parse_search_query("AI Engineer Bangalore")
    int_loc = interpret_query_intent("AI Engineer Bangalore", parsed=pq_loc, llm_enabled=False)
    blr_job = CandidateProjection(
        id="j_blr",
        job_title="AI Engineer",
        company_name="LocalAI",
        location="Bengaluru, India",
        city="Bengaluru",
        country="India",
        workplace_type="on_site",
        employment_type="full_time",
        experience_level="mid",
        posted_at="2026-12-10T00:00:00Z",
        bm25_pos=7.5,
    )
    us_job = CandidateProjection(
        id="j_us",
        job_title="AI Engineer",
        company_name="USCorp",
        location="San Francisco, CA",
        city="San Francisco",
        country="United States",
        workplace_type="remote",
        employment_type="full_time",
        experience_level="mid",
        posted_at="2026-12-18T00:00:00Z",
        bm25_pos=8.0,
    )
    r_loc = rank_candidates([us_job, blr_job], parsed_query=pq_loc, intent=int_loc, candidate_ctx=None)
    assert r_loc[0].projection.id == "j_blr"

    # 2. Seniority guardrail inspects title markers even if experience_level column drifted
    pq_int = parse_search_query("GenAI Intern")
    int_int = interpret_query_intent("GenAI Intern", parsed=pq_int, llm_enabled=False)
    intern_job = CandidateProjection(
        id="j_int",
        job_title="AI Research Intern",
        company_name="Lab",
        location="Bengaluru",
        country="India",
        workplace_type="remote",
        employment_type="internship",
        experience_level="internship",
        posted_at="2026-12-10T00:00:00Z",
        bm25_pos=5.0,
    )
    senior_drifted = CandidateProjection(
        id="j_sr",
        job_title="Senior GenAI Architect",
        company_name="Corp",
        location="Bengaluru",
        country="India",
        workplace_type="remote",
        employment_type="full_time",
        experience_level="mid",  # Drifted tag, but title says Senior
        posted_at="2026-12-18T00:00:00Z",
        bm25_pos=12.0,
    )
    r_int = rank_candidates([senior_drifted, intern_job], parsed_query=pq_int, intent=int_int, candidate_ctx=None)
    assert r_int[0].projection.id == "j_int"
    assert r_int[1].seniority_mismatch is True


def test_phase7_detail_limit_preserves_exact_order_and_scores():
    pq = parse_search_query("Python Engineer")
    intent = interpret_query_intent("Python Engineer", parsed=pq, llm_enabled=False)
    cands = [
        CandidateProjection(
            id=f"j_{i}",
            job_title="Python Engineer" if i % 2 == 0 else "Backend Developer",
            company_name=f"Comp{i}",
            location="Bengaluru, India",
            country="India",
            workplace_type="remote" if i % 3 == 0 else "hybrid",
            employment_type="full_time",
            experience_level="mid",
            required_skills=("Python", "FastAPI") if i % 2 == 0 else ("Java",),
            posted_at=f"2026-12-{10 + (i % 8):02d}T00:00:00Z",
            bm25_pos=float(i % 7 + 1),
        )
        for i in range(30)
    ]

    full = rank_candidates(cands, parsed_query=pq, intent=intent, candidate_ctx=None, detail_limit=None)
    partial = rank_candidates(cands, parsed_query=pq, intent=intent, candidate_ctx=None, detail_limit=5)

    assert len(partial) == len(full) == 30
    assert [(r.projection.id, r.overall_score) for r in partial] == [(r.projection.id, r.overall_score) for r in full]
    assert partial[0].score_breakdown["overall"] == full[0].score_breakdown["overall"]
    assert partial[4].explanation == full[4].explanation
    assert partial[10].score_breakdown == {}


def test_phase7_evaluation_harness_runs_on_db_subset():
    subset = EVAL_QUERIES[:6]
    with SessionLocal() as db:
        get_search_backend(db).ensure_schema(db)
        out = evaluate_search_modes(db, queries=subset, candidate_ctx=None)
        assert out["dataset_size"] == 6
        assert out["judgment_source"] == "deterministic_rubric"
        assert set(out["overall"].keys()) == {"baseline_ilike", "baseline_bm25", "ranked_engine"}


def test_phase7_alembic_facet_index_upgrade_downgrade(tmp_path):
    temp_db = tmp_path / "alembic_p7.db"
    cfg = Config(os.path.join(BASE_DIR, "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{temp_db.as_posix()}")

    command.upgrade(cfg, "head")
    command.check(cfg)

    conn = sqlite3.connect(str(temp_db))
    idxs = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
    conn.close()
    assert "ix_job_active_facets" in idxs

    command.downgrade(cfg, "d3e4f5a6b7c8")
    conn = sqlite3.connect(str(temp_db))
    idxs_down = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
    conn.close()
    assert "ix_job_active_facets" not in idxs_down

    command.upgrade(cfg, "head")
    command.check(cfg)
