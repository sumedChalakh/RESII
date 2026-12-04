"""
Regression tests for P7 small-items verification and remediation (Items A-I).
"""

from unittest.mock import patch
from fastapi.testclient import TestClient
from api.main import app


def test_health_unhealthy_storage_returns_503_json():
    """Item H: unhealthy storage must return 503 JSON payload cleanly, never NameError 500."""
    with TestClient(app) as client:
        with patch("os.path.isdir", return_value=False):
            resp = client.get("/api/health")
    assert resp.status_code == 503
    data = resp.json()
    assert data["status"] == "degraded"
    assert data["checks"]["storage"] == "unwritable"


def test_health_unhealthy_db_returns_503_json():
    """Item H: unreachable DB must return 503 JSON payload cleanly."""
    with TestClient(app) as client:
        with patch("api.db.SessionLocal", side_effect=RuntimeError("db down")):
            resp = client.get("/api/health")
    assert resp.status_code == 503
    data = resp.json()
    assert data["status"] == "degraded"
    assert data["checks"]["database"] == "unreachable"


def test_constant_time_bytes_compare_digest_on_secrets():
    """Item A: verify CSRF, session signing, and OAuth state use hmac.compare_digest on bytes."""
    import hmac
    from api import security, google_auth
    from api.config import settings

    calls = []
    real_compare = hmac.compare_digest

    def spy_compare(a, b):
        calls.append((type(a), type(b)))
        return real_compare(a, b)

    with patch("api.security.hmac.compare_digest", side_effect=spy_compare), \
         patch("api.google_auth.hmac.compare_digest", side_effect=spy_compare):
        signed = security.sign_session_id("sess_abc", settings.SECRET_KEY)
        assert security.unsign_session_id(signed, settings.SECRET_KEY) == "sess_abc"
        tok = security.generate_csrf_token("sess_abc", settings.SECRET_KEY)
        assert security.verify_csrf_token(tok, "sess_abc", settings.SECRET_KEY) is True
        # Non-ASCII tokens must not crash hmac.compare_digest with TypeError
        assert security.verify_csrf_token("tökën_ünïcödé", "sess_abc", settings.SECRET_KEY) is False

        signed_state = security.sign_session_id("state_xyz", settings.SECRET_KEY)
        res = google_auth._verify_and_consume_state("state_xyz", cookie_state=signed_state)
        assert res is not None

    assert len(calls) >= 4
    assert all(a is bytes and b is bytes for a, b in calls)

