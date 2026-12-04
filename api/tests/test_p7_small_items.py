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
