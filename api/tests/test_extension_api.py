import pytest
import time
from fastapi.testclient import TestClient
from api.main import app
from api.config import settings
from api.rate_limiter import limiter
from api.security import unsign_session_id, generate_csrf_token

client = TestClient(app)


def _get_paired_extension_token():
    login_res = client.post("/api/auth/demo-login")
    assert login_res.status_code == 200
    sid = unsign_session_id(login_res.cookies.get(settings.COOKIE_NAME), settings.SECRET_KEY)
    csrf = generate_csrf_token(sid, settings.SECRET_KEY)
    consent_res = TestClient(app, cookies=login_res.cookies).put(
        "/api/account/ai-consent",
        json={"consented": True},
        headers={"X-CSRF-Token": csrf},
    )
    assert consent_res.status_code == 200
    code_res = TestClient(app, cookies=login_res.cookies).post(
        "/api/v3/extension/pairing-code",
        headers={"X-CSRF-Token": csrf},
    )
    assert code_res.status_code == 200
    code = code_res.json()["pairing_code"]
    pair_res = client.post("/api/v3/extension/pair", json={"pairing_code": code})
    assert pair_res.status_code == 200
    return pair_res.json()["token"]


def test_extension_pair_and_status():
    # 1. Pair with valid generated code
    login_res = client.post("/api/auth/demo-login")
    assert login_res.status_code == 200
    sid = unsign_session_id(login_res.cookies.get(settings.COOKIE_NAME), settings.SECRET_KEY)
    csrf = generate_csrf_token(sid, settings.SECRET_KEY)
    code_res = TestClient(app, cookies=login_res.cookies).post(
        "/api/v3/extension/pairing-code",
        headers={"X-CSRF-Token": csrf},
    )
    code = code_res.json()["pairing_code"]

    pair_res = client.post("/api/v3/extension/pair", json={"pairing_code": code})
    assert pair_res.status_code == 200, pair_res.text
    data = pair_res.json()
    assert data["status"] == "paired"
    assert "token" in data
    token = data["token"]
    assert data["user"]["email"] == "demo@resii.com"

    # 2. Status with Bearer token
    status_res = client.get(
        "/api/v3/extension/status",
        headers={"Authorization": f"Bearer {token}"}
    )
    assert status_res.status_code == 200, status_res.text
    status_data = status_res.json()
    assert status_data["status"] == "connected"
    assert status_data["user"]["id"] == "usr_demo_101"

    # 3. Status with invalid token
    bad_res = client.get(
        "/api/v3/extension/status",
        headers={"Authorization": "Bearer bad_invalid_token"}
    )
    assert bad_res.status_code == 401


def test_single_use_pairing_code_lifecycle():
    # 1. Log in to get web session
    login_res = client.post("/api/auth/demo-login")
    assert login_res.status_code == 200, login_res.text
    cookies = login_res.cookies
    sid = unsign_session_id(cookies.get(settings.COOKIE_NAME), settings.SECRET_KEY)
    csrf = generate_csrf_token(sid, settings.SECRET_KEY)

    # 2. Generate cryptographically random Crockford Base32 pairing code
    code_res = TestClient(app, cookies=cookies).post(
        "/api/v3/extension/pairing-code",
        headers={"X-CSRF-Token": csrf},
    )
    assert code_res.status_code == 200, code_res.text
    code_data = code_res.json()
    assert "pairing_code" in code_data
    code = code_data["pairing_code"]
    assert code.startswith("RESII-")
    assert len(code) == len("RESII-") + settings.extension.EXTENSION_PAIRING_CODE_LENGTH
    assert code_data["ttl_seconds"] == 300

    # 3. Pair extension using the single-use code
    pair_res = client.post("/api/v3/extension/pair", json={"pairing_code": code})
    assert pair_res.status_code == 200, pair_res.text
    pair_data = pair_res.json()
    assert pair_data["status"] == "paired"
    assert "token" in pair_data

    # 4. Attempt to RE-USE the exact same code -> MUST BE REJECTED (Single-use guarantee)
    reuse_res = client.post("/api/v3/extension/pair", json={"pairing_code": code})
    assert reuse_res.status_code == 401, "Single-use code reuse was not rejected!"


def test_production_demo_lockout():
    res = client.post("/api/v3/extension/pair", json={"pairing_code": "demo"})
    assert res.status_code == 401, "Demo pairing code was not rejected!"


def test_pairing_rate_limiting():
    # Clear IP rate limit history for clean test
    limiter.reset()

    # Issue 10 attempts (allowed threshold is 10 per 60s)
    for i in range(10):
        client.post("/api/v3/extension/pair", json={"pairing_code": f"BAD{i:03d}"})

    # The 11th attempt must trigger 429 Too Many Requests
    limited_res = client.post("/api/v3/extension/pair", json={"pairing_code": "BAD999"})
    assert limited_res.status_code == 429
    assert "Too many pairing attempts" in limited_res.json()["detail"]

    # Clear for subsequent tests
    limiter.reset()


def test_extension_candidate_profile_unfabricated():
    token = _get_paired_extension_token()

    res = client.get(
        "/api/v3/extension/candidate-profile",
        headers={"Authorization": f"Bearer {token}"}
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert "profile" in data
    assert "facts" in data
    assert "resumes" in data
    assert data["profile"]["email"] == "demo@resii.com"
    assert isinstance(data["resumes"], list)


def test_extension_generate_answers_and_demographic_safeguards():
    token = _get_paired_extension_token()

    req_data = {
        "job_title": "Senior Platform Engineer",
        "company": "Acme Corp",
        "questions": [
            "Will you now or in the future require visa sponsorship?",
            "How many years of experience do you have with distributed systems?",
            "What is your gender or ethnicity?",
            "What is your notice period?"
        ]
    }

    res = client.post(
        "/api/v3/extension/generate-answers",
        json=req_data,
        headers={"Authorization": f"Bearer {token}"}
    )
    assert res.status_code == 200, res.text
    data = res.json()
    answers = data["answers"]
    assert len(answers) == 4

    # Question 1: Sponsorship
    q1 = answers[0]
    assert "sponsorship" in q1["provenance"]
    assert q1["confidence"] > 0.9
    assert q1["requires_user_input"] is False

    # Question 2: Years
    q2 = answers[1]
    assert "years_of_experience" in q2["provenance"]
    assert q2["requires_user_input"] is False

    # Question 3: Sensitive demographic -> MUST REQUIRE USER INPUT AND NEVER AUTOFILL
    q3 = answers[2]
    assert q3["provenance"] == "sensitive_demographic"
    assert q3["requires_user_input"] is True
    assert q3["answer"] == ""
    assert q3["confidence"] == 0.0

    # Question 4: Notice period
    q4 = answers[3]
    assert "notice_period" in q4["provenance"]
    assert q4["requires_user_input"] is False


def test_extension_track_application_lifecycle():
    token = _get_paired_extension_token()
    test_comp = f"Cloudflare-{int(time.time())}"

    # 1. Track as DRAFT (Autofilled but not submitted)
    draft_req = {
        "title": "Senior Staff Architect",
        "company": test_comp,
        "location": "Remote",
        "job_url": "https://cloudflare.com/careers/arch-101",
        "resume_id": "res_demo_primary",
        "form_provider": "Greenhouse",
        "stage": "draft",
        "notes": "Autofilled via extension, awaiting candidate final review."
    }

    res_draft = client.post(
        "/api/v3/extension/track-application",
        json=draft_req,
        headers={"Authorization": f"Bearer {token}"}
    )
    assert res_draft.status_code == 200, res_draft.text
    data_draft = res_draft.json()
    assert data_draft["stage"] == "draft", "Autofill without submission must be recorded as draft!"
    assert data_draft["applied_date"] is None

    # 2. Track as APPLIED (Candidate explicitly confirmed manual submission)
    applied_req = {
        "title": "Senior Staff Architect",
        "company": test_comp,
        "location": "Remote",
        "job_url": "https://cloudflare.com/careers/arch-101",
        "resume_id": "res_demo_primary",
        "form_provider": "Greenhouse",
        "stage": "applied",
        "notes": "Candidate manually clicked submit on company website."
    }

    res_applied = client.post(
        "/api/v3/extension/track-application",
        json=applied_req,
        headers={"Authorization": f"Bearer {token}"}
    )
    assert res_applied.status_code == 200, res_applied.text
    data_applied = res_applied.json()
    assert data_applied["stage"] == "applied"
    assert data_applied["applied_date"] is not None


def test_extension_token_rotation_and_revocation():
    client.cookies.clear()
    # 1. Pair extension to obtain initial token
    token1 = _get_paired_extension_token()

    # Verify token1 works
    s1 = client.get("/api/v3/extension/status", headers={"Authorization": f"Bearer {token1}"})
    assert s1.status_code == 200

    # 2. Rotate token
    rot_res = client.post("/api/v3/extension/rotate-token", headers={"Authorization": f"Bearer {token1}"})
    assert rot_res.status_code == 200, rot_res.text
    rot_data = rot_res.json()
    assert rot_data["status"] == "rotated"
    token2 = rot_data["token"]
    assert token2 != token1

    # 3. Old token1 MUST now be rejected with 401
    s_old = client.get("/api/v3/extension/status", headers={"Authorization": f"Bearer {token1}"})
    assert s_old.status_code == 401, "Revoked token after rotation was not rejected!"

    # 4. New token2 MUST succeed
    s_new = client.get("/api/v3/extension/status", headers={"Authorization": f"Bearer {token2}"})
    assert s_new.status_code == 200

    # 5. Disconnect using token2
    disc_res = client.post("/api/v3/extension/disconnect", headers={"Authorization": f"Bearer {token2}"})
    assert disc_res.status_code == 200
    assert disc_res.json()["status"] == "disconnected"

    # 6. Disconnected token2 MUST now be rejected with 401
    s_disc = client.get("/api/v3/extension/status", headers={"Authorization": f"Bearer {token2}"})
    assert s_disc.status_code == 401, "Revoked token after disconnect was not rejected!"


def test_extension_real_tailoring_and_match():
    token = _get_paired_extension_token()

    jd = """
    We are looking for an AI Engineer - Quality Systems.
    Responsibilities:
    - Build evaluation pipelines for LLM agents and benchmarking response fidelity.
    - Implement RAG architectures using LangGraph and Python.
    - Evaluate model drift, latency, and explainability with SHAP.
    Requirements:
    - 3+ years experience with Python, PySpark, AWS, and LLM benchmarking.
    """

    # 1. Real resume tailoring via extension endpoint
    tailor_res = client.post(
        "/api/v3/extension/tailor",
        json={
            "resume_id": "primary",
            "job_description": jd,
            "job_title": "AI Engineer - Quality system",
            "company_name": "Bristol-Myers Squibb"
        },
        headers={"Authorization": f"Bearer {token}"}
    )
    assert tailor_res.status_code == 200, tailor_res.text
    tailor_data = tailor_res.json()
    assert "review_id" in tailor_data
    assert "suggestions" in tailor_data
    assert len(tailor_data["suggestions"]) > 0

    # 2. Real match evaluation via extension endpoint
    match_res = client.post(
        "/api/v3/extension/match",
        json={
            "resume_id": "primary",
            "job_description": jd
        },
        headers={"Authorization": f"Bearer {token}"}
    )
    assert match_res.status_code == 200, match_res.text
    match_data = match_res.json()
    assert "overall_score" in match_data
    assert isinstance(match_data["overall_score"], (int, float))


def test_extension_facts_save_recall_and_skip_sensitive():
    login_res = client.post("/api/auth/demo-login")
    assert login_res.status_code == 200
    sid = unsign_session_id(login_res.cookies.get(settings.COOKIE_NAME), settings.SECRET_KEY)
    csrf = generate_csrf_token(sid, settings.SECRET_KEY)
    authed = TestClient(app, cookies=login_res.cookies)
    authed.put("/api/account/ai-consent", json={"consented": True}, headers={"X-CSRF-Token": csrf})
    code_res = authed.post("/api/v3/extension/pairing-code", headers={"X-CSRF-Token": csrf})
    token = client.post("/api/v3/extension/pair", json={"pairing_code": code_res.json()["pairing_code"]}).json()["token"]

    save_res = client.post(
        "/api/v3/extension/facts",
        json={
            "facts": {"preferred_city": "Pune"},
            "qa_pairs": [
                {"question": "Preferred work location", "answer": "Remote or Nagpur"},
                {"question": "What is your SSN?", "answer": "123-45-6789"},
                {"question": "Account password", "answer": "supersecret"},
            ],
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert save_res.status_code == 200, save_res.text
    body = save_res.json()
    assert body["saved_count"] == 2
    custom_answers = body["facts"]["custom_answers"]
    assert "preferred work location" in custom_answers
    assert custom_answers["preferred work location"]["answer"] == "Remote or Nagpur"
    assert all("ssn" not in k and "password" not in k for k in custom_answers)

    gen_res = client.post(
        "/api/v3/extension/generate-answers",
        json={
            "job_title": "ML Engineer",
            "company": "Acme",
            "questions": ["Preferred work location"],
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert gen_res.status_code == 200, gen_res.text
    ans = gen_res.json()["answers"][0]
    assert ans["answer"] == "Remote or Nagpur"
    assert ans["provenance"] == "learned_fact"
    assert ans["requires_user_input"] is False

    del_res = authed.delete(
        "/api/auto-apply/facts/custom/preferred%20work%20location",
        headers={"X-CSRF-Token": csrf},
    )
    assert del_res.status_code == 200, del_res.text
    assert "preferred work location" not in (del_res.json()["facts"].get("custom_answers") or {})


def test_extension_generate_answers_ai_consent_and_llm(monkeypatch):
    login_res = client.post("/api/auth/demo-login")
    assert login_res.status_code == 200
    sid = unsign_session_id(login_res.cookies.get(settings.COOKIE_NAME), settings.SECRET_KEY)
    csrf = generate_csrf_token(sid, settings.SECRET_KEY)
    authed = TestClient(app, cookies=login_res.cookies)
    code_res = authed.post("/api/v3/extension/pairing-code", headers={"X-CSRF-Token": csrf})
    token = client.post("/api/v3/extension/pair", json={"pairing_code": code_res.json()["pairing_code"]}).json()["token"]

    # 1. Without AI consent -> returns ai_consent_required with empty answer (no fabricated default)
    authed.put("/api/account/ai-consent", json={"consented": False}, headers={"X-CSRF-Token": csrf})
    no_consent_res = client.post(
        "/api/v3/extension/generate-answers",
        json={
            "job_title": "ML Engineer",
            "company": "Acme",
            "questions": ["Why do you want to join Acme?"],
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert no_consent_res.status_code == 200, no_consent_res.text
    a1 = no_consent_res.json()["answers"][0]
    assert a1["provenance"] == "ai_consent_required"
    assert a1["requires_user_input"] is True
    assert a1["answer"] == ""

    # 2. With AI consent + mocked LLM provider -> returns ai_grounded answer
    authed.put("/api/account/ai-consent", json={"consented": True}, headers={"X-CSRF-Token": csrf})

    class _FakeLLM:
        name = "fake_llm"
        model = "fake-model"

        def generate(self, prompt: str, system_prompt: str = None, **kwargs) -> str:
            return "I have built production ML pipelines matching Acme's stack."

    monkeypatch.setattr("api.ai.providers.factory.get_provider", lambda cfg: _FakeLLM())

    ai_res = client.post(
        "/api/v3/extension/generate-answers",
        json={
            "job_title": "ML Engineer",
            "company": "Acme",
            "questions": ["Why do you want to join Acme?"],
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert ai_res.status_code == 200, ai_res.text
    a2 = ai_res.json()["answers"][0]
    assert a2["provenance"].startswith("ai_grounded:")
    assert "production ML pipelines" in a2["answer"]
    assert a2["requires_user_input"] is False


def test_extension_generate_answers_openrouter_model_fallback(monkeypatch):
    from api.ai.providers.base import ModelNotFoundError

    login_res = client.post("/api/auth/demo-login")
    assert login_res.status_code == 200
    sid = unsign_session_id(login_res.cookies.get(settings.COOKIE_NAME), settings.SECRET_KEY)
    csrf = generate_csrf_token(sid, settings.SECRET_KEY)
    authed = TestClient(app, cookies=login_res.cookies)
    authed.put("/api/account/ai-consent", json={"consented": True}, headers={"X-CSRF-Token": csrf})
    code_res = authed.post("/api/v3/extension/pairing-code", headers={"X-CSRF-Token": csrf})
    token = client.post("/api/v3/extension/pair", json={"pairing_code": code_res.json()["pairing_code"]}).json()["token"]

    class _FallbackOpenRouter:
        name = "openrouter"
        model = "deepseek/deepseek-r1:free"

        def generate(self, prompt: str, system_prompt: str = None, **kwargs) -> str:
            if self.model != settings.OPENROUTER_MODEL:
                raise ModelNotFoundError(f"Requested model '{self.model}' not found on OpenRouter.")
            return "Built automated RAG pipelines in Python."

    monkeypatch.setattr("api.ai.providers.factory.get_provider", lambda cfg: _FallbackOpenRouter())

    res = client.post(
        "/api/v3/extension/generate-answers",
        json={
            "job_title": "AI Engineer",
            "company": "Acme",
            "questions": ["Tell us about a time you used AI to solve a problem."],
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 200, res.text
    ans = res.json()["answers"][0]
    assert ans["provenance"] == "ai_grounded:openrouter"
    assert "RAG pipelines" in ans["answer"]
    assert ans["requires_user_input"] is False


