import time
import uuid
import pytest
from sqlalchemy.orm import Session
from api.db import SessionLocal
from api.models import UserModel, ResumeModel, SessionModel, JobSyncLockModel
from api.repositories import resumes as resumes_repo
from api.auth import purge_expired_sessions
from api.rate_limiter import (
    InMemoryRateLimiter,
    RedisRateLimiter,
    RateLimiterBackend,
    create_rate_limiter,
    normalize_ip,
    resolve_client_ip
)
from api.jobs_engine.scheduler import (
    acquire_job_sync_lease,
    renew_job_sync_lease,
    release_job_sync_lease
)


# ==============================================================================
# 1. Resume Repository Unit Tests
# ==============================================================================

def test_resume_repository_crud():
    with SessionLocal() as db:
        user_id = f"usr_test_{uuid.uuid4().hex[:6]}"
        user = UserModel(
            id=user_id,
            email=f"{user_id}@test.com",
            name="Test User",
            role="user",
            created_at="2026-01-01T00:00:00Z",
            entitlements=["free"],
            password_hash="fakehash"
        )
        db.add(user)
        db.commit()

        # 1. Create
        res_id = f"rez_{uuid.uuid4().hex[:8]}"
        resume_data = {
            "id": res_id,
            "user_id": user_id,
            "title": "Software Engineer Resume",
            "version": 1,
            "is_primary": True,
            "ats_score": 85,
            "active_template": "classic_spruce",
            "document": {"sections": []}
        }
        created = resumes_repo.create_resume(db, resume_data)
        assert created.id == res_id
        assert created.title == "Software Engineer Resume"
        assert created.ats_score == 85
        assert created["title"] == "Software Engineer Resume"
        assert created.get("user_id") == user_id

        # 2. Get by ID
        fetched = resumes_repo.get_resume_by_id(db, res_id)
        assert fetched is not None
        assert fetched.id == res_id

        # 3. Get owned resume (owner vs admin vs non-owner)
        assert resumes_repo.get_owned_resume(db, res_id, user_id) is not None
        assert resumes_repo.get_owned_resume(db, res_id, "other_user") is None
        assert resumes_repo.get_owned_resume(db, res_id, "admin_user", is_admin=True) is not None

        # 4. "primary" alias resolution
        prim = resumes_repo.get_owned_resume(db, "primary", user_id)
        assert prim is not None
        assert prim.id == res_id

        # 5. List resumes by user
        resumes_list = resumes_repo.list_resumes_by_user(db, user_id)
        assert len(resumes_list) == 1
        assert resumes_list[0].id == res_id

        # 6. Update resume
        updated = resumes_repo.update_resume(db, fetched, {"title": "Senior Engineer Resume", "version": 2})
        assert updated.title == "Senior Engineer Resume"
        assert updated.version == 2

        # 7. Set primary
        res2_id = f"rez_{uuid.uuid4().hex[:8]}"
        resumes_repo.create_resume(db, {
            "id": res2_id,
            "user_id": user_id,
            "title": "Secondary Resume",
            "is_primary": False,
            "document": {}
        })
        new_prim = resumes_repo.set_primary_resume(db, res2_id, user_id)
        assert new_prim.is_primary is True
        old_prim = resumes_repo.get_resume_by_id(db, res_id)
        assert old_prim.is_primary is False

        # 8. Delete
        assert resumes_repo.delete_resume(db, res_id) is True
        assert resumes_repo.get_resume_by_id(db, res_id) is None
        resumes_repo.delete_resume(db, res2_id)


# ==============================================================================
# 2. Session Lifecycle & Expired Session Purge Tests
# ==============================================================================

def test_session_lifecycle_and_purge():
    with SessionLocal() as db:
        user_id = f"usr_test_{uuid.uuid4().hex[:6]}"
        user = UserModel(
            id=user_id,
            email=f"{user_id}@test.com",
            name="Session Test User",
            role="user",
            created_at="2026-01-01T00:00:00Z",
            entitlements=["free"],
            password_hash="fakehash"
        )
        db.add(user)
        db.commit()

        now = time.time()
        # Active session
        s_active = SessionModel(
            id=f"sess_{uuid.uuid4().hex}",
            user_id=user_id,
            created_at=now,
            last_active=now,
            revoked=False
        )
        # Explicitly revoked session
        s_revoked = SessionModel(
            id=f"sess_{uuid.uuid4().hex}",
            user_id=user_id,
            created_at=now - 100,
            last_active=now - 50,
            revoked=True
        )
        # Old expired session (inactive for 10 days)
        s_expired = SessionModel(
            id=f"sess_{uuid.uuid4().hex}",
            user_id=user_id,
            created_at=now - (15 * 86400),
            last_active=now - (10 * 86400),
            revoked=False
        )
        db.add_all([s_active, s_revoked, s_expired])
        db.commit()

        # Purge sessions older than 7 days
        purged_count = purge_expired_sessions(db, max_age_seconds=7 * 86400)
        assert purged_count >= 2  # At least s_revoked and s_expired

        # Verify active session survived
        surviving = db.query(SessionModel).filter(SessionModel.id == s_active.id).first()
        assert surviving is not None
        assert surviving.revoked is False

        # Cleanup
        db.delete(s_active)
        db.delete(user)
        db.commit()


# ==============================================================================
# 3. Rate Limiter Backend Unit Tests
# ==============================================================================

def test_in_memory_rate_limiter():
    limiter = InMemoryRateLimiter()
    key = "test_client_1"

    # Limit = 3 requests in 10 seconds
    allowed, retry = limiter.is_allowed(key, limit=3, window_seconds=10)
    assert allowed is True
    assert retry == 0

    allowed, retry = limiter.is_allowed(key, limit=3, window_seconds=10)
    assert allowed is True

    allowed, retry = limiter.is_allowed(key, limit=3, window_seconds=10)
    assert allowed is True

    # 4th request must be rejected
    allowed, retry = limiter.is_allowed(key, limit=3, window_seconds=10)
    assert allowed is False
    assert retry > 0

    # Reset
    limiter.reset()
    allowed, _ = limiter.is_allowed(key, limit=3, window_seconds=10)
    assert allowed is True


def test_redis_rate_limiter_skip_if_unavailable():
    """Verify RedisRateLimiter gracefully falls back or fails closed when Redis is unavailable."""
    bad_redis = RedisRateLimiter(redis_url="redis://127.0.0.1:9999/0", fail_closed=True)
    allowed, retry = bad_redis.is_allowed("test_key", limit=5, window_seconds=60)
    # Fail-closed returns (False, 60)
    assert allowed is False
    assert retry == 60

    bad_redis_open = RedisRateLimiter(redis_url="redis://127.0.0.1:9999/0", fail_closed=False)
    allowed, retry = bad_redis_open.is_allowed("test_key", limit=5, window_seconds=60)
    # Fail-open returns (True, 0)
    assert allowed is True
    assert retry == 0


# ==============================================================================
# 4. Scheduler Distributed Lease Tests
# ==============================================================================

def test_scheduler_distributed_lease_acquire_and_renew():
    with SessionLocal() as db:
        lock_name = f"test_lock_{uuid.uuid4().hex[:6]}"
        owner_a = "worker_proc_A"
        owner_b = "worker_proc_B"

        # 1. Owner A acquires lease
        assert acquire_job_sync_lease(db, lock_name, owner_a, lease_duration=5.0) is True

        # 2. Owner B attempts to acquire same active lease -> REJECTED
        assert acquire_job_sync_lease(db, lock_name, owner_b, lease_duration=5.0) is False

        # 3. Owner A renews lease -> SUCCESS
        assert renew_job_sync_lease(db, lock_name, owner_a, extension=10.0) is True

        # 4. Owner B attempts to renew Owner A's lease -> REJECTED
        assert renew_job_sync_lease(db, lock_name, owner_b, extension=10.0) is False

        # 5. Owner A releases lease -> SUCCESS
        assert release_job_sync_lease(db, lock_name, owner_a) is True

        # 6. Now Owner B can acquire lease
        assert acquire_job_sync_lease(db, lock_name, owner_b, lease_duration=5.0) is True
        release_job_sync_lease(db, lock_name, owner_b)


def test_scheduler_distributed_lease_expiration():
    with SessionLocal() as db:
        lock_name = f"test_expired_lock_{uuid.uuid4().hex[:6]}"
        owner_a = "worker_crashed_A"
        owner_b = "worker_surviving_B"

        # 1. Owner A acquires lease with short duration (0.1s)
        assert acquire_job_sync_lease(db, lock_name, owner_a, lease_duration=0.1) is True

        # Wait for lease to expire
        time.sleep(0.2)

        # 2. Owner B can atomically claim the expired lease!
        assert acquire_job_sync_lease(db, lock_name, owner_b, lease_duration=5.0) is True

        # Cleanup
        release_job_sync_lease(db, lock_name, owner_b)
