import os
import time
import uuid
import pytest
import tempfile
import shutil
from sqlalchemy.orm import sessionmaker
from api.db import create_app_engine, Base, get_db
from api.models import (
    UserModel,
    ResumeModel,
    SessionModel,
    ExtensionPairingCodeModel,
    ManagedFileModel,
    JobSyncLockModel
)
from api.config import Settings, validate_production_config, KNOWN_DEFAULT_SECRETS
from api.maintenance import (
    purge_sessions,
    purge_pairing_codes,
    audit_orphan_uploads,
    run_maintenance
)
from api.jobs_engine.scheduler import acquire_job_sync_lease, release_job_sync_lease


@pytest.fixture
def temp_test_env():
    """Isolated temporary SQLite database and storage directory."""
    temp_dir = tempfile.mkdtemp(prefix="resii_hygiene_test_")
    db_path = os.path.join(temp_dir, "test_hygiene.db").replace("\\", "/")
    uploads_dir = os.path.join(temp_dir, "test_uploads").replace("\\", "/")
    os.makedirs(uploads_dir, exist_ok=True)

    engine = create_app_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)

    yield {"db_path": db_path, "uploads_dir": uploads_dir, "engine": engine, "Session": Session}

    try:
        shutil.rmtree(temp_dir)
    except Exception:
        pass


# ==============================================================================
# 1. Configuration Fail-Fast & Weak Secret Tests
# ==============================================================================

def test_config_fail_fast_production_weak_secret_key():
    # Production with known default SECRET_KEY must raise RuntimeError
    for weak_key in KNOWN_DEFAULT_SECRETS:
        s = Settings(
            ENVIRONMENT="production",
            SECRET_KEY=weak_key,
            CREDENTIAL_ENCRYPTION_KEY="valid_prod_encryption_key_32_bytes_long!",
            COOKIE_SECURE=True
        )
        with pytest.raises(RuntimeError) as exc:
            validate_production_config(s)
        assert "SECRET_KEY" in str(exc.value)

    # Production with short key (< 32 chars) must raise RuntimeError
    s_short = Settings(
        ENVIRONMENT="production",
        SECRET_KEY="short_key_under_32_chars",
        CREDENTIAL_ENCRYPTION_KEY="valid_prod_encryption_key_32_bytes_long!",
        COOKIE_SECURE=True
    )
    with pytest.raises(RuntimeError):
        validate_production_config(s_short)


def test_config_fail_fast_production_weak_encryption_key():
    # Production with placeholder/short CREDENTIAL_ENCRYPTION_KEY must raise RuntimeError
    for weak_enc in ["short_key", "change_me_to_a_secure_encryption_key_min_16_chars"]:
        s = Settings(
            ENVIRONMENT="production",
            SECRET_KEY="a" * 32,
            CREDENTIAL_ENCRYPTION_KEY=weak_enc,
            COOKIE_SECURE=True
        )
        with pytest.raises(RuntimeError) as exc:
            validate_production_config(s)
        assert "CREDENTIAL_ENCRYPTION_KEY" in str(exc.value)

    # Valid production settings pass
    valid_prod = Settings(
        ENVIRONMENT="production",
        SECRET_KEY="x" * 32,
        CREDENTIAL_ENCRYPTION_KEY="y" * 32,
        COOKIE_SECURE=True
    )
    validate_production_config(valid_prod)


# ==============================================================================
# 2. Purge Dry-Run vs Live Run Tests
# ==============================================================================

def test_purge_dry_run_vs_live(temp_test_env):
    Session = temp_test_env["Session"]
    with Session() as db:
        user_id = f"usr_{uuid.uuid4().hex[:8]}"
        user = UserModel(
            id=user_id,
            email=f"{user_id}@example.com",
            name="Test User",
            role="user",
            created_at="2026-01-01T00:00:00Z",
            entitlements=["free"],
            password_hash="fakehash"
        )
        db.add(user)

        now = time.time()
        # 1. Expired session (inactive 10 days ago)
        s_expired = SessionModel(
            id=f"sess_{uuid.uuid4().hex}",
            user_id=user_id,
            created_at=now - (15 * 86400),
            last_active=now - (10 * 86400),
            revoked=False
        )
        # 2. Active session
        s_active = SessionModel(
            id=f"sess_{uuid.uuid4().hex}",
            user_id=user_id,
            created_at=now,
            last_active=now,
            revoked=False
        )
        # 3. Expired pairing code (created 2 days ago)
        pc_expired = ExtensionPairingCodeModel(
            id=f"pair_{uuid.uuid4().hex[:8]}",
            user_id=user_id,
            code_hash="fake_hash",
            created_at=now - (2 * 86400),
            expires_at=now - 86400,
            consumed=False
        )
        # 4. Fresh pairing code
        pc_fresh = ExtensionPairingCodeModel(
            id=f"pair_{uuid.uuid4().hex[:8]}",
            user_id=user_id,
            code_hash="fake_hash_2",
            created_at=now,
            expires_at=now + 600,
            consumed=False
        )
        db.add_all([s_expired, s_active, pc_expired, pc_fresh])
        db.commit()

        # Step A: Dry run (simulates purge, deletes nothing)
        dry_res = run_maintenance(db, dry_run=True, uploads_dir=temp_test_env["uploads_dir"])
        assert dry_res["dry_run"] is True
        assert dry_res["sessions_purged"] == 1
        assert dry_res["pairing_codes_purged"] == 1

        # Confirm records still exist in DB
        assert db.query(SessionModel).filter(SessionModel.id == s_expired.id).first() is not None
        assert db.query(ExtensionPairingCodeModel).filter(ExtensionPairingCodeModel.id == pc_expired.id).first() is not None

        # Step B: Live execution (deletes expired records, keeps active ones)
        expired_sess_id = s_expired.id
        expired_pc_id = pc_expired.id
        active_sess_id = s_active.id
        fresh_pc_id = pc_fresh.id

        live_res = run_maintenance(db, dry_run=False, uploads_dir=temp_test_env["uploads_dir"])
        assert live_res["dry_run"] is False
        assert live_res["sessions_purged"] == 1
        assert live_res["pairing_codes_purged"] == 1

        db.expire_all()
        # Expired records removed
        assert db.query(SessionModel).filter(SessionModel.id == expired_sess_id).first() is None
        assert db.query(ExtensionPairingCodeModel).filter(ExtensionPairingCodeModel.id == expired_pc_id).first() is None
        # Active records preserved
        assert db.query(SessionModel).filter(SessionModel.id == active_sess_id).first() is not None
        assert db.query(ExtensionPairingCodeModel).filter(ExtensionPairingCodeModel.id == fresh_pc_id).first() is not None


# ==============================================================================
# 3. Orphan Uploads Audit & Safe Deletion Tests
# ==============================================================================

def test_orphan_uploads_audit_and_delete(temp_test_env):
    Session = temp_test_env["Session"]
    uploads_dir = temp_test_env["uploads_dir"]

    # Create 1 tracked file and 1 orphan file on disk
    tracked_filename = "tracked_file_123.bin"
    orphan_filename = "orphan_file_456.bin"

    with open(os.path.join(uploads_dir, tracked_filename), "w") as f:
        f.write("Tracked content")
    with open(os.path.join(uploads_dir, orphan_filename), "w") as f:
        f.write("Orphan untracked content")

    with Session() as db:
        u = UserModel(
            id="usr_demo_101",
            email="demo_101@example.com",
            name="Demo 101",
            role="user",
            created_at="2026-01-01T00:00:00Z",
            entitlements=["free"],
            password_hash="fakehash"
        )
        db.add(u)
        db.commit()

        mf = ManagedFileModel(
            id="mf_test_1",
            user_id="usr_demo_101",
            resume_id=None,
            original_filename="sample.docx",
            content_type="application/octet-stream",
            file_size=15,
            storage_path=tracked_filename,
            is_immutable=True,
            created_at="2026-01-01T00:00:00Z"
        )
        db.add(mf)
        db.commit()

        # 1. Audit dry-run detects orphan but does not delete
        audit_dry = audit_orphan_uploads(db, uploads_dir=uploads_dir, delete_orphans=False, dry_run=True)
        assert audit_dry["total_disk_files"] == 2
        assert audit_dry["linked_files"] == 1
        assert audit_dry["orphan_count"] == 1
        assert audit_dry["orphan_files"][0]["filename"] == orphan_filename
        assert os.path.exists(os.path.join(uploads_dir, orphan_filename)) is True

        # 2. Live audit without --delete-orphans flag does NOT delete
        audit_no_flag = audit_orphan_uploads(db, uploads_dir=uploads_dir, delete_orphans=False, dry_run=False)
        assert audit_no_flag["deleted_count"] == 0
        assert os.path.exists(os.path.join(uploads_dir, orphan_filename)) is True

        # 3. Explicit delete_orphans=True in live mode deletes orphan file
        audit_delete = audit_orphan_uploads(db, uploads_dir=uploads_dir, delete_orphans=True, dry_run=False)
        assert audit_delete["deleted_count"] == 1
        assert os.path.exists(os.path.join(uploads_dir, orphan_filename)) is False
        # Tracked file remains untouched
        assert os.path.exists(os.path.join(uploads_dir, tracked_filename)) is True


# ==============================================================================
# 4. Resume Deletion & Storage Cleanup Consistency
# ==============================================================================

def test_delete_resume_removes_managed_files_and_disk_file(temp_test_env):
    from fastapi.testclient import TestClient
    from api.main import app
    from api.security import sign_session_id, generate_csrf_token
    from api.storage import storage_manager
    from api.config import settings
    from api.database import active_sessions
    from api.auth import get_current_user_required, UserSession

    Session = temp_test_env["Session"]
    uploads_dir = temp_test_env["uploads_dir"]

    # Point storage manager base_dir to temp uploads_dir
    orig_storage_dir = storage_manager.base_dir
    storage_manager.base_dir = uploads_dir

    def override_get_db():
        with Session() as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db

    user_id = f"usr_{uuid.uuid4().hex[:8]}"
    email = f"del_{uuid.uuid4().hex[:8]}@example.com"
    session_id = f"sess_{uuid.uuid4().hex}"
    resume_id = f"rez_{uuid.uuid4().hex[:8]}"

    active_sessions[session_id] = {
        "user": {
            "id": user_id,
            "email": email,
            "name": "Delete Test User",
            "role": "user",
            "entitlements": ["free"],
            "created_at": "2026-01-01T00:00:00Z"
        },
        "created_at": time.time(),
        "last_active": time.time()
    }

    test_user_session = UserSession(
        id=user_id,
        email=email,
        name="Delete Test User",
        role="user",
        entitlements=["free"],
        created_at="2026-01-01T00:00:00Z"
    )
    app.dependency_overrides[get_current_user_required] = lambda: test_user_session

    try:
        file_basename = f"upload_{uuid.uuid4().hex[:8]}.bin"

        file_basename = f"upload_{uuid.uuid4().hex[:8]}.bin"
        file_disk_path = os.path.join(uploads_dir, file_basename)
        with open(file_disk_path, "wb") as f:
            f.write(b"Resume binary content")

        with Session() as db:
            user = UserModel(
                id=user_id,
                email=email,
                name="Delete Test User",
                role="user",
                created_at="2026-01-01T00:00:00Z",
                entitlements=["free"],
                password_hash="fakehash"
            )
            db.add(user)

            sess = SessionModel(
                id=session_id,
                user_id=user_id,
                created_at=time.time(),
                last_active=time.time(),
                revoked=False
            )
            db.add(sess)

            res = ResumeModel(
                id=resume_id,
                user_id=user_id,
                title="To Be Deleted Resume",
                version=1,
                is_primary=False,
                document={"sections": []},
                created_at="2026-01-01T00:00:00Z",
                updated_at="2026-01-01T00:00:00Z"
            )
            db.add(res)

            mf = ManagedFileModel(
                id=f"mf_{uuid.uuid4().hex[:8]}",
                user_id=user_id,
                resume_id=resume_id,
                original_filename="resume.docx",
                content_type="application/octet-stream",
                file_size=21,
                storage_path=file_basename,
                is_immutable=True,
                created_at="2026-01-01T00:00:00Z"
            )
            db.add(mf)
            db.commit()

        # Perform deletion via FastAPI dependency flow
        signed_cookie = sign_session_id(session_id, settings.SECRET_KEY)
        csrf = generate_csrf_token(session_id, settings.SECRET_KEY)

        client = TestClient(app)
        r = client.delete(
            f"/api/v3/resumes/{resume_id}",
            cookies={settings.COOKIE_NAME: signed_cookie},
            headers={"x-csrf-token": csrf}
        )
        assert r.status_code == 200

        # Verify DB rows removed and disk file deleted
        with Session() as db_verify:
            assert db_verify.query(ResumeModel).filter(ResumeModel.id == resume_id).first() is None
            assert db_verify.query(ManagedFileModel).filter(ManagedFileModel.resume_id == resume_id).first() is None

        assert os.path.exists(file_disk_path) is False
    finally:
        active_sessions.pop(session_id, None)
        storage_manager.base_dir = orig_storage_dir
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user_required, None)


# ==============================================================================
# 5. Maintenance Single-Runner via Distributed Lease
# ==============================================================================

def test_maintenance_single_runner_via_lease(temp_test_env):
    Session = temp_test_env["Session"]
    with Session() as db:
        lock_name = "daily_maintenance"
        worker_1 = "maintenance_worker_A"
        worker_2 = "maintenance_worker_B"

        # Worker 1 acquires lock
        assert acquire_job_sync_lease(db, lock_name, worker_1, lease_duration=60.0) is True

        # Worker 2 attempts concurrent acquire -> REJECTED
        assert acquire_job_sync_lease(db, lock_name, worker_2, lease_duration=60.0) is False

        # Worker 1 releases on completion
        assert release_job_sync_lease(db, lock_name, worker_1) is True

        # Now Worker 2 can acquire
        assert acquire_job_sync_lease(db, lock_name, worker_2, lease_duration=60.0) is True
        release_job_sync_lease(db, lock_name, worker_2)
