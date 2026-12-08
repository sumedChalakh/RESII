"""
Tests for GET /api/config/public, tightened extension MV3 manifest & build,
and docker-compose secret hygiene (Step 6 / Amendment 5).
"""

import json
import os
import subprocess
from fastapi.testclient import TestClient
from api.main import app
from api.config import settings

client = TestClient(app)
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def test_public_config_endpoint_exposes_only_safe_metadata():
    res = client.get("/api/config/public")
    assert res.status_code == 200
    data = res.json()

    assert data["app_name"] == settings.branding.APP_NAME
    assert data["brand_domain"] == settings.branding.BRAND_DOMAIN
    assert data["support_email"] == settings.branding.SUPPORT_EMAIL
    assert data["session_cookie_name"] == settings.security.SESSION_COOKIE_NAME
    assert data["csrf_cookie_name"] == settings.security.CSRF_COOKIE_NAME
    assert "plans" in data["billing"]

    serialized = json.dumps(data)
    if settings.SECRET_KEY:
        assert settings.SECRET_KEY not in serialized
    for forbidden in ("secret_key", "encryption_key", "stripe_secret", "webhook_secret", "api_key"):
        assert forbidden not in serialized.lower()


def test_extension_manifest_and_ats_hosts_invariants():
    manifest_path = os.path.join(REPO_ROOT, "extension", "manifest.json")
    ats_hosts_path = os.path.join(REPO_ROOT, "extension", "ats_hosts.json")

    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)
    with open(ats_hosts_path, "r", encoding="utf-8") as f:
        ats_hosts = json.load(f)

    assert "https://*/*" not in manifest.get("host_permissions", [])
    assert "https://*/*" in manifest.get("optional_host_permissions", [])

    cs_matches = manifest["content_scripts"][0]["matches"]
    assert "https://*/*" not in cs_matches
    assert "http://localhost/*" not in cs_matches
    assert "http://127.0.0.1/*" not in cs_matches
    assert cs_matches == ats_hosts["ats_matches"]


def test_extension_production_build_excludes_localhost(tmp_path):
    ext_dir = os.path.join(REPO_ROOT, "extension")
    out_dir = str(tmp_path / "ext_dist_pub")
    env = os.environ.copy()
    env["NODE_ENV"] = "production"
    env["API_BASE_URL"] = "https://api.example.com"
    env["FRONTEND_URL"] = "https://app.example.com"
    env["EXTENSION_DIST_DIR"] = out_dir

    proc = subprocess.run(
        ["node", "scripts/build.js"],
        cwd=ext_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr

    dist_manifest_path = os.path.join(out_dir, "manifest.json")
    with open(dist_manifest_path, "r", encoding="utf-8") as f:
        dist_manifest = json.load(f)

    assert dist_manifest["host_permissions"] == ["https://api.example.com/*"]
    assert dist_manifest["optional_host_permissions"] == ["https://*/*"]
    serialized = json.dumps(dist_manifest)
    assert "localhost" not in serialized
    assert "127.0.0.1" not in serialized
    assert "file:///" not in serialized


def test_docker_compose_uses_env_interpolation():
    compose_path = os.path.join(REPO_ROOT, "infra", "docker-compose.yml")
    with open(compose_path, "r", encoding="utf-8") as f:
        content = f.read()

    assert "postgres:postgres" not in content
    assert "POSTGRES_PASSWORD=postgres" not in content
    assert "${POSTGRES_PASSWORD" in content
    assert "${SECRET_KEY" in content
