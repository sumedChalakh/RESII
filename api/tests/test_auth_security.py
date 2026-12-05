import os
import time
import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.db import SessionLocal
from api.models import UserModel, ExtensionTokenModel, ExtensionPairingCodeModel
from api.security import hash_password, sign_session_id
from api.config import settings
from scripts.revoke_extension_tokens import revoke_all_extension_access

client = TestClient(app)


def test_quick_pair_without_auth_fails_with_401():
    """Unauthenticated client calling quick-pair must be rejected with 401 Unauthorized."""
    resp = client.post("/api/v3/extension/quick-pair", json={})
    assert resp.status_code == 401
    assert "detail" in resp.json()


def test_demo_pairing_codes_are_rejected():
    """Hardcoded demo pairing codes (DEMO, RESII-DEMO-2026) must NOT bypass authentication."""
    from api.rate_limiter import limiter
    from api.db import SessionLocal
    from api.models import ExtensionPairingCodeModel

    limiter.reset()
    with SessionLocal() as db:
        db.query(ExtensionPairingCodeModel).delete()
        db.commit()

    for code in ["DEMO", "RESII-DEMO-2026", "demo"]:
        resp = client.post("/api/v3/extension/pair", json={"pairing_code": code})
        # Should be rejected with 401 (Invalid pairing credentials or pairing code)
        assert resp.status_code == 401
        assert "Invalid pairing credentials" in resp.json().get("detail", "")


def test_login_without_password_fails_with_422():
    """POST /api/auth/login without a password field must fail with 422 Validation Error."""
    resp = client.post("/api/auth/login", json={"email": "anyuser@example.com"})
    assert resp.status_code == 422


def test_resume_upload_without_session_fails_with_401():
    """POST /api/v3/resumes/upload without an authenticated session must fail with 401."""
    files = {"file": ("test.pdf", b"%PDF-1.4 sample content", "application/pdf")}
    resp = client.post("/api/v3/resumes/upload", files=files)
    assert resp.status_code == 401


def test_dashboard_overview_without_session_fails_with_401():
    """GET /api/v3/resumes/dashboard-overview without session must fail with 401."""
    resp = client.get("/api/v3/resumes/dashboard-overview")
    assert resp.status_code == 401


def test_revoke_all_extension_access_script():
    """Verify scripts/revoke_extension_tokens.py dry-run and apply functionality."""
    # Seed a token and pairing code
    with SessionLocal() as db:
        user = db.query(UserModel).first()
        if not user:
            user = UserModel(
                id="usr_revocation_test",
                email="revocation_test@example.com",
                password_hash=hash_password("test_pass_123"),
                created_at="2026-01-01T00:00:00Z"
            )
            db.add(user)
            db.commit()

        tok = ExtensionTokenModel(
            id="tok_rev_test_1",
            user_id=user.id,
            token_hash="dummy_hash_for_revocation_test",
            name="Test Token",
            created_at=time.time(),
            expires_at=time.time() + 86400,
            revoked=False
        )
        code = ExtensionPairingCodeModel(
            id="code_rev_test_1",
            user_id=user.id,
            code_hash="dummy_code_hash_for_test",
            created_at=time.time(),
            expires_at=time.time() + 600,
            consumed=False
        )
        db.merge(tok)
        db.merge(code)
        db.commit()

    # Dry-run
    res_dry = revoke_all_extension_access(apply_changes=False)
    assert res_dry["dry_run"] is True
    assert res_dry["tokens_to_revoke"] >= 1
    assert res_dry["codes_to_consume"] >= 1

    # Verify still active
    with SessionLocal() as db:
        tok_db = db.query(ExtensionTokenModel).filter(ExtensionTokenModel.id == "tok_rev_test_1").first()
        assert tok_db.revoked is False

    # Apply
    res_apply = revoke_all_extension_access(apply_changes=True)
    assert res_apply["dry_run"] is False
    assert res_apply["tokens_revoked"] >= 1
    assert res_apply["codes_consumed"] >= 1

    # Verify revoked
    with SessionLocal() as db:
        tok_db = db.query(ExtensionTokenModel).filter(ExtensionTokenModel.id == "tok_rev_test_1").first()
        assert tok_db.revoked is True
        code_db = db.query(ExtensionPairingCodeModel).filter(ExtensionPairingCodeModel.id == "code_rev_test_1").first()
        assert code_db.consumed is True
