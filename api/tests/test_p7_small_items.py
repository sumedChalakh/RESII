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


def test_constant_time_bytes_compare_digest_on_secrets():
    """Item A: verify CSRF, session signing, and OAuth state use hmac.compare_digest on bytes."""
    import hmac
    from api import security, google_auth
    from api.config import settings

    calls = []
    real_compare = hmac.compare_digest

    def spy_compare(a, b):
        calls.append((type(a), type(b)))
        return real_compare(a, b)

    with patch("api.security.hmac.compare_digest", side_effect=spy_compare), \
         patch("api.google_auth.hmac.compare_digest", side_effect=spy_compare):
        signed = security.sign_session_id("sess_abc", settings.SECRET_KEY)
        assert security.unsign_session_id(signed, settings.SECRET_KEY) == "sess_abc"
        tok = security.generate_csrf_token("sess_abc", settings.SECRET_KEY)
        assert security.verify_csrf_token(tok, "sess_abc", settings.SECRET_KEY) is True
        # Non-ASCII tokens must not crash hmac.compare_digest with TypeError
        assert security.verify_csrf_token("tökën_ünïcödé", "sess_abc", settings.SECRET_KEY) is False

        signed_state = security.sign_session_id("state_xyz", settings.SECRET_KEY)
        res = google_auth._verify_and_consume_state("state_xyz", cookie_state=signed_state)
        assert res is not None

    assert len(calls) >= 4
    assert all(a is bytes and b is bytes for a, b in calls)


def test_lifespan_starts_and_stops_scheduler():
    """Item E: FastAPI lifespan handler invokes start_scheduler_task on startup and stop_scheduler_task on shutdown."""
    import warnings
    from unittest.mock import AsyncMock

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", DeprecationWarning)
        with patch("api.jobs_engine.scheduler.start_scheduler_task") as mock_start, \
             patch("api.jobs_engine.scheduler.stop_scheduler_task", new_callable=AsyncMock) as mock_stop:
            with TestClient(app) as client:
                r = client.get("/api/health")
                assert r.status_code == 200
            mock_start.assert_called_once()
            mock_stop.assert_awaited_once()
    on_event_warnings = [w for w in caught if "on_event" in str(w.message)]
    assert not on_event_warnings


def test_utc_helper_and_no_utcnow_in_repo():
    """Item F: unified UTC helper returns tz-aware UTC and no utcnow() calls remain."""
    import ast
    import os
    from datetime import timezone
    from api.timeutil import utc_now, utc_now_iso

    dt = utc_now()
    assert dt.tzinfo == timezone.utc
    iso = utc_now_iso()
    assert iso.endswith("+00:00")

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    hits = []
    for sub in ("api", "scripts"):
        base = os.path.join(root, sub)
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in ("__pycache__", ".pytest_cache")]
            for fn in filenames:
                if fn.endswith(".py"):
                    fp = os.path.join(dirpath, fn)
                    txt = open(fp, "r", encoding="utf-8", errors="ignore").read()
                    tree = ast.parse(txt, filename=fp)
                    for node in ast.walk(tree):
                        if isinstance(node, ast.Attribute) and node.attr == "utcnow":
                            hits.append(f"{os.path.relpath(fp, root)}:{node.lineno}")
    assert not hits, f"Deprecated utcnow attributes found in: {hits}"


def test_stripe_webhook_idempotency_raw_body_and_events():
    """Item B: Stripe webhook verifies raw body+tolerance, deduplicates via stripe_events, handles failures & unknown events."""
    import json
    import sys
    import types
    import uuid
    from api.config import settings
    from api.db import SessionLocal
    from api.models import UserModel, UserBillingModel, StripeEventModel
    from api.repositories.business_data import invalidate_business_cache
    from api.timeutil import utc_now_iso

    uid = f"usr_wh_{uuid.uuid4().hex[:10]}"
    with SessionLocal() as db:
        db.add(UserModel(
            id=uid,
            email=f"{uid}@example.com",
            name="Webhook User",
            created_at=utc_now_iso(),
            password_hash="test_hash",
        ))
        db.commit()

    captured_calls = []

    class FakeWebhook:
        @staticmethod
        def construct_event(payload, sig_header, secret, tolerance=None):
            captured_calls.append({
                "is_bytes": isinstance(payload, (bytes, bytearray)),
                "sig": sig_header,
                "secret": secret,
                "tolerance": tolerance,
            })
            if sig_header == "bad_sig":
                raise ValueError("Invalid signature")
            return json.loads(payload.decode("utf-8"))

    fake_stripe = types.SimpleNamespace(api_key=None, Webhook=FakeWebhook)

    orig_secret = settings.billing.STRIPE_WEBHOOK_SECRET
    orig_key = settings.billing.STRIPE_SECRET_KEY
    orig_price_pro = settings.billing.STRIPE_PRICE_ID_PRO
    orig_tol = settings.billing.STRIPE_WEBHOOK_TOLERANCE_SECONDS
    event_ids = []

    try:
        settings.billing.STRIPE_WEBHOOK_SECRET = "whsec_test_secret_123"
        settings.billing.STRIPE_SECRET_KEY = "sk_test_key_123"
        settings.billing.STRIPE_PRICE_ID_PRO = "price_pro_test_123"
        settings.billing.STRIPE_WEBHOOK_TOLERANCE_SECONDS = 180
        invalidate_business_cache("plans")

        with patch.dict(sys.modules, {"stripe": fake_stripe}):
            with TestClient(app) as client:
                # 1. Invalid signature -> 400
                r_bad = client.post(
                    "/api/billing/webhook",
                    content=b"{}",
                    headers={"Stripe-Signature": "bad_sig"},
                )
                assert r_bad.status_code == 400

                # 2. checkout.session.completed upgrades tier + features + quotas, and replay is deduplicated
                evt1 = f"evt_{uuid.uuid4().hex[:12]}"
                event_ids.append(evt1)
                payload1 = json.dumps({
                    "id": evt1,
                    "type": "checkout.session.completed",
                    "data": {
                        "object": {
                            "client_reference_id": uid,
                            "line_items": {"data": [{"price": {"id": "price_pro_test_123"}}]},
                            "metadata": {"user_id": uid, "tier": "pro"},
                        }
                    },
                }).encode("utf-8")

                r1 = client.post("/api/billing/webhook", content=payload1, headers={"Stripe-Signature": "t=1,v1=ok"})
                assert r1.status_code == 200
                assert r1.json() == {"status": "processed", "event_id": evt1}

                r1_replay = client.post("/api/billing/webhook", content=payload1, headers={"Stripe-Signature": "t=1,v1=ok"})
                assert r1_replay.status_code == 200
                assert r1_replay.json() == {"status": "duplicate", "event_id": evt1}

                # Check DB state after checkout + replay
                with SessionLocal() as db:
                    ub = db.query(UserBillingModel).filter(UserBillingModel.user_id == uid).first()
                    assert ub is not None
                    assert ub.tier == "pro"
                    assert ub.status == "active"
                    assert ub.features  # populated from pro plan catalog
                    assert db.query(StripeEventModel).filter(StripeEventModel.event_id == evt1).count() == 1

                # 3. invoice.payment_failed -> past_due (keeps tier intact)
                evt2 = f"evt_{uuid.uuid4().hex[:12]}"
                event_ids.append(evt2)
                payload2 = json.dumps({
                    "id": evt2,
                    "type": "invoice.payment_failed",
                    "data": {"object": {"metadata": {"user_id": uid}}},
                }).encode("utf-8")
                r2 = client.post("/api/billing/webhook", content=payload2, headers={"Stripe-Signature": "t=2,v1=ok"})
                assert r2.status_code == 200
                assert r2.json() == {"status": "processed", "event_id": evt2}
                with SessionLocal() as db:
                    ub = db.query(UserBillingModel).filter(UserBillingModel.user_id == uid).first()
                    assert ub.status == "past_due"
                    assert ub.tier == "pro"

                # 4. Unhandled event type -> 200 ignored & recorded once
                evt3 = f"evt_{uuid.uuid4().hex[:12]}"
                event_ids.append(evt3)
                payload3 = json.dumps({
                    "id": evt3,
                    "type": "payment_intent.created",
                    "data": {"object": {"id": "pi_123"}},
                }).encode("utf-8")
                r3 = client.post("/api/billing/webhook", content=payload3, headers={"Stripe-Signature": "t=3,v1=ok"})
                assert r3.status_code == 200
                assert r3.json() == {"status": "ignored", "event_id": evt3}

        assert len(captured_calls) >= 4
        assert all(c["is_bytes"] for c in captured_calls)
        assert all(c["tolerance"] == 180 for c in captured_calls)
    finally:
        settings.billing.STRIPE_WEBHOOK_SECRET = orig_secret
        settings.billing.STRIPE_SECRET_KEY = orig_key
        settings.billing.STRIPE_PRICE_ID_PRO = orig_price_pro
        settings.billing.STRIPE_WEBHOOK_TOLERANCE_SECONDS = orig_tol
        invalidate_business_cache("plans")
        with SessionLocal() as db:
            if event_ids:
                db.query(StripeEventModel).filter(StripeEventModel.event_id.in_(event_ids)).delete(synchronize_session=False)
            db.query(UserBillingModel).filter(UserBillingModel.user_id == uid).delete()
            db.query(UserModel).filter(UserModel.id == uid).delete()
            db.commit()


def test_job_source_attribution_fields_and_url_safety():
    """Item C: /api/jobs endpoints expose source_display_name and safe source_attribution_url back-links."""
    import uuid
    from api.db import SessionLocal
    from api.models import JobListingModel
    from api.timeutil import utc_now_iso

    now_iso = utc_now_iso()
    ids = []
    try:
        with SessionLocal() as db:
            fixtures = [
                ("adzuna", "https://www.adzuna.in/jobs/details/12345", "Adzuna", "https://www.adzuna.in"),
                ("arbeitnow", "https://www.arbeitnow.com/jobs/python-dev", "Arbeitnow", "https://www.arbeitnow.com"),
                ("remotive", "https://remotive.com/remote-jobs/software-dev/999", "Remotive", "https://remotive.com/remote-jobs/software-dev/999"),
                ("smartrecruiters", "https://jobs.smartrecruiters.com/Acme/123", "SmartRecruiters", "https://jobs.smartrecruiters.com/Acme/123"),
                ("jobicy", "javascript:alert(1)", "Jobicy", None),
            ]
            created = []
            for idx, (src, src_url, expected_label, expected_attr) in enumerate(fixtures):
                jid = f"job_attr_{uuid.uuid4().hex[:10]}_{idx}"
                ids.append(jid)
                db.add(JobListingModel(
                    id=jid,
                    external_job_id=jid,
                    company_name="AttrCo",
                    source_name=src,
                    source_job_url=src_url,
                    job_title=f"Engineer {idx}",
                    description="Python FastAPI SQL",
                    location="Remote",
                    country="Global",
                    workplace_type="remote",
                    employment_type="full_time",
                    experience_level="mid",
                    posted_at=now_iso,
                    application_url=src_url,
                    is_active=True,
                    verification_status="verified",
                    first_seen_at=now_iso,
                    last_seen_at=now_iso,
                    last_verified_at=now_iso,
                    created_at=now_iso,
                    updated_at=now_iso,
                ))
                created.append((jid, expected_label, expected_attr))
            db.commit()

        with TestClient(app) as client:
            for jid, expected_label, expected_attr in created:
                r = client.get(f"/api/jobs/detail/{jid}")
                assert r.status_code == 200
                job_data = r.json()["job"]
                assert job_data["source_display_name"] == expected_label
                assert job_data["source_attribution_url"] == expected_attr
    finally:
        with SessionLocal() as db:
            if ids:
                db.query(JobListingModel).filter(JobListingModel.id.in_(ids)).delete(synchronize_session=False)
                db.commit()


def test_dockerfiles_and_compose_hardening():
    """Item D: Dockerfiles use non-root USER + HEALTHCHECK; Compose stacks cover all services cleanly."""
    import os
    import yaml

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for rel_df in ("api/Dockerfile", "web/Dockerfile", "marketing/Dockerfile"):
        txt = open(os.path.join(root, rel_df), "r", encoding="utf-8").read()
        assert "USER " in txt and "USER root" not in txt, f"{rel_df} missing non-root USER"
        assert "HEALTHCHECK " in txt, f"{rel_df} missing HEALTHCHECK"

    for rel_cmp, expected_services in (
        ("docker-compose.yml", {"caddy", "api", "web", "marketing"}),
        ("infra/docker-compose.yml", {"caddy", "api", "web", "marketing", "postgres", "redis"}),
    ):
        raw = open(os.path.join(root, rel_cmp), "r", encoding="utf-8").read()
        assert "resii.local" not in raw, f"{rel_cmp} still contains hardcoded resii.local"
        data = yaml.safe_load(raw)
        services = data.get("services", {})
        assert expected_services.issubset(set(services.keys())), f"{rel_cmp} missing services"
        for name, svc in services.items():
            assert "healthcheck" in svc, f"{rel_cmp}:{name} missing healthcheck"
            assert svc.get("restart") == "unless-stopped", f"{rel_cmp}:{name} missing restart policy"


def test_single_port_source_consistency():
    """Item G: dev:api and runtime entrypoints must agree on default API port 8100 (never 8000) and read env/config."""
    import json
    import os

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    pkg = json.load(open(os.path.join(root, "package.json"), "r", encoding="utf-8"))
    dev_api = pkg["scripts"]["dev:api"]
    assert "8000" not in dev_api
    assert "settings.urls.PORT" in dev_api

    dockerfile_txt = open(os.path.join(root, "api/Dockerfile"), "r", encoding="utf-8").read()
    assert "--port 8000" not in dockerfile_txt
    assert "${PORT:-8100}" in dockerfile_txt

    vite_txt = open(os.path.join(root, "web/vite.config.ts"), "r", encoding="utf-8").read()
    assert ":8000" not in vite_txt
    assert "8100" in vite_txt
    assert "WEB_PORT" in vite_txt


def test_no_per_request_cookies_in_tests():
    """Item I: prevent reintroducing deprecated per-request cookies= kwargs on HTTP client calls."""
    import ast
    import os

    tests_dir = os.path.dirname(os.path.abspath(__file__))
    http_verbs = {"get", "post", "put", "delete", "patch", "options", "head"}
    offenders = []
    for fn in sorted(os.listdir(tests_dir)):
        if not fn.endswith(".py"):
            continue
        fp = os.path.join(tests_dir, fn)
        txt = open(fp, "r", encoding="utf-8").read()
        tree = ast.parse(txt, filename=fp)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in http_verbs:
                if any(kw.arg == "cookies" for kw in node.keywords):
                    offenders.append(f"{fn}:{node.lineno}")
    assert not offenders, f"Per-request cookies= calls found: {offenders}"



