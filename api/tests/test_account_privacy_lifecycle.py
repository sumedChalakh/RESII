import concurrent.futures
import hashlib
import io
import json
import os
import sqlite3
import tempfile
import time
import uuid
import zipfile
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from api.ai.evidence import CandidateClaim, CandidateEvidenceLedger
from api.ai.providers.base import ProviderUnavailableError
from api.ai.privacy import minimize_ledger_for_llm, strip_pii_from_text
from api.config import Settings, settings, validate_production_config
from api.constants import (
    CODE_AI_CONSENT_REQUIRED,
    CODE_EMAIL_NOT_VERIFIED,
    TOKEN_PURPOSE_EMAIL_VERIFICATION,
    TOKEN_PURPOSE_PASSWORD_RESET,
)
from api.crypto import encrypt_credential
from api.db import SessionLocal
from api.email_service import (
    ConsoleEmailBackend,
    SMTPEmailBackend,
    get_email_backend,
    send_transactional_email,
)
from api.main import app
from api.maintenance import (
    purge_ai_usage_logs,
    purge_auth_tokens,
    purge_deleted_users_from_backups,
    purge_oauth_states,
)
from api.models import (
    AIProviderSettingModel,
    AIUsageLogModel,
    AuthTokenModel,
    Base,
    ExtensionPairingCodeModel,
    ExtensionTokenModel,
    JobApplicationModel,
    ManagedFileModel,
    OAuthAccountModel,
    OAuthStateModel,
    ResumeModel,
    SavedSearchModel,
    SessionModel,
    TailoredResumeModel,
    TailorReviewModel,
    UserBillingModel,
    UserModel,
    UserPreferenceModel,
    UserProfileModel,
)
from api.rate_limiter import limiter
from api.security import generate_csrf_token, hash_password, sign_session_id, unsign_session_id
from api.timeutil import utc_now_iso

client = TestClient(app)


def _csrf_headers(cookies) -> dict:
    cookie_val = cookies.get(settings.COOKIE_NAME)
    sid = unsign_session_id(cookie_val, settings.SECRET_KEY)
    assert sid, "Missing or invalid session cookie"
    return {"X-CSRF-Token": generate_csrf_token(sid, settings.SECRET_KEY)}


def _register_and_login(prefix: str = "acct"):
    limiter.reset()
    uid_tag = uuid.uuid4().hex[:8]
    email = f"{prefix}_{uid_tag}@example.com"
    password = f"StrongPass!{uid_tag}"
    reg_client = TestClient(app)
    reg = reg_client.post(
        "/api/auth/register",
        json={"email": email, "password": password, "name": f"Alex {uid_tag}"},
    )
    assert reg.status_code in (200, 201), reg.text
    cookies = reg.cookies
    user_id = reg.json()["user"]["id"]
    return user_id, email, password, cookies, _csrf_headers(cookies)


def _multiprocess_create_oauth_state(raw_state: str, nonce: str) -> str:
    """Runs inside a separate OS process sharing the temp SQLite DB via env vars."""
    from api.google_auth import _oauth_states

    _oauth_states[raw_state] = {
        "nonce": nonce,
        "code_verifier": "verifier_" + raw_state[:8],
        "created_at": time.time(),
        "next": "/dashboard",
    }
    return raw_state


@pytest.fixture(autouse=True)
def reset_limiter():
    limiter.reset()
    yield
    limiter.reset()


# =============================================================================
# 1. EMAIL BACKEND & PRODUCTION VALIDATION TESTS
# =============================================================================

def test_console_email_backend_logs_link_and_smtp_backend_mocked(caplog):
    with patch.object(settings.email, "EMAIL_FEATURES_ENABLED", True), \
         patch.object(settings.email, "EMAIL_BACKEND", "console"):
        backend = get_email_backend()
        assert isinstance(backend, ConsoleEmailBackend)
        with caplog.at_level("INFO", logger="resii.email"):
            rendered = send_transactional_email(
                to_email="candidate.user@example.com",
                purpose=TOKEN_PURPOSE_PASSWORD_RESET,
                subject="Reset link test",
                template_base_name="password_reset",
                action_url="http://localhost:5173/reset-password?token=tok_abc123",
                ttl_seconds=1800,
            )
        assert rendered is not None
        assert "http://localhost:5173/reset-password?token=tok_abc123" in caplog.text
        # Domain-masked email logged without exposing raw local part
        assert "candidate.user@" not in caplog.text

    mock_smtp_instance = MagicMock()
    mock_cm = MagicMock()
    mock_cm.__enter__.return_value = mock_smtp_instance
    mock_cm.__exit__.return_value = False

    with patch.object(settings.email, "EMAIL_FEATURES_ENABLED", True), \
         patch.object(settings.email, "EMAIL_BACKEND", "smtp"), \
         patch.object(settings.email, "EMAIL_FROM_ADDRESS", "no-reply@example.org"), \
         patch.object(settings.email, "EMAIL_FROM_NAME", "Rezifi Security"), \
         patch.object(settings.email, "SMTP_HOST", "smtp.example.org"), \
         patch.object(settings.email, "SMTP_PORT", 587), \
         patch.object(settings.email, "SMTP_USERNAME", "smtp_user"), \
         patch.object(settings.email, "SMTP_PASSWORD", "smtp_pass"), \
         patch.object(settings.email, "SMTP_USE_TLS", True), \
         patch("smtplib.SMTP", return_value=mock_cm) as smtp_cls:
        backend = get_email_backend()
        assert isinstance(backend, SMTPEmailBackend)
        send_transactional_email(
            to_email="recipient@example.org",
            purpose=TOKEN_PURPOSE_EMAIL_VERIFICATION,
            subject="Verify your email",
            template_base_name="email_verification",
            action_url="https://app.example.org/verify-email?token=tok_verify_999",
            ttl_seconds=86400,
        )
        smtp_cls.assert_called_once()
        mock_smtp_instance.starttls.assert_called_once()
        mock_smtp_instance.login.assert_called_once_with("smtp_user", "smtp_pass")
        mock_smtp_instance.send_message.assert_called_once()
        sent_msg = mock_smtp_instance.send_message.call_args[0][0]
        assert sent_msg["To"] == "recipient@example.org"
        assert "no-reply@example.org" in sent_msg["From"]


def test_production_email_config_validation():
    prod_base = {
        "ENVIRONMENT": "production",
        "SECRET_KEY": "prod_" + "x" * 40,
        "CREDENTIAL_ENCRYPTION_KEY": "enc_" + "y" * 40,
        "COOKIE_SECURE": True,
        "APP_NAME": "Rezifi",
        "BRAND_DOMAIN": "rezifi.example.com",
        "SUPPORT_EMAIL": "support@rezifi.example.com",
        "API_URL": "https://api.rezifi.example.com",
        "FRONTEND_URL": "https://rezifi.example.com",
        "MARKETING_URL": "https://www.rezifi.example.com",
        "TRUSTED_PROXIES": [],
    }

    bad_console = Settings(
        **prod_base,
        email={
            "EMAIL_FEATURES_ENABLED": True,
            "EMAIL_BACKEND": "console",
            "EMAIL_FROM_ADDRESS": "no-reply@rezifi.example.com",
        },
    )
    with pytest.raises(RuntimeError, match="EMAIL_BACKEND"):
        validate_production_config(bad_console)

    bad_smtp = Settings(
        **prod_base,
        email={
            "EMAIL_FEATURES_ENABLED": True,
            "EMAIL_BACKEND": "smtp",
            "SMTP_HOST": None,
            "EMAIL_FROM_ADDRESS": "no-reply@rezifi.example.com",
        },
    )
    with pytest.raises(RuntimeError, match="SMTP_HOST"):
        validate_production_config(bad_smtp)


# =============================================================================
# 2. PASSWORD RESET FLOW TESTS
# =============================================================================

def test_password_reset_enumeration_timing_single_use_expiry_rate_limit_and_revocation():
    user_id, email, old_password, cookies_1, csrf_1 = _register_and_login("pwreset")
    # Create second session & extension token for this user so we verify full revocation
    login2 = TestClient(app).post("/api/auth/login", json={"email": email, "password": old_password})
    assert login2.status_code == 200
    cookies_2 = login2.cookies

    pair_code_res = TestClient(app, cookies=cookies_1).post("/api/v3/extension/pairing-code", headers=csrf_1)
    assert pair_code_res.status_code == 200, pair_code_res.text
    pair_res = client.post(
        "/api/v3/extension/pair",
        json={"pairing_code": pair_code_res.json()["pairing_code"]},
    )
    assert pair_res.status_code == 200
    ext_token = pair_res.json()["token"]

    sent_links = []
    with patch("api.auth.send_transactional_email", side_effect=lambda **kw: sent_links.append(kw)), \
         patch.object(settings.privacy, "PASSWORD_RESET_TIMING_FLOOR_MS", 100):
        t0 = time.monotonic()
        known_res = client.post("/api/auth/password-reset/request", json={"email": email})
        known_ms = (time.monotonic() - t0) * 1000.0

        t1 = time.monotonic()
        unknown_res = client.post(
            "/api/auth/password-reset/request",
            json={"email": f"nonexistent_{uuid.uuid4().hex[:8]}@example.com"},
        )
        unknown_ms = (time.monotonic() - t1) * 1000.0

    assert known_res.status_code == 200
    assert unknown_res.status_code == 200
    assert known_res.json() == unknown_res.json()
    assert known_ms >= 75.0
    assert unknown_ms >= 75.0
    assert len(sent_links) == 1

    action_url = sent_links[0]["action_url"]
    raw_token = action_url.split("token=")[-1]
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    with SessionLocal() as db:
        row = db.query(AuthTokenModel).filter(AuthTokenModel.token_hash == token_hash).first()
        assert row is not None
        assert row.purpose == TOKEN_PURPOSE_PASSWORD_RESET
        assert row.consumed_at is None

    # Expired token rejection (create expired token directly in DB)
    expired_raw = "expired_tok_" + uuid.uuid4().hex
    with SessionLocal() as db:
        db.add(
            AuthTokenModel(
                id=f"atk_{uuid.uuid4().hex[:10]}",
                user_id=user_id,
                purpose=TOKEN_PURPOSE_PASSWORD_RESET,
                token_hash=hashlib.sha256(expired_raw.encode("utf-8")).hexdigest(),
                expires_at=time.time() - 60.0,
                consumed_at=None,
                created_at=time.time(),
            )
        )
        db.commit()

    exp_res = client.post(
        "/api/auth/password-reset/confirm",
        json={"token": expired_raw, "new_password": "BrandNewStrongPass!99"},
    )
    assert exp_res.status_code == 400

    # Valid confirm resets password and revokes ALL web sessions & extension tokens
    new_password = "BrandNewStrongPass!99"
    confirm_res = client.post(
        "/api/auth/password-reset/confirm",
        json={"token": raw_token, "new_password": new_password},
    )
    assert confirm_res.status_code == 200, confirm_res.text

    # Single-use guarantee: second confirm with same token rejected
    reuse_res = client.post(
        "/api/auth/password-reset/confirm",
        json={"token": raw_token, "new_password": "AnotherPassword!77"},
    )
    assert reuse_res.status_code == 400

    # Prior web sessions & extension tokens must now be 401
    assert TestClient(app, cookies=cookies_1).get("/api/auth/sessions").status_code == 401
    assert TestClient(app, cookies=cookies_2).get("/api/auth/sessions").status_code == 401
    assert (
        client.get("/api/v3/extension/status", headers={"Authorization": f"Bearer {ext_token}"}).status_code
        == 401
    )

    with SessionLocal() as db:
        ext_row = (
            db.query(ExtensionTokenModel)
            .filter(ExtensionTokenModel.user_id == user_id)
            .first()
        )
        assert ext_row is not None and ext_row.revoked is True and ext_row.revoked_at is not None

    # Old password fails, new password succeeds
    assert client.post("/api/auth/login", json={"email": email, "password": old_password}).status_code == 401
    assert client.post("/api/auth/login", json={"email": email, "password": new_password}).status_code == 200

    # Rate limit enforcement (per email then per IP)
    limiter.reset()
    with patch.object(settings.rate_limits, "RATE_LIMIT_PASSWORD_RESET_EMAIL", "2/60s"), \
         patch.object(settings.rate_limits, "RATE_LIMIT_PASSWORD_RESET_IP", "10/60s"):
        assert client.post("/api/auth/password-reset/request", json={"email": email}).status_code == 200
        assert client.post("/api/auth/password-reset/request", json={"email": email}).status_code == 200
        rl_email = client.post("/api/auth/password-reset/request", json={"email": email})
        assert rl_email.status_code == 429
        assert "Retry-After" in rl_email.headers


# =============================================================================
# 3. EMAIL VERIFICATION FLOW & ENFORCEMENT TESTS
# =============================================================================

def test_email_verification_lifecycle_and_optional_gate():
    limiter.reset()
    uid_tag = uuid.uuid4().hex[:8]
    email = f"verify_{uid_tag}@example.com"
    password = f"VerifyPass!{uid_tag}"
    sent_emails = []

    with patch("api.auth.send_transactional_email", side_effect=lambda **kw: sent_emails.append(kw)):
        reg = client.post("/api/auth/register", json={"email": email, "password": password, "name": "Verify Tester"})
        assert reg.status_code in (200, 201)
        assert reg.json()["user"]["email_verified_at"] is None
        assert len(sent_emails) == 1

    verify_url = sent_emails[0]["action_url"]
    raw_tok = verify_url.split("token=")[-1]
    cookies = reg.cookies
    csrf = _csrf_headers(cookies)

    # Grant AI consent first so verification gate is isolated cleanly
    consent_res = TestClient(app, cookies=cookies).put(
        "/api/account/ai-consent",
        json={"consented": True},
        headers=csrf,
    )
    assert consent_res.status_code == 200

    # When REQUIRE_EMAIL_VERIFICATION=True, pairing and AI routes block unverified users with explicit code
    with patch.object(settings.security, "REQUIRE_EMAIL_VERIFICATION", True):
        pair_blocked = TestClient(app, cookies=cookies).post("/api/v3/extension/pairing-code", headers=csrf)
        assert pair_blocked.status_code == 403
        assert pair_blocked.json()["detail"]["code"] == CODE_EMAIL_NOT_VERIFIED

        tailor_blocked = TestClient(app, cookies=cookies).post(
            "/api/v3/tailor/read-words",
            json={"job_description": "Python FastAPI engineer", "resume_id": "primary"},
            headers=csrf,
        )
        assert tailor_blocked.status_code == 403
        assert tailor_blocked.json()["detail"]["code"] == CODE_EMAIL_NOT_VERIFIED

    # Expired verification token rejected
    with SessionLocal() as db:
        user_row = db.query(UserModel).filter(UserModel.email == email).first()
        expired_tok = "exp_v_" + uuid.uuid4().hex
        db.add(
            AuthTokenModel(
                id=f"atk_{uuid.uuid4().hex[:10]}",
                user_id=user_row.id,
                purpose=TOKEN_PURPOSE_EMAIL_VERIFICATION,
                token_hash=hashlib.sha256(expired_tok.encode("utf-8")).hexdigest(),
                expires_at=time.time() - 10.0,
                consumed_at=None,
                created_at=time.time(),
            )
        )
        db.commit()
    assert client.post("/api/auth/email-verification/confirm", json={"token": expired_tok}).status_code == 400

    # Confirm email verification
    conf = client.post("/api/auth/email-verification/confirm", json={"token": raw_tok})
    assert conf.status_code == 200
    assert conf.json()["status"] == "verified"
    assert conf.json()["email_verified_at"]

    # Reuse rejected
    assert client.post("/api/auth/email-verification/confirm", json={"token": raw_tok}).status_code == 400

    # Now REQUIRE_EMAIL_VERIFICATION=True permits pairing
    with patch.object(settings.security, "REQUIRE_EMAIL_VERIFICATION", True):
        pair_ok = TestClient(app, cookies=cookies).post("/api/v3/extension/pairing-code", headers=csrf)
        assert pair_ok.status_code == 200

    # Rate limit on resend
    limiter.reset()
    with patch.object(settings.rate_limits, "RATE_LIMIT_EMAIL_VERIFY_USER", "1/60s"):
        assert (
            TestClient(app, cookies=cookies).post(
                "/api/auth/email-verification/request",
                json={},
                headers=csrf,
            ).status_code
            == 200
        )
        assert (
            TestClient(app, cookies=cookies).post(
                "/api/auth/email-verification/request",
                json={},
                headers=csrf,
            ).status_code
            == 429
        )


# =============================================================================
# 4. SESSION MANAGEMENT & CHANGE PASSWORD TESTS
# =============================================================================

def test_sessions_listing_revoke_others_and_change_password_invalidation():
    user_id, email, password, cookies_1, csrf_1 = _register_and_login("sess")

    # Log in from a second browser / device
    c2 = TestClient(app)
    r2 = c2.post(
        "/api/auth/login",
        json={"email": email, "password": password},
        headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X) Chrome/126.0"},
    )
    assert r2.status_code == 200
    cookies_2 = r2.cookies
    csrf_2 = _csrf_headers(cookies_2)

    # Log in from a third device
    r3 = TestClient(app).post(
        "/api/auth/login",
        json={"email": email, "password": password},
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Firefox/128.0"},
    )
    assert r3.status_code == 200
    cookies_3 = r3.cookies

    # Create an extension token too
    pc = TestClient(app, cookies=cookies_1).post("/api/v3/extension/pairing-code", headers=csrf_1)
    assert pc.status_code == 200
    ext_token = client.post("/api/v3/extension/pair", json={"pairing_code": pc.json()["pairing_code"]}).json()["token"]

    # List sessions from session 1
    list_res = TestClient(app, cookies=cookies_1).get("/api/auth/sessions")
    assert list_res.status_code == 200
    sessions = list_res.json()["sessions"]
    assert len(sessions) == 3
    current_items = [s for s in sessions if s["is_current"]]
    other_items = [s for s in sessions if not s["is_current"]]
    assert len(current_items) == 1
    assert len(other_items) == 2
    assert all("device_label" in s and "masked_ip" in s for s in sessions)

    # Revoke one specific other session
    target_id = other_items[0]["id"]
    del_res = TestClient(app, cookies=cookies_1).delete(f"/api/auth/sessions/{target_id}", headers=csrf_1)
    assert del_res.status_code == 200

    # Cross-user revoke is 404
    _, _, _, other_cookies, other_csrf = _register_and_login("other_sess")
    cross_del = TestClient(app, cookies=other_cookies).delete(
        f"/api/auth/sessions/{current_items[0]['id']}",
        headers=other_csrf,
    )
    assert cross_del.status_code == 404

    # Change password from session 1: wrong current password rejected
    bad_pw = TestClient(app, cookies=cookies_1).post(
        "/api/auth/change-password",
        json={"current_password": "WrongPassword!1", "new_password": "UpdatedStrong!2026"},
        headers=csrf_1,
    )
    assert bad_pw.status_code == 401

    # Valid change password keeps session 1 alive while revoking all other sessions + extension tokens
    ok_pw = TestClient(app, cookies=cookies_1).post(
        "/api/auth/change-password",
        json={"current_password": password, "new_password": "UpdatedStrong!2026"},
        headers=csrf_1,
    )
    assert ok_pw.status_code == 200, ok_pw.text

    # Session 1 still valid; sessions 2, 3, and extension token revoked
    assert TestClient(app, cookies=cookies_1).get("/api/auth/sessions").status_code == 200
    assert TestClient(app, cookies=cookies_2).get("/api/auth/sessions").status_code == 401
    assert TestClient(app, cookies=cookies_3).get("/api/auth/sessions").status_code == 401
    assert (
        client.get("/api/v3/extension/status", headers={"Authorization": f"Bearer {ext_token}"}).status_code
        == 401
    )

    # Revoke-others endpoint check on a newly added secondary session
    r4 = TestClient(app).post("/api/auth/login", json={"email": email, "password": "UpdatedStrong!2026"})
    assert r4.status_code == 200
    ro_res = TestClient(app, cookies=cookies_1).post("/api/auth/sessions/revoke-others", headers=csrf_1)
    assert ro_res.status_code == 200
    assert ro_res.json()["revoked_count"] >= 1
    assert TestClient(app, cookies=r4.cookies).get("/api/auth/sessions").status_code == 401
    assert TestClient(app, cookies=cookies_1).get("/api/auth/sessions").status_code == 200


# =============================================================================
# 5. ACCOUNT DELETION & BACKUP RETENTION TESTS
# =============================================================================

def test_account_deletion_complete_db_and_disk_wipe_plus_backup_scrub():
    uid_del, email_del, pw_del, cookies_del, csrf_del = _register_and_login("delme")
    uid_keep, _, _, _, _ = _register_and_login("keepme")

    # Seed disk artifacts and child rows across multiple user-owned tables
    os.makedirs(settings.STORAGE_DIR, exist_ok=True)
    del_upload_name = f"del_upload_{uuid.uuid4().hex[:8]}.txt"
    del_tailor_name = f"del_tailor_{uuid.uuid4().hex[:8]}.txt"
    keep_upload_name = f"keep_upload_{uuid.uuid4().hex[:8]}.txt"
    for fname in (del_upload_name, del_tailor_name, keep_upload_name):
        with open(os.path.join(settings.STORAGE_DIR, fname), "w", encoding="utf-8") as fh:
            fh.write("artifact content")

    res_del_id = f"res_{uuid.uuid4().hex[:8]}"
    with SessionLocal() as db:
        db.add(
            ResumeModel(
                id=res_del_id,
                user_id=uid_del,
                title="Del Resume",
                document={"header": {"name": "Delete User"}, "sections": []},
                created_at=utc_now_iso(),
                updated_at=utc_now_iso(),
            )
        )
        db.add(
            ManagedFileModel(
                id=f"mf_{uuid.uuid4().hex[:8]}",
                user_id=uid_del,
                storage_path=del_upload_name,
                original_filename="orig.txt",
                content_type="text/plain",
                file_size=16,
                file_hash=uuid.uuid4().hex,
                created_at=utc_now_iso(),
            )
        )
        db.add(
            TailoredResumeModel(
                id=f"tr_{uuid.uuid4().hex[:8]}",
                user_id=uid_del,
                parent_resume_id=res_del_id,
                job_title="Eng",
                company_name="Co",
                tailored_file_path=del_tailor_name,
                tailored_filename="tailored.txt",
                created_at=utc_now_iso(),
                updated_at=utc_now_iso(),
            )
        )
        db.add(
            TailorReviewModel(
                id=f"rev_{uuid.uuid4().hex[:8]}",
                user_id=uid_del,
                resume_id=res_del_id,
                job_title="Eng",
                company_name="Co",
                created_at=utc_now_iso(),
                total_suggestions=0,
                suggestions=[],
                status="pending",
                events_count=0,
            )
        )
        db.add(
            JobApplicationModel(
                id=f"app_{uuid.uuid4().hex[:8]}",
                user_id=uid_del,
                title="Eng",
                company="Co",
                created_at=utc_now_iso(),
            )
        )
        db.add(
            SavedSearchModel(
                id=f"ss_{uuid.uuid4().hex[:8]}",
                user_id=uid_del,
                name="Python",
                query="python",
                created_at=utc_now_iso(),
            )
        )
        db.add(
            AIUsageLogModel(
                id=f"aiu_{uuid.uuid4().hex[:8]}",
                user_id=uid_del,
                endpoint="/api/v3/tailor/plan",
                provider="mock",
                consent_version=settings.privacy.AI_CONSENT_VERSION,
                pii_minimized=True,
                created_at=utc_now_iso(),
            )
        )
        db.add(
            ManagedFileModel(
                id=f"mf_keep_{uuid.uuid4().hex[:8]}",
                user_id=uid_keep,
                storage_path=keep_upload_name,
                original_filename="keep.txt",
                content_type="text/plain",
                file_size=16,
                file_hash=uuid.uuid4().hex,
                created_at=utc_now_iso(),
            )
        )
        db.commit()

    # Wrong confirmation phrase -> 400
    bad_phrase = TestClient(app, cookies=cookies_del).post(
        "/api/account/delete",
        json={"confirmation_phrase": "delete please", "password": pw_del},
        headers=csrf_del,
    )
    assert bad_phrase.status_code == 400

    # Wrong password -> 401
    bad_pw = TestClient(app, cookies=cookies_del).post(
        "/api/account/delete",
        json={"confirmation_phrase": settings.privacy.ACCOUNT_DELETE_CONFIRMATION_PHRASE, "password": "Wrong!"},
        headers=csrf_del,
    )
    assert bad_pw.status_code == 401

    # Valid delete succeeds atomically and returns receipt
    ok_del = TestClient(app, cookies=cookies_del).post(
        "/api/account/delete",
        json={"confirmation_phrase": settings.privacy.ACCOUNT_DELETE_CONFIRMATION_PHRASE, "password": pw_del},
        headers=csrf_del,
    )
    assert ok_del.status_code == 200, ok_del.text
    receipt = ok_del.json()
    assert receipt["status"] == "deleted"
    assert receipt["user_id"] == uid_del
    assert receipt["deleted_files_count"] == 2
    assert receipt["backup_retention_days"] == settings.privacy.BACKUP_DELETED_USER_RETENTION_DAYS

    # Disk artifacts removed post-commit for deleted user, preserved for live user
    assert not os.path.exists(os.path.join(settings.STORAGE_DIR, del_upload_name))
    assert not os.path.exists(os.path.join(settings.STORAGE_DIR, del_tailor_name))
    assert os.path.exists(os.path.join(settings.STORAGE_DIR, keep_upload_name))

    # Introspect EVERY table in Base.metadata.sorted_tables to confirm ZERO rows remain for deleted user
    with SessionLocal() as db:
        for table in Base.metadata.sorted_tables:
            if table.name == "users":
                cnt = db.execute(table.select().where(table.c.id == uid_del)).fetchall()
                assert len(cnt) == 0, f"Row left behind in users for {uid_del}"
                continue
            fk_cols = [c for c in table.columns if any(fk.column.table.name == "users" for fk in c.foreign_keys)]
            if not fk_cols and "user_id" in table.c:
                fk_cols = [table.c["user_id"]]
            for col in fk_cols:
                leftovers = db.execute(table.select().where(col == uid_del)).fetchall()
                assert len(leftovers) == 0, f"Rows left behind in {table.name} for {uid_del}"

        # Live user still intact
        assert db.query(UserModel).filter(UserModel.id == uid_keep).first() is not None
        assert db.query(ManagedFileModel).filter(ManagedFileModel.user_id == uid_keep).count() == 1

    # Backup retention scrub test
    with tempfile.TemporaryDirectory() as tmp_backup_root:
        snap_dir = os.path.join(tmp_backup_root, "backup_old")
        snap_uploads = os.path.join(snap_dir, "uploads")
        os.makedirs(snap_uploads, exist_ok=True)
        snap_db = os.path.join(snap_dir, "resii_backup.db")
        with open(os.path.join(snap_uploads, del_upload_name), "w", encoding="utf-8") as fh:
            fh.write("old user file")
        with open(os.path.join(snap_uploads, keep_upload_name), "w", encoding="utf-8") as fh:
            fh.write("live user file")

        conn = sqlite3.connect(snap_db)
        conn.execute("CREATE TABLE users (id TEXT PRIMARY KEY, email TEXT)")
        conn.execute("CREATE TABLE managed_files (id TEXT PRIMARY KEY, user_id TEXT, storage_path TEXT)")
        conn.execute("INSERT INTO users VALUES (?, ?)", (uid_del, email_del))
        conn.execute("INSERT INTO users VALUES (?, ?)", (uid_keep, "keep@example.com"))
        conn.execute("INSERT INTO managed_files VALUES ('m1', ?, ?)", (uid_del, del_upload_name))
        conn.execute("INSERT INTO managed_files VALUES ('m2', ?, ?)", (uid_keep, keep_upload_name))
        conn.commit()
        conn.close()

        # Backdate snapshot older than retention window
        old_mtime = time.time() - (settings.privacy.BACKUP_DELETED_USER_RETENTION_DAYS + 2) * 86400
        os.utime(snap_db, (old_mtime, old_mtime))

        with SessionLocal() as db:
            dry = purge_deleted_users_from_backups(db, backup_dir=tmp_backup_root, dry_run=True)
            assert dry["scrubbed_users"] == 1
            assert dry["removed_backup_files"] == 0
            assert os.path.isfile(os.path.join(snap_uploads, del_upload_name))

            real = purge_deleted_users_from_backups(db, backup_dir=tmp_backup_root, dry_run=False)
            assert real["scrubbed_users"] == 1
            assert real["removed_backup_files"] == 1
            assert not os.path.isfile(os.path.join(snap_uploads, del_upload_name))
            assert os.path.isfile(os.path.join(snap_uploads, keep_upload_name))


def test_oauth_only_account_deletion_reauth_enforcement():
    limiter.reset()
    uid = f"usr_oauth_{uuid.uuid4().hex[:8]}"
    email = f"{uid}@example.com"
    now_ts = time.time()
    stale_sid = f"sess_stale_{uuid.uuid4().hex[:8]}"
    fresh_sid = f"sess_fresh_{uuid.uuid4().hex[:8]}"

    with SessionLocal() as db:
        db.add(
            UserModel(
                id=uid,
                email=email,
                name="OAuth User",
                role="user",
                password_hash="!oauth_only_marker",
                created_at=utc_now_iso(),
            )
        )
        db.add(
            OAuthAccountModel(
                id=f"oa_{uuid.uuid4().hex[:8]}",
                user_id=uid,
                provider="google",
                provider_user_id="sub_12345",
                email=email,
                created_at=utc_now_iso(),
                updated_at=utc_now_iso(),
            )
        )
        # Stale session older than OAUTH_REAUTH_MAX_AGE_SECONDS
        db.add(
            SessionModel(
                id=stale_sid,
                user_id=uid,
                created_at=now_ts - (settings.privacy.OAUTH_REAUTH_MAX_AGE_SECONDS + 120),
                last_active=now_ts,
                revoked=False,
            )
        )
        db.commit()

    stale_cookie = sign_session_id(stale_sid, settings.SECRET_KEY)
    stale_csrf = {"X-CSRF-Token": generate_csrf_token(stale_sid, settings.SECRET_KEY)}
    res_stale = TestClient(app, cookies={settings.COOKIE_NAME: stale_cookie}).post(
        "/api/account/delete",
        json={"confirmation_phrase": settings.privacy.ACCOUNT_DELETE_CONFIRMATION_PHRASE},
        headers=stale_csrf,
    )
    assert res_stale.status_code == 401

    # Fresh OAuth session succeeds
    with SessionLocal() as db:
        db.add(
            SessionModel(
                id=fresh_sid,
                user_id=uid,
                created_at=now_ts,
                last_active=now_ts,
                revoked=False,
            )
        )
        db.commit()
    fresh_cookie = sign_session_id(fresh_sid, settings.SECRET_KEY)
    fresh_csrf = {"X-CSRF-Token": generate_csrf_token(fresh_sid, settings.SECRET_KEY)}
    res_fresh = TestClient(app, cookies={settings.COOKIE_NAME: fresh_cookie}).post(
        "/api/account/delete",
        json={"confirmation_phrase": settings.privacy.ACCOUNT_DELETE_CONFIRMATION_PHRASE},
        headers=fresh_csrf,
    )
    assert res_fresh.status_code == 200
    assert res_fresh.json()["status"] == "deleted"


# =============================================================================
# 6. GDPR / INDIA DPDP DATA EXPORT TESTS
# =============================================================================

def test_gdpr_data_export_contents_secret_omission_bounds_and_rate_limit():
    user_id, email, _, cookies, _ = _register_and_login("export")

    os.makedirs(settings.STORAGE_DIR, exist_ok=True)
    f1 = f"exp_1_{uuid.uuid4().hex[:8]}.txt"
    f2 = f"exp_2_{uuid.uuid4().hex[:8]}.txt"
    for fname, body in ((f1, b"resume one"), (f2, b"resume two")):
        with open(os.path.join(settings.STORAGE_DIR, fname), "wb") as fh:
            fh.write(body)

    secret_api_key = "sk-test-never-export-raw-secret-key"
    with SessionLocal() as db:
        db.add(
            AIProviderSettingModel(
                user_id=user_id,
                provider="openai",
                model="gpt-4o-mini",
                api_key_encrypted=encrypt_credential(secret_api_key),
                api_key_redacted="sk-te***key",
            )
        )
        db.add(
            ManagedFileModel(
                id=f"mf_e1_{uuid.uuid4().hex[:6]}",
                user_id=user_id,
                storage_path=f1,
                original_filename="r1.txt",
                content_type="text/plain",
                file_size=10,
                file_hash="h1",
                created_at=utc_now_iso(),
            )
        )
        db.add(
            ManagedFileModel(
                id=f"mf_e2_{uuid.uuid4().hex[:6]}",
                user_id=user_id,
                storage_path=f2,
                original_filename="r2.txt",
                content_type="text/plain",
                file_size=10,
                file_hash="h2",
                created_at=utc_now_iso(),
            )
        )
        db.commit()

    res = TestClient(app, cookies=cookies).get("/api/account/export")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("application/zip")

    with zipfile.ZipFile(io.BytesIO(res.content), "r") as zf:
        names = zf.namelist()
        assert "data.json" in names
        assert any(n.endswith("r1.txt") for n in names)
        assert any(n.endswith("r2.txt") for n in names)
        raw_json = zf.read("data.json").decode("utf-8")
        assert secret_api_key not in raw_json
        assert "password_hash" not in raw_json
        assert "token_hash" not in raw_json
        parsed = json.loads(raw_json)
        assert parsed["user"]["email"] == email
        assert "api_key_encrypted" not in parsed["ai_provider_settings"]
        assert parsed["ai_provider_settings"]["api_key_redacted"] == "sk-te***key"

    # Max-files bound test
    limiter.reset()
    with patch.object(settings.privacy, "DATA_EXPORT_MAX_FILES", 2):
        bounded_res = TestClient(app, cookies=cookies).get("/api/account/export")
        assert bounded_res.status_code == 200
        with zipfile.ZipFile(io.BytesIO(bounded_res.content), "r") as zf:
            assert "OMITTED_FILES.txt" in zf.namelist()

    # Max-bytes bound test (JSON exceeds tight byte ceiling -> 413)
    limiter.reset()
    with patch.object(settings.privacy, "DATA_EXPORT_MAX_BYTES", 50):
        oversized = TestClient(app, cookies=cookies).get("/api/account/export")
        assert oversized.status_code == 413

    # Export rate limit enforcement
    limiter.reset()
    with patch.object(settings.rate_limits, "RATE_LIMIT_ACCOUNT_EXPORT", "1/60s"):
        assert TestClient(app, cookies=cookies).get("/api/account/export").status_code == 200
        rl = TestClient(app, cookies=cookies).get("/api/account/export")
        assert rl.status_code == 429


# =============================================================================
# 7. AI CONSENT, USAGE AUDITING & PII MINIMIZATION TESTS
# =============================================================================

def test_ai_consent_gate_grant_revoke_usage_logging_and_pii_minimization():
    user_id, email, _, cookies, csrf = _register_and_login("aiconsent")

    # 1. GET disclosure before consenting
    disc_res = TestClient(app, cookies=cookies).get("/api/account/ai-consent")
    assert disc_res.status_code == 200
    assert disc_res.json()["consented"] is False
    assert disc_res.json()["required_version"] == settings.privacy.AI_CONSENT_VERSION
    assert "providers" in disc_res.json()["disclosure"]

    # 2. All AI routes return 403 ai_consent_required before consenting
    blocked = TestClient(app, cookies=cookies).post(
        "/api/v3/tailor/read-words",
        json={"job_description": "Need Python FastAPI", "resume_id": "primary"},
        headers=csrf,
    )
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["code"] == CODE_AI_CONSENT_REQUIRED

    # 3. Direct PII minimization verification (tailoring strips name; cover_letter retains name)
    ledger = CandidateEvidenceLedger(
        user_id=user_id,
        candidate_name="Elena Rostova",
        skills=["Python", "FastAPI"],
        claims=[
            CandidateClaim(
                id="c1",
                claim_type="experience",
                provenance="resume_source",
                source_entity="Automation Engineer",
                text=(
                    "Contact Elena Rostova at elena.rostova@example.com, +1 555-234-5678, "
                    "123 Market Street, Austin or https://github.com/erostova. Built FastAPI APIs."
                ),
            )
        ],
        confirmed_facts={
            "email": "elena.rostova@example.com",
            "phone": "555-234-5678",
            "location": "Austin, TX",
            "github": "https://github.com/erostova",
            "years_experience": "5 years working with Elena Rostova at 123 Market Street",
        },
    )

    min_tailor = minimize_ledger_for_llm(ledger, "tailor_plan")
    assert min_tailor.candidate_name != "Elena Rostova"
    assert "elena" not in min_tailor.claims[0].text.lower()
    assert "555-234-5678" not in min_tailor.claims[0].text
    assert "github.com/erostova" not in min_tailor.claims[0].text
    assert "123 Market Street" not in min_tailor.claims[0].text
    assert "email" not in min_tailor.confirmed_facts
    assert "phone" not in min_tailor.confirmed_facts
    assert "elena" not in str(min_tailor.confirmed_facts["years_experience"]).lower()

    min_cl = minimize_ledger_for_llm(ledger, "cover_letter")
    assert min_cl.candidate_name == "Elena Rostova"
    assert "elena.rostova@example.com" not in min_cl.claims[0].text
    assert "555-234-5678" not in min_cl.claims[0].text
    assert "github.com/erostova" not in min_cl.claims[0].text
    assert "email" not in min_cl.confirmed_facts

    # 4. Grant consent and call AI endpoints -> succeeds + logs provider metadata without prompt text
    grant = TestClient(app, cookies=cookies).put(
        "/api/account/ai-consent",
        json={"consented": True},
        headers=csrf,
    )
    assert grant.status_code == 200
    assert grant.json()["consented"] is True

    # Seed user-owned resume with PII so tailor plan executes against it
    res_id = f"res_pii_{uuid.uuid4().hex[:8]}"
    with SessionLocal() as db:
        db.add(
            ResumeModel(
                id=res_id,
                user_id=user_id,
                title="PII Test Resume",
                document={
                    "header": {
                        "name": "Priya Nair",
                        "email": "priya.nair@example.com",
                        "phone": "555-888-9999",
                        "location": "123 Market Street, Bengaluru",
                        "links": ["https://linkedin.com/in/priyanair"],
                    },
                    "sections": [
                        {
                            "id": "sec_exp",
                            "title": "Experience",
                            "items": [
                                {
                                    "id": "i1",
                                    "title": "Backend Engineer",
                                    "subtitle": "Acme",
                                    "bullets": [
                                        "Priya Nair built Python services; reach priya.nair@example.com or https://linkedin.com/in/priyanair."
                                    ],
                                }
                            ],
                        }
                    ],
                },
                created_at=utc_now_iso(),
                updated_at=utc_now_iso(),
            )
        )
        db.commit()

    captured_prompts = []

    class CaptureProvider:
        name = "mock"
        model = "mock-capture-v1"

        def generate(self, prompt: str, **kwargs) -> str:
            captured_prompts.append(prompt)
            raise ProviderUnavailableError("trigger grounded heuristic after prompt capture")

    with patch("api.tailor.get_provider", return_value=CaptureProvider()):
        plan_ok = TestClient(app, cookies=cookies).post(
            "/api/v3/tailor/plan",
            json={
                "resume_id": res_id,
                "job_title": "Python Backend Engineer",
                "company_name": "Stripe",
                "job_description": "Seeking Python and SQL developer.",
            },
            headers=csrf,
        )
        assert plan_ok.status_code == 200

        cl_ok = TestClient(app, cookies=cookies).post(
            "/api/v3/tailor/cover-letter",
            json={
                "resume_id": res_id,
                "job_title": "Python Backend Engineer",
                "company_name": "Stripe",
                "job_description": "Seeking Python developer.",
            },
            headers=csrf,
        )
        assert cl_ok.status_code == 200

    # Verify outbound tailoring prompts omitted candidate email/phone/URLs/name, while cover letter kept name only
    tailor_prompts_combined = "\n".join(p for p in captured_prompts[:-1])
    assert "priya.nair@example.com" not in tailor_prompts_combined
    assert "linkedin.com/in/priyanair" not in tailor_prompts_combined
    assert "priya nair" not in tailor_prompts_combined.lower()

    cover_prompt = captured_prompts[-1]
    assert "Priya Nair" in cover_prompt
    assert "priya.nair@example.com" not in cover_prompt
    assert "linkedin.com/in/priyanair" not in cover_prompt

    # Verify AIUsageLogModel recorded usage rows with metadata only
    with SessionLocal() as db:
        logs = db.query(AIUsageLogModel).filter(AIUsageLogModel.user_id == user_id).all()
        assert len(logs) >= 2
        assert all(log.pii_minimized is True for log in logs)
        assert any(log.endpoint == "/api/v3/tailor/plan" for log in logs)

    # 5. Revoke consent re-locks endpoints
    revoke = TestClient(app, cookies=cookies).put(
        "/api/account/ai-consent",
        json={"consented": False},
        headers=csrf,
    )
    assert revoke.status_code == 200
    relocked = TestClient(app, cookies=cookies).post(
        "/api/v3/tailor/read-words",
        json={"job_description": "Need Python", "resume_id": res_id},
        headers=csrf,
    )
    assert relocked.status_code == 403
    assert relocked.json()["detail"]["code"] == CODE_AI_CONSENT_REQUIRED


# =============================================================================
# 8. MULTI-PROCESS GOOGLE OAUTH STATE & MAINTENANCE PURGE TESTS
# =============================================================================

def test_multiprocess_google_oauth_state_single_use_and_verified_email():
    raw_state = f"mp_state_{uuid.uuid4().hex}"
    nonce = f"nonce_{uuid.uuid4().hex[:12]}"

    # Child process writes OAuth state into shared SQLite table oauth_states
    with concurrent.futures.ProcessPoolExecutor(max_workers=1) as pool:
        created_state = pool.submit(_multiprocess_create_oauth_state, raw_state, nonce).result()
    assert created_state == raw_state

    # Parent process handles callback without hitting child's in-memory space
    mock_token_resp = MagicMock()
    mock_token_resp.status_code = 200
    mock_token_resp.headers = {"content-type": "application/json"}
    mock_token_resp.json.return_value = {"id_token": "mock-mp-id-token"}

    mp_email = f"mp_oauth_{uuid.uuid4().hex[:8]}@example.com"
    mock_id_info = {
        "sub": f"sub_{uuid.uuid4().hex[:8]}",
        "email": mp_email,
        "email_verified": True,
        "name": "Multi Worker User",
        "nonce": nonce,
        "iss": "https://accounts.google.com",
        "aud": "mp-client-id",
    }

    with patch.object(settings, "GOOGLE_CLIENT_ID", "mp-client-id"), \
         patch.object(settings, "GOOGLE_CLIENT_SECRET", "mp-client-secret"), \
         patch.object(settings, "GOOGLE_REDIRECT_URI", "http://localhost:8100/api/v3/auth/google/callback"), \
         patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=mock_token_resp), \
         patch("api.google_auth.google_id_token.verify_oauth2_token", return_value=mock_id_info):
        cb_res = client.get(
            f"/api/v3/auth/google/callback?code=mp-code&state={raw_state}&format=json"
        )
        assert cb_res.status_code == 200, cb_res.text
        assert cb_res.json()["user"]["email_verified_at"] is not None

        # Second callback replay with identical state must fail (single-use atomic consumption)
        replay_res = client.get(
            f"/api/v3/auth/google/callback?code=mp-code&state={raw_state}&format=json"
        )
        assert replay_res.status_code == 400


def test_maintenance_purges_for_tokens_states_and_usage_logs():
    uid, _, _, _, _ = _register_and_login("purge")
    with SessionLocal() as db:
        db.add(
            AuthTokenModel(
                id=f"atk_old_{uuid.uuid4().hex[:8]}",
                user_id=uid,
                purpose=TOKEN_PURPOSE_PASSWORD_RESET,
                token_hash=uuid.uuid4().hex,
                expires_at=time.time() - (settings.privacy.TOKEN_PURGE_RETENTION_SECONDS + 100),
                consumed_at=None,
                created_at=time.time() - (settings.privacy.TOKEN_PURGE_RETENTION_SECONDS + 200),
            )
        )
        db.add(
            OAuthStateModel(
                state=f"ost_old_{uuid.uuid4().hex[:8]}",
                nonce="n1",
                redirect_url="/dashboard",
                created_at=time.time() - (settings.privacy.OAUTH_STATE_PURGE_RETENTION_SECONDS + 100),
                expires_at=time.time() - (settings.privacy.OAUTH_STATE_PURGE_RETENTION_SECONDS + 50),
            )
        )
        db.commit()

        assert purge_auth_tokens(db, dry_run=True) >= 1
        assert purge_auth_tokens(db, dry_run=False) >= 1
        assert purge_oauth_states(db, dry_run=True) >= 1
        assert purge_oauth_states(db, dry_run=False) >= 1
        assert purge_ai_usage_logs(db, max_age_seconds=999999999, dry_run=True) >= 0
