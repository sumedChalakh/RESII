import datetime
import uuid

from fastapi.testclient import TestClient

from api.config import settings
from api.db import SessionLocal
from api.jobs_engine.search import get_search_backend
from api.main import app
from api.models import JobApplicationModel, JobListingModel, UserModel
from api.rate_limiter import limiter
from api.security import generate_csrf_token, hash_password, unsign_session_id


def _make_job(
    *,
    job_id: str,
    title: str,
    company: str = "Phase6 Labs",
    location: str = "Bengaluru, India",
    city: str = "Bengaluru",
    country: str = "India",
    workplace_type: str = "remote",
    employment_type: str = "internship",
    experience_level: str = "internship",
    source_name: str = "smartrecruiters",
    posted_at: str = None,
    provenance=None,
) -> JobListingModel:
    now_iso = posted_at or datetime.datetime.now(datetime.timezone.utc).isoformat()
    return JobListingModel(
        id=job_id,
        external_job_id=f"ext_{job_id}",
        source_name=source_name,
        source_job_url=f"https://example.com/jobs/{job_id}",
        company_name=company,
        company_website="https://example.com",
        job_title=title,
        department="AI",
        description=f"Build {title} systems with Python, LangGraph, and PyTorch.",
        location=location,
        city=city,
        state="Karnataka" if country == "India" else None,
        country=country,
        workplace_type=workplace_type,
        employment_type=employment_type,
        experience_level=experience_level,
        required_skills=["Python", "LangGraph"],
        preferred_skills=["PyTorch"],
        normalized_skills=["Python", "LangGraph", "PyTorch"],
        functions=["AI_ML", "NLP_LLM"],
        industries=["AI_ML"],
        source_provenance=list(provenance or [{"source_name": source_name, "external_job_id": f"ext_{job_id}"}]),
        posted_at=now_iso,
        application_url=f"https://example.com/apply/{job_id}",
        is_active=True,
        verification_status="verified",
        first_seen_at=now_iso,
        last_seen_at=now_iso,
        last_verified_at=now_iso,
        created_at=now_iso,
        updated_at=now_iso,
    )


def _authed_client():
    uid = f"usr_p6_{uuid.uuid4().hex[:6]}"
    email = f"{uid}@test.com"
    with SessionLocal() as db:
        db.add(UserModel(
            id=uid,
            email=email,
            name="Phase6 User",
            role="user",
            created_at="2026-12-01T00:00:00Z",
            entitlements=["job_search"],
            password_hash=hash_password("TestPass123!"),
        ))
        db.commit()
    limiter.reset()
    anon = TestClient(app)
    r = anon.post("/api/auth/login", json={"email": email, "password": "TestPass123!"})
    assert r.status_code == 200
    limiter.reset()
    cookie = r.cookies.get("resii_session")
    sid = unsign_session_id(cookie, settings.SECRET_KEY)
    csrf = generate_csrf_token(sid, settings.SECRET_KEY)
    return TestClient(app, cookies={"resii_session": cookie}), csrf, uid


def test_phase6_feed_multivalue_filters_intent_breakdown_and_exclude_applied():
    sfx = uuid.uuid4().hex[:6]
    j_intern = f"p6_int_{sfx}"
    j_senior = f"p6_sen_{sfx}"
    j_old = f"p6_old_{sfx}"
    old_iso = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=45)).isoformat()

    with SessionLocal() as db:
        get_search_backend(db).ensure_schema(db)
        db.add_all([
            _make_job(
                job_id=j_intern,
                title="Generative AI Intern",
                source_name="smartrecruiters",
                workplace_type="remote",
                experience_level="internship",
                employment_type="internship",
                provenance=[
                    {"source_name": "smartrecruiters", "external_job_id": f"sr_{sfx}"},
                    {"source_name": "arbeitnow", "external_job_id": f"arb_{sfx}"},
                ],
            ),
            _make_job(
                job_id=j_senior,
                title="Senior Generative AI Architect",
                source_name="greenhouse",
                workplace_type="hybrid",
                experience_level="senior",
                employment_type="full_time",
            ),
            _make_job(
                job_id=j_old,
                title="Generative AI Intern",
                source_name="lever",
                workplace_type="remote",
                experience_level="internship",
                employment_type="internship",
                posted_at=old_iso,
            ),
        ])
        db.commit()

    authed, csrf, uid = _authed_client()
    try:
        # 1. Taxonomy catalog consumed by JobsFeedPage
        tax = authed.get("/api/jobs/taxonomy")
        assert tax.status_code == 200
        tax_json = tax.json()
        assert any(f["id"] == "AI_ML" for f in tax_json["functions"])
        assert "relevance" in tax_json["sort_options"]

        # 2. Multi-value GET /api/jobs/feed contract (identical to buildJobFeedQueryParams)
        feed = authed.get(
            "/api/jobs/feed",
            params={
                "query": "Remote Generative AI -Senior",
                "workplace_types": "remote,hybrid",
                "experience_levels": "internship,entry_level",
                "countries": "India",
                "function_ids": "AI_ML,NLP_LLM",
                "sources": "smartrecruiters,greenhouse",
                "posted_within_days": "14",
                "sort_by": "best_match",
                "page": "1",
                "page_size": "10",
            },
        )
        assert feed.status_code == 200
        data = feed.json()
        result_ids = [j["id"] for j in data["jobs"]]
        assert j_intern in result_ids
        assert j_senior not in result_ids
        assert j_old not in result_ids
        assert data["interpreted_intent"] is not None
        assert "Senior" in (data["interpreted_intent"].get("excluded_terms") or [])
        assert data["search_meta"]["retrieval_scope"] == "full_database"

        item = next(j for j in data["jobs"] if j["id"] == j_intern)
        assert "score_breakdown" in item
        assert item["score_breakdown"]["score_type"] == "ranking_relevance"
        assert len({p["source_name"] for p in item["source_provenance"]}) == 2

        # 3. Track job via POST /api/jobs/applications with CSRF, then hide via exclude_applied=true
        trk = authed.post(
            "/api/jobs/applications",
            headers={"X-CSRF-Token": csrf},
            json={
                "job_id": j_intern,
                "title": item["title"],
                "company": item["company"],
                "location": item["location"],
                "stage": "applied",
            },
        )
        assert trk.status_code in (200, 201)

        apps = authed.get("/api/jobs/applications")
        assert apps.status_code == 200
        assert any(a["job_id"] == j_intern for a in apps.json()["applications"])

        feed_hidden = authed.get(
            "/api/jobs/feed",
            params={
                "query": "Generative AI",
                "sources": "smartrecruiters",
                "exclude_applied": "true",
            },
        )
        assert feed_hidden.status_code == 200
        assert all(j["id"] != j_intern for j in feed_hidden.json()["jobs"])

        # 4. Verify search syntax variants (phrase, OR, malformed input) + sorting/pagination + typo fallback + no_resume honesty
        phrase_res = authed.get("/api/jobs/feed", params={"query": '"Generative AI"', "sources": "smartrecruiters,greenhouse"})
        assert phrase_res.status_code == 200
        assert any(j["id"] == j_intern for j in phrase_res.json()["jobs"])

        or_res = authed.get("/api/jobs/feed", params={"query": "Generative OR Quantum", "sources": "smartrecruiters,greenhouse"})
        assert or_res.status_code == 200
        assert any(j["id"] == j_intern for j in or_res.json()["jobs"])

        malformed = authed.get("/api/jobs/feed", params={"query": '"Generative AI (unclosed', "sources": "smartrecruiters,greenhouse"})
        assert malformed.status_code == 200
        assert len(malformed.json()["search_meta"]["parsed_warnings"]) >= 1

        # No-resume user gets no fabricated match percentage or matched_skills
        for job_card in phrase_res.json()["jobs"]:
            assert job_card["match_percentage"] is None
            assert job_card["match_report"]["status"] == "no_resume"
            assert not job_card["match_report"].get("matched_skills")

        # Sorting & pagination (page=1, page_size=1 vs page=2, page_size=1)
        p1 = authed.get("/api/jobs/feed", params={"sources": "smartrecruiters,greenhouse,lever", "sort_by": "newest", "page": 1, "page_size": 1})
        p2 = authed.get("/api/jobs/feed", params={"sources": "smartrecruiters,greenhouse,lever", "sort_by": "newest", "page": 2, "page_size": 1})
        assert p1.status_code == 200 and p2.status_code == 200
        if p1.json()["jobs"] and p2.json()["jobs"]:
            assert p1.json()["jobs"][0]["id"] != p2.json()["jobs"][0]["id"]

        # Location & employment_types filter
        loc_res = authed.get(
            "/api/jobs/feed",
            params={"locations": "Bengaluru", "employment_types": "internship", "sources": "smartrecruiters"},
        )
        assert loc_res.status_code == 200
        assert any(j["id"] == j_intern for j in loc_res.json()["jobs"])
    finally:
        with SessionLocal() as db:
            db.query(JobApplicationModel).filter(JobApplicationModel.user_id == uid).delete(synchronize_session=False)
            db.query(JobListingModel).filter(JobListingModel.id.in_([j_intern, j_senior, j_old])).delete(synchronize_session=False)
            db.query(UserModel).filter(UserModel.id == uid).delete(synchronize_session=False)
            db.commit()
