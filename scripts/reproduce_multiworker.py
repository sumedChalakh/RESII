import os
import sys

sys.path.insert(0, os.path.abspath("."))

import time
import shutil
import subprocess
import requests

TEMP_DB = os.path.abspath("data/temp_p2_test.db").replace("\\", "/")
PORT = 8199
BASE_URL = f"http://127.0.0.1:{PORT}"

def setup_temp_db():
    src = os.path.abspath("data/resii.db")
    if os.path.exists(TEMP_DB):
        try:
            os.remove(TEMP_DB)
        except Exception:
            pass
    shutil.copy2(src, TEMP_DB)
    # Also copy wal/shm if present
    for ext in ("-wal", "-shm"):
        if os.path.exists(src + ext):
            try:
                shutil.copy2(src + ext, TEMP_DB + ext)
            except Exception:
                pass

def cleanup_temp_db():
    for ext in ("", "-wal", "-shm"):
        f = TEMP_DB + ext
        if os.path.exists(f):
            try:
                os.remove(f)
            except Exception:
                pass

def run_multiworker_investigation():
    print("=== STARTING P2 MULTI-WORKER ARCHITECTURE INVESTIGATION ===")
    setup_temp_db()

    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{TEMP_DB}"
    env["PORT"] = str(PORT)
    env["ENVIRONMENT"] = "development"
    env["RESII_DEMO_MODE"] = "true"

    cmd = [
        sys.executable,
        "-m", "uvicorn",
        "api.main:app",
        "--host", "127.0.0.1",
        "--port", str(PORT),
        "--workers", "2"
    ]

    print(f"Starting uvicorn with 2 workers on port {PORT} with temp DB...")
    proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    # Wait for server to respond
    ready = False
    for _ in range(30):
        try:
            r = requests.get(f"{BASE_URL}/api/health", timeout=1)
            if r.status_code == 200:
                ready = True
                break
        except Exception:
            pass
        time.sleep(0.5)

    if not ready:
        print("ERROR: Uvicorn server failed to start on port", PORT)
        proc.kill()
        cleanup_temp_db()
        return

    print("Server is ready! Running empirical tests...\n")

    # =========================================================================
    # TEST 1: Session & Authentication Stability (30 requests across workers)
    # =========================================================================
    print("--- TEST 1: Session & Authentication Stability across 2 Workers ---")
    session = requests.Session()
    login_resp = session.post(f"{BASE_URL}/api/auth/demo-login")
    print(f"Login Response: {login_resp.status_code}, User: {login_resp.json().get('user', {}).get('email')}")
    
    cookies = login_resp.cookies
    session_id = cookies.get("resii_session")
    print(f"Obtained session cookie: {bool(session_id)}")

    status_counts = {}
    for i in range(30):
        # Fetch primary resume document (requires authenticated session)
        resp = session.get(f"{BASE_URL}/api/v3/resumes/primary")
        status_counts[resp.status_code] = status_counts.get(resp.status_code, 0) + 1
        time.sleep(0.05)

    print(f"30 Requests Status Code Distribution: {status_counts}")
    spurious_auth_failures = status_counts.get(401, 0) + status_counts.get(403, 0)
    print(f"Spurious 401/403 count: {spurious_auth_failures}")

    # =========================================================================
    # TEST 2: In-Memory Rate Limiting Bypass across 2 Workers
    # =========================================================================
    print("\n--- TEST 2: In-Memory Rate Limiting Bypass across 2 Workers ---")
    # /api/auth/login has a rate limit of 5 requests per 60s per IP
    # In a multi-worker setup, each worker maintains its own InMemoryRateLimiter.requests dict!
    print("Configured limit on /api/auth/login: 5 requests per 60s.")
    print("Sending 10 rapid invalid login attempts across the 2-worker cluster...")
    
    rate_limit_results = []
    for i in range(10):
        # Using a new session to avoid session affinity
        r = requests.post(f"{BASE_URL}/api/auth/login", json={"email": "nonexistent@resii.dev", "password": "wrong"}, headers={"X-Forwarded-For": "198.51.100.55"})
        rate_limit_results.append(r.status_code)
        time.sleep(0.05)

    print(f"Responses for 10 requests: {rate_limit_results}")
    allowed_count = sum(1 for s in rate_limit_results if s == 401)
    blocked_count = sum(1 for s in rate_limit_results if s == 429)
    print(f"Allowed (401 invalid credentials): {allowed_count}, Blocked (429 rate limited): {blocked_count}")
    if allowed_count > 5:
        print(f"CONFIRMED: Rate limit exceeded! Allowed {allowed_count} requests instead of configured 5! Multi-worker split in-memory state bypasses rate limiting.")
    else:
        print(f"Rate limit was NOT split (allowed: {allowed_count})")

    # =========================================================================
    # TEST 3: Scheduler Synchronization Lock Isolation
    # =========================================================================
    print("\n--- TEST 3: Scheduler Sync Lock Isolation between Processes ---")
    # Test whether threading.Lock in api.jobs_engine.scheduler is process-local
    code = """
import threading
from api.jobs_engine.scheduler import _sync_lock

acquired = _sync_lock.acquire(blocking=False)
print(f"Worker process lock acquired: {acquired}")
if acquired:
    import time
    time.sleep(2)
    _sync_lock.release()
"""
    p1 = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    time.sleep(0.5)
    p2 = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out1, _ = p1.communicate()
    out2, _ = p2.communicate()
    
    print(f"Process 1 output: {out1.decode().strip()}")
    print(f"Process 2 output: {out2.decode().strip()}")
    if "lock acquired: True" in out1.decode() and "lock acquired: True" in out2.decode():
        print("CONFIRMED: Both processes acquired _sync_lock simultaneously! threading.Lock provides zero cross-worker synchronization.")

    # =========================================================================
    # TEST 4: Data Drift / RESUMES_DB vs Database Store
    # =========================================================================
    print("\n--- TEST 4: RESUMES_DB Proxy vs Direct SQLite Database Access ---")
    # Verify whether RESUMES_DB in api/resumes.py and api/tailor.py creates circular import or drift
    from api.resumes import RESUMES_DB, ResumeEntryProxy
    from api.db import SessionLocal
    from api.models import ResumeModel

    # Check circular import between api.ownership and api.resumes
    try:
        import api.ownership
        print("api.ownership imported successfully (lazy import present for ResumeEntryProxy)")
    except Exception as e:
        print(f"Import error: {e}")

    # Check resume update via API and verify DB row
    with SessionLocal() as db:
        alice_resume = db.query(ResumeModel).filter(ResumeModel.id == "primary").first()
        initial_title = alice_resume.title if alice_resume else "None"
        print(f"Initial primary resume title in SQLite: '{initial_title}'")

    # Update through API
    new_title = f"Staff Systems Engineer {int(time.time())}"
    upd_resp = session.put(
        f"{BASE_URL}/api/v3/resumes/primary/document",
        json={"title": new_title, "document": {"sections": []}},
        headers={"X-CSRF-Token": requests.get(f"{BASE_URL}/api/auth/csrf-token", cookies=cookies).json().get("csrf_token", "")}
    )
    print(f"Update resume response: {upd_resp.status_code}")

    # Verify DB row from another standalone connection
    with SessionLocal() as db:
        updated_resume = db.query(ResumeModel).filter(ResumeModel.id == "primary").first()
        final_title = updated_resume.title if updated_resume else "None"
        print(f"Updated primary resume title in SQLite: '{final_title}'")

    # Clean shutdown of uvicorn
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        proc.kill()
    cleanup_temp_db()
    print("\n=== INVESTIGATION RUN COMPLETE ===")

if __name__ == "__main__":
    run_multiworker_investigation()
