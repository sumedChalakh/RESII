import hashlib
import json
import os
import subprocess
import tempfile
import time
import uuid
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from api.config import settings
from api.constants import EXTENSION_CSRF_EXEMPT_PATHS
from api.db import SessionLocal
from api.main import app
from api.models import ExtensionPairingCodeModel, ExtensionTokenModel
from api.rate_limiter import limiter
from api.security import generate_csrf_token, unsign_session_id

client = TestClient(app)


def _register_verified_user():
    limiter.reset()
    tag = uuid.uuid4().hex[:8]
    email = f"extp5_{tag}@example.com"
    pw = f"StrongExt!{tag}"
    reg_c = TestClient(app)
    res = reg_c.post("/api/auth/register", json={"email": email, "password": pw, "name": f"Ext {tag}"})
    assert res.status_code in (200, 201), res.text
    cookies = res.cookies
    sid = unsign_session_id(cookies.get(settings.COOKIE_NAME), settings.SECRET_KEY)
    csrf = {"X-CSRF-Token": generate_csrf_token(sid, settings.SECRET_KEY)}
    user_id = res.json()["user"]["id"]

    # Grant AI consent & mark email verified for full extension tests
    authed = TestClient(app, cookies=cookies)
    assert authed.put("/api/account/ai-consent", json={"consented": True}, headers=csrf).status_code == 200
    return user_id, email, pw, cookies, csrf


@pytest.fixture(autouse=True)
def clean_rate_limiter():
    limiter.reset()
    yield
    limiter.reset()


def test_extension_token_expiry_throttled_last_used_refresh_grace_and_device_revoke():
    user_id, email, pw, cookies, csrf = _register_verified_user()
    authed = TestClient(app, cookies=cookies)

    # 1. Pair with explicit User-Agent to verify device_label capture
    pc_res = authed.post("/api/v3/extension/pairing-code", headers=csrf)
    assert pc_res.status_code == 200, pc_res.text
    raw_code = pc_res.json()["pairing_code"]

    # Crockford Base32 verification (no I, L, O, U)
    body = raw_code.replace("RESII-", "")
    assert len(body) == settings.extension.EXTENSION_PAIRING_CODE_LENGTH
    assert all(ch in settings.extension.EXTENSION_PAIRING_CODE_ALPHABET for ch in body)

    pair_res = client.post(
        "/api/v3/extension/pair",
        json={"pairing_code": raw_code},
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/126.0"},
    )
    assert pair_res.status_code == 200, pair_res.text
    tok1 = pair_res.json()["token"]

    # 2. Verify token hash stored + device_label populated + last_used_at throttled
    tok1_hash = hashlib.sha256(tok1.encode("utf-8")).hexdigest()
    with SessionLocal() as db:
        row = db.query(ExtensionTokenModel).filter(ExtensionTokenModel.token_hash == tok1_hash).first()
        assert row is not None
        assert row.device_label and "Chrome" in row.device_label
        initial_last_used = row.last_used_at

    # Within throttle window, last_used_at does not churn DB
    with patch.object(settings.extension, "EXTENSION_LAST_USED_THROTTLE_SECONDS", 300):
        assert client.get("/api/v3/extension/status", headers={"Authorization": f"Bearer {tok1}"}).status_code == 200
        with SessionLocal() as db:
            row = db.query(ExtensionTokenModel).filter(ExtensionTokenModel.token_hash == tok1_hash).first()
            assert row.last_used_at == initial_last_used

    # 3. Token refresh issues tok2 and enforces short grace period on tok1
    with patch.object(settings.extension, "EXTENSION_TOKEN_REFRESH_GRACE_SECONDS", 5):
        ref_res = client.post("/api/v3/extension/token/refresh", headers={"Authorization": f"Bearer {tok1}"})
        assert ref_res.status_code == 200, ref_res.text
        tok2 = ref_res.json()["token"]
        assert tok2 != tok1
        assert ref_res.json()["grace_seconds"] == 5

    # tok1 still works during grace window, tok2 works immediately
    assert client.get("/api/v3/extension/status", headers={"Authorization": f"Bearer {tok1}"}).status_code == 200
    assert client.get("/api/v3/extension/status", headers={"Authorization": f"Bearer {tok2}"}).status_code == 200

    # After grace expiry, tok1 is rejected with 401 while tok2 stays active
    with SessionLocal() as db:
        r1 = db.query(ExtensionTokenModel).filter(ExtensionTokenModel.token_hash == tok1_hash).first()
        r1.expires_at = time.time() - 1.0
        db.commit()
    assert client.get("/api/v3/extension/status", headers={"Authorization": f"Bearer {tok1}"}).status_code == 401
    assert client.get("/api/v3/extension/status", headers={"Authorization": f"Bearer {tok2}"}).status_code == 200

    # 4. Web-side device list & revoke
    dev_res = authed.get("/api/v3/extension/devices")
    assert dev_res.status_code == 200
    devices = dev_res.json()["devices"]
    assert len(devices) >= 2
    assert all("token_hash" not in d for d in devices)

    tok2_hash = hashlib.sha256(tok2.encode("utf-8")).hexdigest()
    with SessionLocal() as db:
        tok2_id = db.query(ExtensionTokenModel).filter(ExtensionTokenModel.token_hash == tok2_hash).first().id

    # Cross-user revoke fails with 404
    _, _, _, other_cookies, other_csrf = _register_verified_user()
    assert TestClient(app, cookies=other_cookies).delete(
        f"/api/v3/extension/devices/{tok2_id}", headers=other_csrf
    ).status_code == 404

    # Owner revoke succeeds and immediately blocks tok2
    assert authed.delete(f"/api/v3/extension/devices/{tok2_id}", headers=csrf).status_code == 200
    assert client.get("/api/v3/extension/status", headers={"Authorization": f"Bearer {tok2}"}).status_code == 401


def test_pairing_bruteforce_lockout_backoff_xff_spoof_and_constant_timing():
    _, _, _, cookies, csrf = _register_verified_user()
    authed = TestClient(app, cookies=cookies)
    pc_res = authed.post("/api/v3/extension/pairing-code", headers=csrf)
    assert pc_res.status_code == 200
    real_code = pc_res.json()["pairing_code"]

    # 1. Spoofed X-Forwarded-For without proxy in TRUSTED_PROXIES is ignored (throttled after IP limit)
    limiter.reset()
    statuses_spoof = []
    for i in range(15):
        r = client.post(
            "/api/v3/extension/pair",
            json={"pairing_code": f"RESII-WRONG{i:011d}"},
            headers={"X-Forwarded-For": f"198.51.100.{i + 1}"},
        )
        statuses_spoof.append(r.status_code)
    assert 429 in statuses_spoof, f"Spoofed XFF bypassed IP rate limiter: {statuses_spoof}"

    # 2. Distributed rotating XFF behind a trusted proxy triggers per-code backoff & invalidates code after max attempts
    limiter.reset()
    real_code_2 = authed.post("/api/v3/extension/pairing-code", headers=csrf).json()["pairing_code"]
    with patch.object(settings.urls, "TRUSTED_PROXIES", ["testclient"]), \
         patch.object(settings.extension, "EXTENSION_PAIRING_LOCKOUT_THRESHOLD", 2), \
         patch.object(settings.extension, "EXTENSION_PAIRING_MAX_ATTEMPTS_PER_CODE", 4), \
         patch.object(settings.extension, "EXTENSION_PAIRING_GLOBAL_LOCKOUT_MAX", 6):
        dist_statuses = []
        for i in range(8):
            r = client.post(
                "/api/v3/extension/pair",
                json={"pairing_code": f"RESII-DIST{i:012d}"},
                headers={"X-Forwarded-For": f"10.20.{i // 250}.{i % 250 + 1}"},
            )
            dist_statuses.append(r.status_code)
        assert 429 in dist_statuses, f"Distributed XFF attack was not locked out: {dist_statuses}"

        # Active code was invalidated globally after EXTENSION_PAIRING_MAX_ATTEMPTS_PER_CODE failed attempts
        limiter.reset()
        after_attack = client.post(
            "/api/v3/extension/pair",
            json={"pairing_code": real_code_2},
            headers={"X-Forwarded-For": "10.99.99.99"},
        )
        assert after_attack.status_code == 401

    # 3. Timing floor check: wrong vs near-correct codes both obey timing floor
    limiter.reset()
    pc2 = authed.post("/api/v3/extension/pairing-code", headers=csrf).json()["pairing_code"]
    with patch.object(settings.extension, "EXTENSION_PAIRING_TIMING_FLOOR_MS", 80):
        limiter.reset()
        t0 = time.monotonic()
        client.post("/api/v3/extension/pair", json={"pairing_code": "WRONG"})
        wrong_ms = (time.monotonic() - t0) * 1000.0

        limiter.reset()
        near_code = pc2[:-1] + ("0" if pc2[-1] != "0" else "1")
        t1 = time.monotonic()
        client.post("/api/v3/extension/pair", json={"pairing_code": near_code})
        near_ms = (time.monotonic() - t1) * 1000.0

        assert wrong_ms >= 60.0
        assert near_ms >= 60.0


def test_cookie_vs_bearer_separation_cors_and_explicit_csrf_exemptions():
    _, _, _, cookies, csrf = _register_verified_user()
    authed = TestClient(app, cookies=cookies)
    pc = authed.post("/api/v3/extension/pairing-code", headers=csrf).json()["pairing_code"]
    ext_token = client.post("/api/v3/extension/pair", json={"pairing_code": pc}).json()["token"]

    # 1. Cookie MUST NOT work on Bearer extension routes
    assert authed.get("/api/v3/extension/status").status_code == 401
    assert authed.get("/api/v3/extension/candidate-profile").status_code == 401
    assert authed.post("/api/v3/extension/disconnect").status_code == 401

    # 2. Bearer extension token MUST NOT work on cookie web routes
    bearer_hdr = {"Authorization": f"Bearer {ext_token}"}
    assert client.get("/api/auth/sessions", headers=bearer_hdr).status_code == 401
    assert client.get("/api/account/profile", headers=bearer_hdr).status_code == 401
    assert client.get("/api/v3/extension/devices", headers=bearer_hdr).status_code == 401
    assert client.post("/api/v3/extension/pairing-code", headers=bearer_hdr).status_code == 401

    # 3. Explicit CSRF exemption list MUST NEVER contain cookie-authenticated extension routes
    cookie_ext_routes = {
        "/api/v3/extension/pairing-code",
        "/api/v3/extension/quick-pair",
        "/api/v3/extension/devices",
    }
    assert cookie_ext_routes.isdisjoint(EXTENSION_CSRF_EXEMPT_PATHS)

    # Cookie POST without X-CSRF-Token on /pairing-code & /quick-pair fails 403
    assert authed.post("/api/v3/extension/pairing-code").status_code == 403
    assert authed.post("/api/v3/extension/quick-pair").status_code == 403

    # GET /quick-pair must be rejected (405) to prevent GET CSRF bypass
    assert authed.get("/api/v3/extension/quick-pair").status_code == 405

    csrf_tok = authed.cookies.get(settings.CSRF_COOKIE_NAME)
    assert csrf_tok
    # POST /quick-pair requires explicit confirmation
    assert authed.post(
        "/api/v3/extension/quick-pair",
        headers={"X-CSRF-Token": csrf_tok, "Origin": "chrome-extension://testext123"},
        json={"confirmed": False},
    ).status_code == 400

    # POST /quick-pair must reject non-extension Origin
    assert authed.post(
        "/api/v3/extension/quick-pair",
        headers={"X-CSRF-Token": csrf_tok, "Origin": settings.FRONTEND_URL},
        json={"confirmed": True},
    ).status_code == 403

    # POST /quick-pair succeeds only with CSRF + confirmation + extension origin
    qp_ok = authed.post(
        "/api/v3/extension/quick-pair",
        headers={"X-CSRF-Token": csrf_tok, "Origin": "chrome-extension://testext123"},
        json={"confirmed": True},
    )
    assert qp_ok.status_code == 200
    assert qp_ok.json().get("token")

    # 4. CORS allows FRONTEND_URL and blocks untrusted Origin
    good_cors = client.options(
        "/api/v3/extension/status",
        headers={"Origin": settings.FRONTEND_URL, "Access-Control-Request-Method": "GET"},
    )
    assert good_cors.headers.get("access-control-allow-origin") == settings.FRONTEND_URL

    bad_cors = client.options(
        "/api/v3/extension/status",
        headers={"Origin": "https://untrusted.example.com", "Access-Control-Request-Method": "GET"},
    )
    assert bad_cors.headers.get("access-control-allow-origin") is None


def test_extension_dev_vs_prod_manifest_build(tmp_path):
    ext_dir = os.path.abspath("extension")
    out_dir = str(tmp_path / "ext_dist_prod")
    env_prod = os.environ.copy()
    env_prod["NODE_ENV"] = "production"
    env_prod["API_BASE_URL"] = "https://api.rezifi.example.com"
    env_prod["FRONTEND_URL"] = "https://rezifi.example.com"
    env_prod["EXTENSION_STORAGE_CACHE_TTL_SECONDS"] = "600"
    env_prod["EXTENSION_DIST_DIR"] = out_dir

    res = subprocess.run(
        ["node", "scripts/build.js"],
        cwd=ext_dir,
        env=env_prod,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "prod=true" in res.stdout

    with open(os.path.join(out_dir, "manifest.json"), encoding="utf-8") as f:
        dist_manifest = json.load(f)
    assert dist_manifest["host_permissions"] == ["https://api.rezifi.example.com/*"]
    matches = dist_manifest["content_scripts"][0]["matches"]
    assert not any("localhost" in m or "127.0.0.1" in m or m.startswith("file://") for m in matches)

    # Localhost API_BASE_URL must fail in production build
    env_bad = env_prod.copy()
    env_bad["API_BASE_URL"] = "http://127.0.0.1:8100"
    bad_res = subprocess.run(
        ["node", "scripts/build.js"],
        cwd=ext_dir,
        env=env_bad,
        capture_output=True,
        text=True,
    )
    assert bad_res.returncode != 0
