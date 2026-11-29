import os
import time
import pytest
from typing import Dict, Any
from fastapi.testclient import TestClient
from fastapi.routing import APIRoute

from api.main import app
from api.config import settings
from api.db import SessionLocal
from api.models import UserModel, ResumeModel, ManagedFileModel
from api.security import sign_session_id, generate_csrf_token
from api.database import active_sessions
from api.storage import storage_manager

client = TestClient(app)

ALICE_ID = "usr_alice_ownership"
BOB_ID = "usr_bob_ownership"
ADMIN_ID = "usr_admin_ownership"
DEMO_ID = "usr_demo_101"

ALICE_RESUME_ID = "rez_alice_owner_test"
BOB_RESUME_ID = "rez_bob_owner_test"


def _create_auth_headers(user_id: str, email: str, role: str = "user") -> Dict[str, str]:
    sess_id = f"sess_{user_id}_{int(time.time() * 1000)}"
    active_sessions[sess_id] = {
        "user": {
            "id": user_id,
            "email": email,
            "name": f"User {user_id}",
            "role": role,
            "entitlements": ["free", "pro"]
        },
        "created_at": time.time(),
        "last_active": time.time()
    }
    cookie_val = sign_session_id(sess_id, settings.SECRET_KEY)
    csrf_tok = generate_csrf_token(sess_id, settings.SECRET_KEY)
    return {
        "Cookie": f"{settings.COOKIE_NAME}={cookie_val}",
        "X-CSRF-Token": csrf_tok
    }


@pytest.fixture(autouse=True)
def setup_ownership_db():
    # Ensure test storage directory and files
    os.makedirs(storage_manager.base_dir, exist_ok=True)
    alice_dummy_file = os.path.join(storage_manager.base_dir, "alice_resume.docx")
    with open(alice_dummy_file, "wb") as f:
        f.write(b"PK\x03\x04test docx content")

    with SessionLocal() as db:
        # Seed users if not exist
        for uid, email, role in [
            (ALICE_ID, "alice_owner_test@example.com", "user"),
            (BOB_ID, "bob_owner_test@example.com", "user"),
            (ADMIN_ID, "admin_owner_test@example.com", "admin"),
        ]:
            u = db.query(UserModel).filter((UserModel.id == uid) | (UserModel.email == email)).first()
            if not u:
                db.add(UserModel(
                    id=uid,
                    email=email,
                    name=f"User {uid}",
                    role=role,
                    created_at="2026-11-28T00:00:00Z",
                    password_hash="test_hash"
                ))
            else:
                u.id = uid
                u.email = email
                u.role = role

        # Ensure demo user has proper email
        demo_u = db.query(UserModel).filter(UserModel.id == DEMO_ID).first()
        if demo_u:
            demo_u.email = "demo@resii.com"

        # Seed Alice's Resume
        alice_res = db.query(ResumeModel).filter(ResumeModel.id == ALICE_RESUME_ID).first()
        if not alice_res:
            alice_res = ResumeModel(
                id=ALICE_RESUME_ID,
                user_id=ALICE_ID,
                title="Alice Lead Engineer",
                version=1,
                is_primary=True,
                ats_score=95,
                active_template="classic_spruce",
                document={"sections": [{"id": "s1", "title": "Experience", "items": []}]},
                created_at="2026-11-28T00:00:00Z",
                updated_at="2026-11-28T00:00:00Z"
            )
            db.add(alice_res)
        else:
            alice_res.user_id = ALICE_ID
            alice_res.is_primary = True

        # Seed ManagedFile for Alice's resume
        mf = db.query(ManagedFileModel).filter(ManagedFileModel.resume_id == ALICE_RESUME_ID).first()
        if not mf:
            db.add(ManagedFileModel(
                id=f"mf_alice_{ALICE_RESUME_ID}",
                resume_id=ALICE_RESUME_ID,
                user_id=ALICE_ID,
                storage_path=alice_dummy_file,
                original_filename="alice_resume.docx",
                content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                file_size=24,
                created_at="2026-11-28T00:00:00Z"
            ))

        # Seed Bob's Resume
        bob_res = db.query(ResumeModel).filter(ResumeModel.id == BOB_RESUME_ID).first()
        if not bob_res:
            bob_res = ResumeModel(
                id=BOB_RESUME_ID,
                user_id=BOB_ID,
                title="Bob Architect",
                version=1,
                is_primary=True,
                ats_score=88,
                active_template="classic_spruce",
                document={"sections": [{"id": "s1", "title": "Experience", "items": []}]},
                created_at="2026-11-28T00:00:00Z",
                updated_at="2026-11-28T00:00:00Z"
            )
            db.add(bob_res)
        else:
            bob_res.user_id = BOB_ID
            bob_res.is_primary = True

        db.commit()

    yield

    # Clean up test resumes if needed
    with SessionLocal() as db:
        pass


ROUTES_MATRIX = [
    ("GET", "/api/v3/resumes/{id}", None),
    ("GET", "/api/v3/resumes/{id}/document", None),
    ("PUT", "/api/v3/resumes/{id}/document", {"document": {"sections": []}}),
    ("GET", "/api/v3/resumes/{id}/raw", None),
    ("GET", "/api/v3/resumes/{id}/preview", None),
    ("GET", "/api/v3/resumes/{id}/export/pdf", None),
    ("GET", "/api/v3/resumes/{id}/export/docx", None),
    ("POST", "/api/v3/resumes/{id}/set-primary", None),
    ("PUT", "/api/v3/resumes/{id}/set-primary", None),
    ("PUT", "/api/v3/resumes/{id}/primary", None),
    ("GET", "/api/v3/resumes/{id}/google-docs", None),
    ("POST", "/api/v3/resumes/{id}/google-docs", None),
    ("POST", "/api/v3/templates/switch", {"resume_id": "{id}", "template_id": "classic_spruce"}),
    ("GET", "/api/v3/templates/pdf/read/{id}", None),
    ("GET", "/api/v3/templates/word/read/{id}", None),
    ("GET", "/api/v3/templates/download/docx/{id}", None),
]


@pytest.mark.parametrize("method,path_pattern,body", ROUTES_MATRIX)
def test_resume_ownership_matrix(method: str, path_pattern: str, body: Any):
    """
    Parametrized ownership matrix across all resume endpoints:
    1. Owner (Alice) -> 200
    2. Other User (Bob) -> 404 (IDOR prevention, returns 404 instead of 403 to avoid ID enumeration)
    3. Unauthenticated -> 401
    4. Demo User (usr_demo_101) -> 404 (no special bypass)
    5. Admin -> 200
    """
    path = path_pattern.replace("{id}", ALICE_RESUME_ID)
    req_body = None
    if body:
        req_body = {k: (v.replace("{id}", ALICE_RESUME_ID) if isinstance(v, str) else v) for k, v in body.items()}

    alice_headers = _create_auth_headers(ALICE_ID, "alice_owner_test@example.com", "user")
    bob_headers = _create_auth_headers(BOB_ID, "bob_owner_test@example.com", "user")
    admin_headers = _create_auth_headers(ADMIN_ID, "admin_owner_test@example.com", "admin")
    demo_headers = _create_auth_headers(DEMO_ID, "demo@resii.com", "user")

    # 1. Unauthenticated -> 401
    r_unauth = client.request(method, path, json=req_body)
    assert r_unauth.status_code == 401, f"Unauthenticated request to {path} returned {r_unauth.status_code}, expected 401"

    # 2. Other User (Bob) -> 404
    r_bob = client.request(method, path, headers=bob_headers, json=req_body)
    assert r_bob.status_code == 404, f"Non-owner Bob accessing {path} returned {r_bob.status_code}, expected 404"
    assert r_bob.json().get("detail") == "Resume not found."

    # 3. Demo User (usr_demo_101) -> 404
    r_demo = client.request(method, path, headers=demo_headers, json=req_body)
    assert r_demo.status_code == 404, f"Demo user accessing {path} returned {r_demo.status_code}, expected 404"
    assert r_demo.json().get("detail") == "Resume not found."

    # 4. Owner (Alice) -> 200
    r_alice = client.request(method, path, headers=alice_headers, json=req_body)
    assert r_alice.status_code == 200, f"Owner Alice accessing {path} returned {r_alice.status_code}, expected 200. Body: {r_alice.text}"

    # 5. Admin -> 200
    r_admin = client.request(method, path, headers=admin_headers, json=req_body)
    assert r_admin.status_code == 200, f"Admin accessing {path} returned {r_admin.status_code}, expected 200"


def test_delete_resume_ownership():
    """Test DELETE /api/v3/resumes/{resume_id} ownership rules."""
    path = f"/api/v3/resumes/{ALICE_RESUME_ID}"
    alice_headers = _create_auth_headers(ALICE_ID, "alice_owner_test@example.com", "user")
    bob_headers = _create_auth_headers(BOB_ID, "bob_owner_test@example.com", "user")
    demo_headers = _create_auth_headers(DEMO_ID, "demo@resii.com", "user")

    # 1. Unauthenticated -> 401
    r_unauth = client.delete(path)
    assert r_unauth.status_code == 401

    # 2. Bob -> 404
    r_bob = client.delete(path, headers=bob_headers)
    assert r_bob.status_code == 404
    assert r_bob.json().get("detail") == "Resume not found."

    # 3. Demo user -> 404
    r_demo = client.delete(path, headers=demo_headers)
    assert r_demo.status_code == 404

    # 4. Owner Alice -> 200
    r_alice = client.delete(path, headers=alice_headers)
    assert r_alice.status_code == 200


def test_primary_alias_strict_user_isolation():
    """
    Test that the 'primary' alias:
    1. Returns Alice's primary resume for Alice.
    2. Returns Bob's primary resume for Bob.
    3. Never leaks across users or resolves to a global unowned primary resume.
    """
    alice_headers = _create_auth_headers(ALICE_ID, "alice_owner_test@example.com", "user")
    bob_headers = _create_auth_headers(BOB_ID, "bob_owner_test@example.com", "user")

    r_alice = client.get("/api/v3/resumes/primary", headers=alice_headers)
    assert r_alice.status_code == 200
    alice_data = r_alice.json()
    assert alice_data["id"] == ALICE_RESUME_ID
    assert alice_data["user_id"] == ALICE_ID

    r_bob = client.get("/api/v3/resumes/primary", headers=bob_headers)
    assert r_bob.status_code == 200
    bob_data = r_bob.json()
    assert bob_data["id"] == BOB_RESUME_ID
    assert bob_data["user_id"] == BOB_ID

    # Unauthenticated -> 401
    r_unauth = client.get("/api/v3/resumes/primary")
    assert r_unauth.status_code == 401


def test_guard_all_resume_id_routes_protected():
    """
    Route Guard Regression Test:
    Scans app.routes for any route accepting {resume_id} or mentioning resume in path parameter.
    Verifies that every such route has require_owned_resume in its dependencies or is in an approved whitelist.
    """
    from api.ownership import require_owned_resume

    exempt_prefixes = [
        "/public/",
        "/docs",
        "/openapi.json",
        "/redoc",
    ]

    unprotected_routes = []
    total_checked = 0

    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue

        path = route.path
        if any(path.startswith(prefix) for prefix in exempt_prefixes):
            continue

        if "{resume_id}" in path:
            total_checked += 1
            # Check if require_owned_resume is in dependencies or endpoint params
            has_dep = any(d.dependency == require_owned_resume for d in route.dependencies)
            if not has_dep and hasattr(route, "dependant"):
                has_dep = any(
                    param_call.call == require_owned_resume
                    for param_call in route.dependant.dependencies
                )

            if not has_dep:
                unprotected_routes.append(f"{route.methods} {path}")

    assert not unprotected_routes, (
        f"Found {len(unprotected_routes)} route(s) with {{resume_id}} missing require_owned_resume dependency: "
        f"{unprotected_routes}"
    )
    assert total_checked > 0, "No routes with {resume_id} were found during route guard scan."
