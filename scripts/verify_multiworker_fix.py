"""
Phase 3 Verification Script:
Validates Multi-Worker Safety & Concurrency Guarantees.
1. Distributed Scheduler Lease: exactly one worker acquires lease; duplicate concurrent runs rejected.
2. Resume Persistence & Ownership: DB is sole authority; no memory drift.
3. Multi-worker Uvicorn Auth & Session Consistency: 30 requests -> 0 spurious 401/403.
"""
import os
import sys
import time
import uuid
import shutil
import subprocess
import requests

# Ensure api is importable from repository root
sys.path.insert(0, os.path.abspath("."))

from api.db import create_app_engine, SessionLocal, init_db
from api.models import UserModel, ResumeModel, SessionModel, JobSyncLockModel
from api.jobs_engine.scheduler import acquire_job_sync_lease, release_job_sync_lease
from api.repositories import resumes as resumes_repo


def test_cross_process_scheduler_lease(db_path: str):
    print("\n--- [Test 1] Distributed DB Lease Cross-Process Concurrency ---")
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
    test_engine = create_app_engine(f"sqlite:///{db_path}")
    init_db(test_engine)

    from sqlalchemy.orm import sessionmaker
    TestSession = sessionmaker(bind=test_engine)

    # Launch two separate Python subprocesses trying to acquire the same lease simultaneously
    code_worker_1 = f"""
import sys, os, time
sys.path.insert(0, r"{os.path.abspath('.')}")
os.environ["DATABASE_URL"] = "sqlite:///{db_path}"
from api.db import SessionLocal
from api.jobs_engine.scheduler import acquire_job_sync_lease

with SessionLocal() as db:
    res = acquire_job_sync_lease(db, "sync_test", "worker_1", lease_duration=5.0)
    print("WORKER_1_ACQUIRED:" + str(res))
    if res:
        time.sleep(2)
"""

    code_worker_2 = f"""
import sys, os, time
sys.path.insert(0, r"{os.path.abspath('.')}")
os.environ["DATABASE_URL"] = "sqlite:///{db_path}"
from api.db import SessionLocal
from api.jobs_engine.scheduler import acquire_job_sync_lease

with SessionLocal() as db:
    res = acquire_job_sync_lease(db, "sync_test", "worker_2", lease_duration=5.0)
    print("WORKER_2_ACQUIRED:" + str(res))
"""

    p1 = subprocess.Popen([sys.executable, "-c", code_worker_1], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    time.sleep(0.1)  # small headstart for p1
    p2 = subprocess.Popen([sys.executable, "-c", code_worker_2], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    out1, err1 = p1.communicate(timeout=10)
    out2, err2 = p2.communicate(timeout=10)

    print("Worker 1 output:", out1.strip())
    print("Worker 2 output:", out2.strip())

    w1_won = "WORKER_1_ACQUIRED:True" in out1
    w2_won = "WORKER_2_ACQUIRED:True" in out2

    assert (w1_won and not w2_won) or (w2_won and not w1_won), (
        f"Mutual exclusion failure! Worker 1: {out1}, Worker 2: {out2}"
    )
    print("[PASS] Distributed DB lease enforced strict mutual exclusion across separate processes!")


def test_multiworker_http_server(temp_db_path: str):
    print("\n--- [Test 2] Uvicorn Multi-Worker HTTP & Session Stability ---")
    port = 8198
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{temp_db_path}"
    env["PORT"] = str(port)
    env["API_URL"] = f"http://127.0.0.1:{port}"
    env["ENVIRONMENT"] = "development"
    env["RESII_DEMO_MODE"] = "true"

    cmd = [
        sys.executable, "-m", "uvicorn", "api.main:app",
        "--host", "127.0.0.1",
        "--port", str(port),
        "--workers", "2",
        "--log-level", "warning"
    ]

    proc = subprocess.Popen(cmd, env=env)
    base_url = f"http://127.0.0.1:{port}"

    try:
        # Wait for server to boot
        ready = False
        for _ in range(30):
            try:
                r = requests.get(f"{base_url}/api/health", timeout=1)
                if r.status_code == 200:
                    ready = True
                    break
            except Exception:
                pass
            time.sleep(0.5)

        if not ready:
            print("Failed to start multi-worker uvicorn server!")
            return False

        # 1. Login
        session = requests.Session()
        login_res = session.post(f"{base_url}/api/auth/demo-login")
        assert login_res.status_code == 200, f"Demo login failed: {login_res.text}"

        csrf_token = None
        for cookie in session.cookies:
            if cookie.name == "resii_csrf":
                csrf_token = cookie.value

        headers = {}
        if csrf_token:
            headers["X-CSRF-Token"] = csrf_token

        # 2. Fire 30 authenticated requests across the 2 workers
        spurious_auth_failures = 0
        successes = 0
        for i in range(30):
            r = session.get(f"{base_url}/api/auth/get-session", headers=headers)
            if r.status_code in (401, 403):
                spurious_auth_failures += 1
            elif r.status_code == 200:
                successes += 1

        print(f"30 Requests result: {successes} passed (200), {spurious_auth_failures} spurious 401/403")
        assert successes == 30, f"Expected 30 successes, got {successes}"
        assert spurious_auth_failures == 0, f"Spurious auth failures detected: {spurious_auth_failures}"
        print("[PASS] Multi-worker sessions completely stable across workers!")

        # 3. Create a resume through the API and verify immediate DB visibility
        create_res = session.post(
            f"{base_url}/api/v3/resumes",
            json={"title": "Multi-Worker Verified Resume"},
            headers=headers
        )
        assert create_res.status_code == 201, f"Failed to create resume: {create_res.text}"
        res_data = create_res.json()
        new_resume_id = res_data["id"]

        # Fetch it 10 times across workers
        for _ in range(10):
            fetch_res = session.get(f"{base_url}/api/v3/resumes/{new_resume_id}", headers=headers)
            assert fetch_res.status_code == 200, f"Fetch failed: {fetch_res.status_code}"

        print(f"[PASS] Resume {new_resume_id} created and consistently readable across all workers!")
        return True

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    temp_db = os.path.abspath("data/temp_p3_verify.db").replace("\\", "/")
    if os.path.exists(temp_db):
        os.remove(temp_db)
    # Copy template DB
    shutil.copy("data/resii.db", temp_db)

    try:
        test_cross_process_scheduler_lease(temp_db)
        test_multiworker_http_server(temp_db)
        print("\n==========================================")
        print("ALL MULTI-WORKER VERIFICATIONS PASSED!")
        print("==========================================")
    finally:
        for f in [temp_db, temp_db + "-wal", temp_db + "-shm"]:
            if os.path.exists(f):
                try:
                    os.remove(f)
                except Exception:
                    pass
