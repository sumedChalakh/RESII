"""
Regression tests ensuring fabricated scores, arbitrary boosts, fake competitors,
and mock job fallbacks are completely eliminated (Step 4).
"""

import uuid
from fastapi.testclient import TestClient
from api.main import app
from api.db import SessionLocal
from api.models import ResumeModel, JobListingModel, UserModel
from api.security import sign_session_id, generate_csrf_token, hash_password
from api.config import settings
from api.database import active_sessions
from api.layout_engine import compute_ats_score
from api.ai.schemas import CandidateEvidenceLedger, JobDescriptionAnalysis
from api.ai.tailor_engine import generate_tailoring_plan
from api.llm_service import llm_service
import time

client = TestClient(app)


def _auth_headers(user_id: str, email: str):
    with SessionLocal() as db:
        if not db.query(UserModel).filter(UserModel.id == user_id).first():
            db.add(UserModel(
                id=user_id,
                email=email,
                name="Honest Tester",
                role="user",
                password_hash=hash_password("TestPass123!"),
                created_at="2026-12-03T00:00:00Z",
                entitlements=["free", "ats_check", "resume_edit", "tailor"]
            ))
            db.commit()

    sess_id = f"sess_nf_{user_id}_{int(time.time() * 1000)}"
    active_sessions[sess_id] = {
        "user": {
            "id": user_id,
            "email": email,
            "name": "Honest Tester",
            "role": "user",
            "entitlements": ["free", "ats_check", "resume_edit", "tailor"],
        },
        "created_at": time.time(),
        "last_active": time.time(),
    }
    cookie = sign_session_id(sess_id, settings.SECRET_KEY)
    csrf = generate_csrf_token(sess_id, settings.SECRET_KEY)
    return {"Cookie": f"{settings.COOKIE_NAME}={cookie}", "X-CSRF-Token": csrf}


def test_dashboard_overview_allows_low_unboosted_ats_score():
    """Verify primary resume with weak AST does NOT get clamped up to 70."""
    uid = f"usr_low_ats_{uuid.uuid4().hex[:6]}"
    headers = _auth_headers(uid, f"{uid}@example.com")
    weak_doc = {
        "header": {"name": "Weak Candidate"},
        "sections": [{"type": "experience", "title": "Experience", "blocks": [{"lines": [{"text": "Responsible for stuff."}]}]}],
    }
    expected_score = compute_ats_score(weak_doc)
    assert expected_score < 70

    with SessionLocal() as db:
        db.add(ResumeModel(
            id=f"rez_{uuid.uuid4().hex[:8]}",
            user_id=uid,
            title="Weak Resume",
            is_primary=True,
            ats_score=expected_score,
            document=weak_doc,
            created_at="2026-12-03T00:00:00Z",
            updated_at="2026-12-03T00:00:00Z",
        ))
        db.commit()

    res = client.get("/api/v3/resumes/dashboard-overview", headers=headers)
    assert res.status_code == 200
    primary = res.json()["primary_resume"]
    assert primary["ats_score"] == expected_score
    assert primary["ats_score"] < 70


def test_tailor_engine_match_rate_zero_boost_when_unmatched():
    """Verify generate_tailoring_plan returns exact 0% match rate when no skills overlap."""
    ledger = CandidateEvidenceLedger(user_id="u1", candidate_name="Test Candidate", skills=["Cooking", "Baking"], claims=[])
    analysis = JobDescriptionAnalysis(
        job_title="Staff Kubernetes Architect",
        company="CloudCorp",
        required_skills=["Kubernetes", "Terraform", "Go"],
        preferred_skills=[],
        important_keywords=["Kubernetes", "Terraform", "Go"],
        technology_stack=["Kubernetes", "Go"],
    )
    plan = generate_tailoring_plan("rez_1", {"sections": []}, ledger, analysis)
    assert plan.match_rate == 0


def test_llm_service_scores_via_ast_not_canned_80():
    """Verify llm_service.score_ats_document reflects weak vs strong resume honestly."""
    weak = llm_service.score_ats_document("Responsible for tasks and helped with work.")
    assert weak["ats_score"] < 70


def test_public_checks_empty_and_missing():
    """Verify empty text returns 0 score/empty findings and unknown ID returns 404."""
    r_empty = client.post("/public/checks", json={"filename": "empty.pdf"})
    assert r_empty.status_code == 200
    data = r_empty.json()
    assert data["ats_score"] == 0
    assert data["findings"] == []
    assert data["suggested_rewrites"] == []

    r_missing = client.get("/public/checks/chk_nonexistent_id")
    assert r_missing.status_code == 404


def test_season_elsewhere_no_synthetic_competitors():
    """Verify unauthenticated leaderboard is empty and authenticated has only current user."""
    r_unauth = client.get("/api/season/elsewhere")
    assert r_unauth.status_code == 200
    assert r_unauth.json()["leaderboard"] == []
    assert r_unauth.json()["total_participants"] == 0

    uid = f"usr_season_{uuid.uuid4().hex[:6]}"
    headers = _auth_headers(uid, f"{uid}@example.com")
    r_auth = client.get("/api/season/elsewhere", headers=headers)
    assert r_auth.status_code == 200
    lb = r_auth.json()["leaderboard"]
    assert len(lb) == 1
    assert lb[0]["is_current_user"] is True
    assert lb[0]["xp"] == 0


def test_jobs_feed_returns_empty_list_when_db_empty():
    """Verify GET /api/jobs/feed returns [] with HTTP 200 when no active jobs exist in DB."""
    with SessionLocal() as db:
        saved = db.query(JobListingModel).all()
        db.query(JobListingModel).update({"is_active": False})
        db.commit()

    try:
        res = client.get("/api/jobs/feed")
        assert res.status_code == 200
        body = res.json()
        assert body["jobs"] == []
        assert body["total"] == 0
    finally:
        with SessionLocal() as db:
            db.query(JobListingModel).update({"is_active": True})
            db.commit()
