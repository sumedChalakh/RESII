"""
Regression tests proving every named rate-limit policy is enforced dynamically
from api.config.settings.rate_limits, and verifying authentication + rate-limiting
on /api/billing/code as well as Stripe webhook signature enforcement.
"""

from fastapi.testclient import TestClient
from api.main import app
from api.config import settings
from api.rate_limiter import limiter

client = TestClient(app)


def _register_and_get_client(email: str, password: str = "StrongPass123!"):
    limiter.reset()
    c = TestClient(app)
    csrf_res = c.get("/api/auth/csrf-token")
    csrf = csrf_res.json()["csrf_token"]
    res = c.post(
        "/api/auth/register",
        json={"email": email, "password": password, "name": "Rate Tester"},
        headers={"x-csrf-token": csrf},
    )
    assert res.status_code == 201
    session_csrf = res.cookies.get(settings.CSRF_COOKIE_NAME) or csrf
    return c, session_csrf


def test_login_rate_limit_from_settings():
    limiter.reset()
    c = TestClient(app)
    orig = settings.rate_limits.RATE_LIMIT_LOGIN
    try:
        settings.rate_limits.RATE_LIMIT_LOGIN = "3/60s"
        for _ in range(3):
            r = c.post("/api/auth/login", json={"email": "nobody_rl@example.com", "password": "badpassword1"})
            assert r.status_code == 401
        blocked = c.post("/api/auth/login", json={"email": "nobody_rl@example.com", "password": "badpassword1"})
        assert blocked.status_code == 429
    finally:
        settings.rate_limits.RATE_LIMIT_LOGIN = orig
        limiter.reset()


def test_register_rate_limit_from_settings():
    limiter.reset()
    c = TestClient(app)
    orig = settings.rate_limits.RATE_LIMIT_REGISTER
    try:
        settings.rate_limits.RATE_LIMIT_REGISTER = "2/60s"
        for i in range(2):
            r = c.post("/api/auth/register", json={"email": f"rl_reg_{i}@example.com", "password": "StrongPass123!", "name": "RL"})
            assert r.status_code == 201
        blocked = c.post("/api/auth/register", json={"email": "rl_reg_2@example.com", "password": "StrongPass123!", "name": "RL"})
        assert blocked.status_code == 429
    finally:
        settings.rate_limits.RATE_LIMIT_REGISTER = orig
        limiter.reset()


def test_demo_login_rate_limit_from_settings():
    limiter.reset()
    c = TestClient(app)
    orig_limit = settings.rate_limits.RATE_LIMIT_DEMO_LOGIN
    orig_env = settings.ENVIRONMENT
    orig_demo = settings.RESII_DEMO_MODE
    try:
        settings.ENVIRONMENT = "development"
        settings.RESII_DEMO_MODE = True
        settings.rate_limits.RATE_LIMIT_DEMO_LOGIN = "2/60s"
        for _ in range(2):
            r = c.post("/api/auth/demo-login")
            assert r.status_code == 200
        blocked = c.post("/api/auth/demo-login")
        assert blocked.status_code == 429
    finally:
        settings.rate_limits.RATE_LIMIT_DEMO_LOGIN = orig_limit
        settings.ENVIRONMENT = orig_env
        settings.RESII_DEMO_MODE = orig_demo
        limiter.reset()


def test_public_checks_rate_limit_from_settings():
    limiter.reset()
    c = TestClient(app)
    orig = settings.rate_limits.RATE_LIMIT_PUBLIC_CHECKS
    try:
        settings.rate_limits.RATE_LIMIT_PUBLIC_CHECKS = "2/60s"
        for _ in range(2):
            r = c.post("/public/checks", json={"filename": "cv.pdf", "text": ""})
            assert r.status_code == 200
        blocked = c.post("/public/checks", json={"filename": "cv.pdf", "text": ""})
        assert blocked.status_code == 429
    finally:
        settings.rate_limits.RATE_LIMIT_PUBLIC_CHECKS = orig
        limiter.reset()


def test_extension_pair_email_and_ip_limits_from_settings():
    limiter.reset()
    c = TestClient(app)
    orig_email = settings.rate_limits.RATE_LIMIT_EXT_PAIR_EMAIL
    orig_ip = settings.rate_limits.RATE_LIMIT_EXT_PAIR_IP
    try:
        settings.rate_limits.RATE_LIMIT_EXT_PAIR_EMAIL = "2/60s"
        settings.rate_limits.RATE_LIMIT_EXT_PAIR_IP = "10/60s"
        for _ in range(2):
            r = c.post("/api/v3/extension/pair", json={"email": "victim@example.com", "password": "wrong"})
            assert r.status_code == 401
        blocked_email = c.post("/api/v3/extension/pair", json={"email": "victim@example.com", "password": "wrong"})
        assert blocked_email.status_code == 429

        limiter.reset()
        settings.rate_limits.RATE_LIMIT_EXT_PAIR_EMAIL = "20/60s"
        settings.rate_limits.RATE_LIMIT_EXT_PAIR_IP = "2/60s"
        for i in range(2):
            r = c.post("/api/v3/extension/pair", json={"pairing_code": f"BAD-{i}"})
            assert r.status_code == 401
        blocked_ip = c.post("/api/v3/extension/pair", json={"pairing_code": "BAD-2"})
        assert blocked_ip.status_code == 429
    finally:
        settings.rate_limits.RATE_LIMIT_EXT_PAIR_EMAIL = orig_email
        settings.rate_limits.RATE_LIMIT_EXT_PAIR_IP = orig_ip
        limiter.reset()


def test_billing_promo_code_auth_rate_limit_and_no_fake_codes():
    limiter.reset()
    unauth_client = TestClient(app)
    # Unauthenticated request must fail with 401
    unauth = unauth_client.post("/api/billing/code", json={"code": "LAUNCH50"})
    assert unauth.status_code == 401

    auth_client, csrf = _register_and_get_client("billing_tester@example.com")
    orig = settings.rate_limits.RATE_LIMIT_BILLING_PROMO
    try:
        settings.rate_limits.RATE_LIMIT_BILLING_PROMO = "2/60s"
        for fake_code in ("LAUNCH50", "RESIIFREE"):
            res = auth_client.post(
                "/api/billing/code",
                json={"code": fake_code},
                headers={"x-csrf-token": csrf},
            )
            assert res.status_code in (400, 503)
        blocked = auth_client.post(
            "/api/billing/code",
            json={"code": "CAREER2026"},
            headers={"x-csrf-token": csrf},
        )
        assert blocked.status_code == 429
    finally:
        settings.rate_limits.RATE_LIMIT_BILLING_PROMO = orig
        limiter.reset()


def test_billing_webhook_rejects_unconfigured_or_bad_signature():
    c = TestClient(app)
    resp = c.post("/api/billing/webhook", content=b"{}", headers={"Stripe-Signature": "t=1,v1=bad"})
    assert resp.status_code in (400, 503)
