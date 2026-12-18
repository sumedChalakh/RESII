import datetime
import email.utils
import os
import sqlite3
import uuid
from typing import List

import httpx
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text

from api.config import BASE_DIR, settings
from api.db import SessionLocal
from api.jobs_engine.connectors.greenhouse import GreenhouseConnector
from api.jobs_engine.connectors.smartrecruiters import SmartRecruitersConnector
from api.jobs_engine.dedup import (
    compute_description_containment,
    deduplicate_job_listings,
    extract_ats_requisition_key,
    normalize_application_url,
    normalize_company_name,
    normalize_title_for_dedup,
    restore_dedup_merge,
)
from api.jobs_engine.search import get_search_backend, parse_search_query
from api.jobs_engine.service import JobDiscoveryService
from api.main import app
from api.models import (
    CompanyRegistryModel,
    JobApplicationModel,
    JobDedupAuditModel,
    JobListingModel,
    JobSyncLogModel,
    UserModel,
)
from api.rate_limiter import limiter
from api.security import generate_csrf_token, hash_password, unsign_session_id


def _make_listing(
    *,
    job_id: str,
    source_name: str,
    ext_id: str,
    company: str,
    title: str,
    location: str,
    city=None,
    country: str = "United Kingdom",
    workplace_type: str = "on_site",
    app_url: str,
    description: str,
    posted_at: str = "2026-12-15T00:00:00Z",
    salary_min=None,
    salary_max=None,
) -> JobListingModel:
    return JobListingModel(
        id=job_id,
        external_job_id=ext_id,
        source_name=source_name,
        source_job_url=app_url,
        company_name=company,
        company_website="https://example.com",
        job_title=title,
        department="Engineering",
        description=description,
        location=location,
        city=city,
        country=country,
        workplace_type=workplace_type,
        employment_type="full_time",
        experience_level="mid",
        salary_min=salary_min,
        salary_max=salary_max,
        required_skills=["Python"],
        preferred_skills=[],
        normalized_skills=["Python"],
        functions=["AI_ML"],
        industries=["AI_ML"],
        posted_at=posted_at,
        application_url=app_url,
        is_active=True,
        verification_status="verified",
        first_seen_at=posted_at,
        last_seen_at=posted_at,
        last_verified_at=posted_at,
        created_at=posted_at,
        updated_at=posted_at,
    )


def _create_user_client(role: str = "user"):
    uid = f"usr_p5_{role}_{uuid.uuid4().hex[:6]}"
    email = f"{uid}@test.com"
    with SessionLocal() as db:
        u = UserModel(
            id=uid,
            email=email,
            name=f"P5 {role}",
            role=role,
            created_at="2026-12-01T00:00:00Z",
            entitlements=["job_search"] + (["admin"] if role == "admin" else []),
            password_hash=hash_password("TestPass123!"),
        )
        db.add(u)
        db.commit()

    limiter.reset()
    anon = TestClient(app)
    r = anon.post("/api/auth/login", json={"email": email, "password": "TestPass123!"})
    assert r.status_code == 200
    limiter.reset()
    cookie = r.cookies.get("resii_session")
    sid = unsign_session_id(cookie, settings.SECRET_KEY)
    csrf = generate_csrf_token(sid, settings.SECRET_KEY)
    return TestClient(app, cookies={"resii_session": cookie}), csrf, uid


def test_url_normalization_and_identity_extraction():
    u1 = "https://www.jobs.lever.co/spotify/bc70c9af-212e-48d5-b00b-eab26e4c0658/apply?utm_source=linkedin&lever-source=feed#top"
    u2 = "http://jobs.lever.co/spotify/bc70c9af-212e-48d5-b00b-eab26e4c0658/"
    assert normalize_application_url(u1) == normalize_application_url(u2)
    assert normalize_application_url("https://example.com/") == ""

    gh1 = "https://www.okta.com/company/careers/opportunity/8161278?gh_jid=8161278&gh_src=abcd"
    gh2 = "https://okta.com/company/careers/opportunity/8161278?gh_jid=8161278&utm_medium=social"
    assert normalize_application_url(gh1) == normalize_application_url(gh2)
    assert extract_ats_requisition_key(gh1) == "greenhouse:8161278"
    assert extract_ats_requisition_key(u1) == "lever:bc70c9af-212e-48d5-b00b-eab26e4c0658"

    assert normalize_company_name("Acme Labs, Inc.") == "acme labs"
    assert normalize_title_for_dedup("AI Engineer (m/f/d) & RAG") == "ai engineer and rag"


def test_cross_source_dedup_dry_run_apply_idempotent_and_false_positive_safety():
    shared_body = (
        "We design consumer machine learning platform experiences end to end, partnering across "
        "recommendation systems, feature pipelines, distributed model serving, and personalization infrastructure "
        "at global streaming scale for hundreds of millions of daily active listeners."
    )
    okta_body_a = (
        "Secure every identity across cloud APIs. Team Alpha focuses on zero-trust authentication tokens, "
        "SAML assertions, federation protocols, and cryptographic key rotation services in Bengaluru."
    )
    okta_body_b = (
        "Secure every identity across cloud APIs. Team Beta focuses on multi-region analytics ingestion, "
        "real-time threat anomaly detection, Kubernetes operators, and audit streaming pipelines in Bengaluru."
    )

    uid = f"usr_app_{uuid.uuid4().hex[:6]}"
    sfx = uuid.uuid4().hex[:6]
    ids = {
        "sp_lev": f"p5_sp_lev_{sfx}",
        "sp_arb": f"p5_sp_arb_{sfx}",
        "gh_url": f"p5_gh_url_{sfx}",
        "dir_url": f"p5_dir_url_{sfx}",
        "sp_sthlm": f"p5_sp_se_{sfx}",
        "sp_nyc": f"p5_sp_ny_{sfx}",
        "okta_1": f"p5_okta_1_{sfx}",
        "okta_2": f"p5_okta_2_{sfx}",
    }

    assert compute_description_containment(shared_body, f"Hiring Spotlight! {shared_body} Apply via Arbeitnow.") >= 0.75

    app_id = f"app_p5_{sfx}"
    with SessionLocal() as db:
      try:
        get_search_backend(db).ensure_schema(db)
        db.add(UserModel(
            id=uid,
            email=f"{uid}@test.com",
            name="Applicant",
            role="user",
            created_at="2026-12-01T00:00:00Z",
            entitlements=["job_search"],
            password_hash=hash_password("Pass123!"),
        ))

        listings = [
            # True cross-source duplicate: Lever vs Arbeitnow
            _make_listing(
                job_id=ids["sp_lev"],
                source_name="lever",
                ext_id=f"lev_{sfx}",
                company="Spotify",
                title="Senior ML Manager - Content",
                location="London",
                city="London",
                country="United Kingdom",
                app_url=f"https://jobs.lever.co/spotify/uuid-{sfx}/apply",
                description=shared_body,
            ),
            _make_listing(
                job_id=ids["sp_arb"],
                source_name="arbeitnow",
                ext_id=f"arb_{sfx}",
                company="Spotify",
                title="Senior ML Manager - Content",
                location="London, UK",
                city="London",
                country="United Kingdom",
                app_url=f"https://www.arbeitnow.co.uk/jobs/spotify/ml-mgr-{sfx}",
                description=f"Posted on Arbeitnow. {shared_body} Equal opportunity employer.",
                salary_min=140000.0,
                salary_max=170000.0,
            ),
            # True canonical URL duplicate with different tracking params
            _make_listing(
                job_id=ids["gh_url"],
                source_name="greenhouse",
                ext_id=f"gh_u_{sfx}",
                company="Stripe",
                title="AI Platform Engineer",
                location="Remote - US",
                country="United States",
                workplace_type="remote",
                app_url=f"https://boards.greenhouse.io/stripe/jobs/999{sfx}?gh_src=abc",
                description="Build core AI gateway services.",
            ),
            _make_listing(
                job_id=ids["dir_url"],
                source_name="direct",
                ext_id=f"dir_u_{sfx}",
                company="Stripe",
                title="AI Platform Engineer",
                location="Remote - US",
                country="United States",
                workplace_type="remote",
                app_url=f"https://boards.greenhouse.io/stripe/jobs/999{sfx}?utm_source=x&ref=li",
                description="Build core AI gateway services.",
            ),
            # False-positive protection 1: Same company & title, DIFFERENT cities (Stockholm vs New York)
            _make_listing(
                job_id=ids["sp_sthlm"],
                source_name="lever",
                ext_id=f"lev_se_{sfx}",
                company="Spotify",
                title="Machine Learning Engineering Manager II",
                location="Stockholm",
                city="Stockholm",
                country="Sweden",
                app_url=f"https://jobs.lever.co/spotify/se-{sfx}",
                description=shared_body,
            ),
            _make_listing(
                job_id=ids["sp_nyc"],
                source_name="arbeitnow",
                ext_id=f"arb_ny_{sfx}",
                company="Spotify",
                title="Machine Learning Engineering Manager II",
                location="New York, NY",
                city="New York",
                country="United States",
                app_url=f"https://www.arbeitnow.com/jobs/spotify/ny-{sfx}",
                description=shared_body,
            ),
            # False-positive protection 2: Same company, title, city, AND SAME ATS (distinct requisitions!)
            _make_listing(
                job_id=ids["okta_1"],
                source_name="greenhouse",
                ext_id=f"8161{sfx}",
                company="Okta",
                title="Staff Software Engineer",
                location="Bengaluru, India",
                city="Bengaluru",
                country="India",
                app_url=f"https://okta.com/careers/8161{sfx}?gh_jid=8161{sfx}",
                description=okta_body_a,
            ),
            _make_listing(
                job_id=ids["okta_2"],
                source_name="greenhouse",
                ext_id=f"8220{sfx}",
                company="Okta",
                title="Staff Software Engineer",
                location="Bengaluru, India",
                city="Bengaluru",
                country="India",
                app_url=f"https://okta.com/careers/8220{sfx}?gh_jid=8220{sfx}",
                description=okta_body_b,
            ),
        ]
        db.add_all(listings)
        # Attach a JobApplicationModel record to verify history preservation
        db.add(JobApplicationModel(
            id=app_id,
            user_id=uid,
            job_id=ids["sp_lev"],
            title="Senior ML Manager - Content",
            company="Spotify",
            location="London",
            stage="applied",
            applied_date="2026-12-16",
            created_at="2026-12-16T00:00:00Z",
        ))
        db.commit()

        # 1. Dry-run makes zero mutations
        dry = deduplicate_job_listings(db, dry_run=True)
        assert dry["duplicate_groups"] >= 2
        assert dry["duplicates_merged"] == 0
        assert db.query(JobListingModel).filter(JobListingModel.id == ids["sp_arb"]).first().is_active is True

        # 2. Apply merges confirmed groups, preserves ATS winners, backfills metadata & provenance
        res1 = deduplicate_job_listings(db, dry_run=False)
        assert res1["duplicates_merged"] >= 2

        sp_winner = db.query(JobListingModel).filter(JobListingModel.id == ids["sp_lev"]).first()
        sp_loser = db.query(JobListingModel).filter(JobListingModel.id == ids["sp_arb"]).first()
        assert sp_winner.is_active is True
        # Salary metadata enriched from aggregator onto ATS winner
        assert sp_winner.salary_min == 140000.0
        prov_sources = {p["source_name"] for p in sp_winner.source_provenance}
        assert {"lever", "arbeitnow"}.issubset(prov_sources)
        assert sp_loser is not None  # Never hard-deleted!
        assert sp_loser.is_active is False
        assert sp_loser.canonical_job_id == sp_winner.id
        assert sp_loser.verification_status == "duplicate_merged"

        # Canonical URL duplicate merged
        gh_w = db.query(JobListingModel).filter(JobListingModel.id == ids["gh_url"]).first()
        dir_l = db.query(JobListingModel).filter(JobListingModel.id == ids["dir_url"]).first()
        assert gh_w.is_active is True and dir_l.is_active is False
        assert dir_l.canonical_job_id == gh_w.id

        # False-positive protections kept ALL valid distinct jobs active
        for keep_id in (ids["sp_sthlm"], ids["sp_nyc"], ids["okta_1"], ids["okta_2"]):
            assert db.query(JobListingModel).filter(JobListingModel.id == keep_id).first().is_active is True

        # User application history preserved completely intact
        app_row = db.query(JobApplicationModel).filter(JobApplicationModel.id == app_id).first()
        assert app_row is not None and app_row.stage == "applied"

        # 3. Idempotent second run merges 0 additional rows
        res2 = deduplicate_job_listings(db, dry_run=False)
        assert res2["duplicates_merged"] == 0
      finally:
        db.rollback()
        db.query(JobApplicationModel).filter(JobApplicationModel.id == app_id).delete(synchronize_session=False)
        db.query(JobListingModel).filter(JobListingModel.id.in_(list(ids.values()))).delete(synchronize_session=False)
        db.query(UserModel).filter(UserModel.id == uid).delete(synchronize_session=False)
        db.commit()


def test_write_time_ingestion_dedup_and_connector_health_metrics(monkeypatch):
    sfx = uuid.uuid4().hex[:6]
    gh_id = f"p5_wt_gh_{sfx}"
    body = (
        "Architect distributed vector search pipelines and hybrid retrieval systems using Rust and Python "
        "with high throughput low latency SLAs across multi-region clusters."
    )

    with SessionLocal() as db:
        get_search_backend(db).ensure_schema(db)
        db.add(_make_listing(
            job_id=gh_id,
            source_name="greenhouse",
            ext_id=f"gh_{sfx}",
            company="Elastic",
            title="Senior Vector Search Engineer",
            location="Remote, Germany",
            country="Germany",
            workplace_type="remote",
            app_url=f"https://boards.greenhouse.io/elastic/jobs/777{sfx}",
            description=body,
        ))
        db.commit()

        # Test HTTP 429 Retry-After tracking on BaseJobConnector
        conn = GreenhouseConnector(max_retries=2)
        calls = {"n": 0}

        def fake_bounded(method, url, params=None, headers=None, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return httpx.Response(429, headers={"Retry-After": "0.01"})
            return httpx.Response(200, json={"jobs": []})

        monkeypatch.setattr(conn, "_execute_bounded_request", fake_bounded)
        resp = conn._safe_get("https://boards-api.greenhouse.io/v1/boards/demo/jobs")
        assert resp.status_code == 200
        tel = conn.get_telemetry()
        assert tel["rate_limit_responses"] == 1
        assert tel["retry_count"] == 1

        # Test write-time cross-source deduplication during sync_arbeitnow_feed
        svc = JobDiscoveryService()
        monkeypatch.setattr(
            svc.arbeitnow,
            "fetch_jobs",
            lambda page=1: [{
                "slug": f"elastic-vec-{sfx}",
                "company_name": "Elastic",
                "title": "Senior Vector Search Engineer",
                "description": f"Via Arbeitnow. {body}",
                "remote": True,
                "url": f"https://www.arbeitnow.com/jobs/elastic-vec-{sfx}",
                "tags": ["Python", "Rust"],
                "job_types": ["Full Time"],
                "location": "Germany",
                "created_at": 1765000000,
            }] if page == 1 else [],
        )
        sync_res = svc.sync_arbeitnow_feed(db, pages=1)
        assert sync_res["status"] == "success"
        assert sync_res["fetched"] == 1
        assert sync_res["inserted"] == 0
        assert sync_res["duplicates_detected"] == 1

        # Provenance preserved on existing greenhouse record without inserting duplicate
        gh_row = db.query(JobListingModel).filter(JobListingModel.id == gh_id).first()
        assert {p["source_name"] for p in gh_row.source_provenance} >= {"greenhouse", "arbeitnow"}

        latest_log = (
            db.query(JobSyncLogModel)
            .filter(JobSyncLogModel.source_name == "arbeitnow")
            .order_by(JobSyncLogModel.started_at.desc())
            .first()
        )
        assert latest_log is not None
        assert latest_log.duplicates_detected >= 1

    # Admin endpoints check vs regular user 403
    user_client, _, _ = _create_user_client(role="user")
    assert user_client.get("/api/jobs/connectors/health").status_code == 403

    admin_client, csrf, _ = _create_user_client(role="admin")
    h_resp = admin_client.get("/api/jobs/connectors/health")
    assert h_resp.status_code == 200
    health_data = h_resp.json()
    assert len(health_data["connectors"]) == 10
    arb = next(c for c in health_data["connectors"] if c["source_name"] == "arbeitnow")
    assert arb["duplicates_detected"] >= 1

    d_resp = admin_client.post("/api/jobs/dedup", params={"dry_run": True}, headers={"X-CSRF-Token": csrf})
    assert d_resp.status_code == 200
    assert d_resp.json()["dry_run"] is True

    with SessionLocal() as db:
        db.query(JobListingModel).filter(JobListingModel.id == gh_id).delete(synchronize_session=False)
        db.commit()


def test_dedup_merge_reversibility_and_post_merge_edit_preservation():
    sfx = uuid.uuid4().hex[:6]
    w_id = f"p5_rev_w_{sfx}"
    l_id = f"p5_rev_l_{sfx}"
    uid = f"usr_rev_{sfx}"
    app_id = f"app_rev_{sfx}"
    body = (
        "Build resilient search ranking pipelines and distributed indexing workflows across petabyte-scale "
        "job corpus using Python, SQLite FTS5, and low-latency microservices."
    )

    with SessionLocal() as db:
      try:
        get_search_backend(db).ensure_schema(db)
        db.add(UserModel(
            id=uid,
            email=f"{uid}@test.com",
            name="Reversible User",
            role="admin",
            created_at="2026-12-01T00:00:00Z",
            entitlements=["job_search", "admin"],
            password_hash=hash_password("Pass123!"),
        ))
        winner = _make_listing(
            job_id=w_id,
            source_name="lever",
            ext_id=f"lev_rev_{sfx}",
            company="ReversibleCorp",
            title="Search Ranking Engineer",
            location="Bengaluru, India",
            city="Bengaluru",
            country="India",
            app_url=f"https://jobs.lever.co/reversible/{sfx}",
            description=body,
            salary_min=None,
            salary_max=None,
        )
        loser = _make_listing(
            job_id=l_id,
            source_name="arbeitnow",
            ext_id=f"arb_rev_{sfx}",
            company="ReversibleCorp",
            title="Search Ranking Engineer",
            location="Bengaluru, India",
            city="Bengaluru",
            country="India",
            app_url=f"https://www.arbeitnow.com/jobs/rev-{sfx}",
            description=f"Featured listing. {body}",
            salary_min=2200000.0,
            salary_max=3000000.0,
        )
        loser.verification_status = "unverified"
        db.add_all([winner, loser])
        # Application attached to loser BEFORE merge must stay intact & exclude canonical winner
        db.add(JobApplicationModel(
            id=app_id,
            user_id=uid,
            job_id=w_id,
            title="Search Ranking Engineer",
            company="ReversibleCorp",
            location="Bengaluru, India",
            stage="applied",
            applied_date="2026-12-16",
            created_at="2026-12-16T00:00:00Z",
        ))
        db.commit()

        # 1. Apply merge & check audit snapshot
        merge_res = deduplicate_job_listings(db, dry_run=False)
        batch_id = merge_res["merge_batch_id"]
        assert batch_id and merge_res["duplicates_merged"] >= 1

        audit = db.query(JobDedupAuditModel).filter(
            JobDedupAuditModel.merge_batch_id == batch_id,
            JobDedupAuditModel.loser_id == l_id,
        ).first()
        assert audit is not None
        assert audit.status == "applied"
        assert audit.loser_prev_is_active is True
        assert audit.loser_prev_verification_status == "unverified"
        assert audit.winner_prev_snapshot["salary_min"] is None
        assert audit.winner_post_snapshot["salary_min"] == 2200000.0

        db.refresh(winner)
        db.refresh(loser)
        assert loser.is_active is False and loser.verification_status == "duplicate_merged"
        assert winner.salary_min == 2200000.0

        # FTS5 + trigram removed loser, retained winner
        assert db.execute(text("SELECT COUNT(*) FROM job_listings_fts WHERE job_id = :jid"), {"jid": l_id}).scalar() == 0
        assert db.execute(text("SELECT COUNT(*) FROM job_listings_trigram WHERE job_id = :jid"), {"jid": l_id}).scalar() == 0

        # 2. Simulate legitimate post-merge manual edit on winner.description
        winner.description = "Custom post-merge recruiter edit that must not be clobbered."
        db.commit()

        # 3. Restore merge and verify pre-merge values + preserved post-merge edit
        rev = restore_dedup_merge(db, merge_batch_id=batch_id)
        assert rev["status"] == "restored"
        assert rev["restored_count"] >= 1
        assert rev["winner_fields_preserved"] >= 1

        db.refresh(winner)
        db.refresh(loser)
        db.refresh(audit)
        assert audit.status == "reverted" and audit.reverted_at is not None
        assert loser.is_active is True
        assert loser.verification_status == "unverified"
        assert loser.canonical_job_id is None
        assert winner.salary_min is None
        assert winner.description == "Custom post-merge recruiter edit that must not be clobbered."

        # FTS5 + trigram automatically restored loser
        assert db.execute(text("SELECT COUNT(*) FROM job_listings_fts WHERE job_id = :jid"), {"jid": l_id}).scalar() == 1
        assert db.execute(text("SELECT COUNT(*) FROM job_listings_trigram WHERE job_id = :jid"), {"jid": l_id}).scalar() == 1
        assert db.query(JobApplicationModel).filter(JobApplicationModel.id == app_id).first() is not None
      finally:
        db.rollback()
        db.query(JobDedupAuditModel).filter(JobDedupAuditModel.loser_id == l_id).delete(synchronize_session=False)
        db.query(JobApplicationModel).filter(JobApplicationModel.id == app_id).delete(synchronize_session=False)
        db.query(JobListingModel).filter(JobListingModel.id.in_([w_id, l_id])).delete(synchronize_session=False)
        db.query(UserModel).filter(UserModel.id == uid).delete(synchronize_session=False)
        db.commit()


def test_smartrecruiters_pagination_detail_enrichment_and_skip_unchanged(monkeypatch):
    sfx = uuid.uuid4().hex[:6]
    comp_id = f"comp_sr_{sfx}"
    token = f"srtest_{sfx}"

    with SessionLocal() as db:
      try:
        get_search_backend(db).ensure_schema(db)
        comp = CompanyRegistryModel(
            id=comp_id,
            name="SR Test Corp",
            ats_provider="smartrecruiters",
            ats_board_token=token,
            career_page_url=f"https://careers.smartrecruiters.com/{token}",
            website_url="https://srtest.example.com",
            country="India",
            status="active",
            is_active=True,
            created_at="2026-12-01T00:00:00Z",
            updated_at="2026-12-01T00:00:00Z",
        )
        db.add(comp)
        db.commit()

        svc = JobDiscoveryService()
        detail_calls: List[str] = []

        def fake_sr_request(method, url, params=None, headers=None, timeout=None):
            req_obj = httpx.Request(method, url, params=params)
            if url.endswith("/postings"):
                off = int((params or {}).get("offset", 0))
                if off == 0:
                    return httpx.Response(200, request=req_obj, json={
                        "totalFound": 3,
                        "content": [
                            {
                                "id": f"p1_{sfx}",
                                "name": "AI Platform Engineer",
                                "releasedDate": "2026-12-10T00:00:00Z",
                                "location": {"city": "Bengaluru", "country": "in", "remote": False, "hybrid": True},
                                "department": {"label": "AI"},
                            },
                            {
                                "id": f"p2_{sfx}",
                                "name": "Data Platform Intern",
                                "releasedDate": "2026-12-11T00:00:00Z",
                                "location": {"city": "Pune", "country": "in", "remote": False},
                                "typeOfEmployment": {"id": "internship", "label": "Internship"},
                            },
                        ],
                    })
                return httpx.Response(200, request=req_obj, json={
                    "totalFound": 3,
                    "content": [
                        {
                            "id": f"p3_{sfx}",
                            "name": "Cloud SRE",
                            "releasedDate": "2026-12-12T00:00:00Z",
                            "location": {"city": "Mumbai", "country": "in", "remote": True},
                        }
                    ],
                })
            # Detail endpoints
            pid = url.rsplit("/", 1)[-1]
            detail_calls.append(pid)
            if pid == f"p1_{sfx}":
                return httpx.Response(200, request=req_obj, json={
                    "jobAd": {
                        "sections": {
                            "jobDescription": {"title": "Role", "text": "<p>Build LLM inference pipelines using Python, PyTorch, and Kubernetes at enterprise scale with high reliability.</p>"},
                            "qualifications": {"title": "Requirements", "text": "<ul><li>PostgreSQL</li><li>FastAPI</li></ul>"},
                        }
                    }
                })
            if pid == f"p2_{sfx}":
                return httpx.Response(200, request=req_obj, json={
                    "jobAd": {
                        "sections": {
                            "jobDescription": {"title": "Internship", "text": "<p>Work with dbt, Apache Spark, and Python ETL pipelines in our Bengaluru/Pune analytics team for six months.</p>"},
                        }
                    }
                })
            # Simulate unavailable detail (404) for p3 -> must gracefully use synthesized fallback
            return httpx.Response(404, request=req_obj)

        monkeypatch.setattr(svc.smart, "_execute_bounded_request", fake_sr_request)

        # Force page limit=2 via fetch_jobs wrapper to test pagination across 2 pages
        orig_fetch = svc.smart.fetch_jobs
        monkeypatch.setattr(svc.smart, "fetch_jobs", lambda **kw: orig_fetch(limit=2, **{k: v for k, v in kw.items() if k != "limit"}))

        res1 = svc.sync_company(db, comp)
        assert res1["status"] == "success"
        assert res1["fetched"] == 3
        assert res1["inserted"] == 3
        assert set(detail_calls) == {f"p1_{sfx}", f"p2_{sfx}", f"p3_{sfx}"}

        p1_row = db.query(JobListingModel).filter(JobListingModel.external_job_id == f"p1_{sfx}").first()
        p3_row = db.query(JobListingModel).filter(JobListingModel.external_job_id == f"p3_{sfx}").first()
        assert "PyTorch" in p1_row.description and "Kubernetes" in p1_row.required_skills
        assert "SR Test Corp" in p3_row.description

        # Second sync with unchanged releasedDate: MUST skip detail refetch for p1 & p2!
        detail_calls.clear()
        res2 = svc.sync_company(db, comp)
        assert res2["status"] == "success"
        assert res2["updated"] == 3
        assert f"p1_{sfx}" not in detail_calls and f"p2_{sfx}" not in detail_calls
        db.refresh(p1_row)
        assert "PyTorch" in p1_row.description

        # Partial pagination failure on page 2 returns page 1 jobs cleanly with telemetry error
        sr_partial = SmartRecruitersConnector(max_retries=0)

        def fake_partial(method, url, params=None, headers=None, timeout=None):
            req_obj = httpx.Request(method, url, params=params)
            off = int((params or {}).get("offset", 0))
            if off == 0:
                return httpx.Response(200, request=req_obj, json={
                    "totalFound": 4,
                    "content": [{"id": "pg1_a", "name": "Job A", "location": {"country": "in"}}],
                })
            return httpx.Response(503, request=req_obj)

        monkeypatch.setattr(sr_partial, "_execute_bounded_request", fake_partial)
        partial_jobs = sr_partial.fetch_jobs("tok", limit=1, fetch_details=False)
        assert len(partial_jobs) == 1 and partial_jobs[0]["id"] == "pg1_a"
        assert sr_partial.get_telemetry()["error_count"] >= 1
      finally:
        db.rollback()
        db.query(JobListingModel).filter(JobListingModel.company_id == comp_id).delete(synchronize_session=False)
        db.query(JobSyncLogModel).filter(JobSyncLogModel.company_id == comp_id).delete(synchronize_session=False)
        db.query(CompanyRegistryModel).filter(CompanyRegistryModel.id == comp_id).delete(synchronize_session=False)
        db.commit()


def test_connector_reliability_edge_cases_and_failure_isolation(monkeypatch):
    # 1. HTTP-date Retry-After, 5xx, Timeout, and Malformed JSON telemetry on BaseJobConnector
    conn = GreenhouseConnector(max_retries=1)
    future_http_date = email.utils.format_datetime(
        datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=0.1)
    )
    seq = [
        httpx.Response(429, headers={"Retry-After": future_http_date}, request=httpx.Request("GET", "https://boards-api.greenhouse.io/v1/boards/demo/jobs")),
        httpx.Response(502, request=httpx.Request("GET", "https://boards-api.greenhouse.io/v1/boards/demo/jobs")),
    ]
    monkeypatch.setattr(conn, "_execute_bounded_request", lambda *a, **kw: seq.pop(0))
    resp = conn._safe_get("https://boards-api.greenhouse.io/v1/boards/demo/jobs")
    assert resp.status_code == 502
    assert conn.get_telemetry()["rate_limit_responses"] == 1
    assert conn.get_telemetry()["retry_count"] == 1
    assert conn.get_telemetry()["error_count"] >= 1

    # Timeout raises cleanly after bounded retry
    conn_to = GreenhouseConnector(max_retries=1)
    def raise_to(*a, **kw):
        raise httpx.ReadTimeout("simulated timeout")
    monkeypatch.setattr(conn_to, "_execute_bounded_request", raise_to)
    try:
        conn_to._safe_get("https://boards-api.greenhouse.io/v1/boards/demo/jobs")
        assert False, "Expected ReadTimeout"
    except httpx.TimeoutException:
        assert conn_to.get_telemetry()["retry_count"] == 1
        assert conn_to.get_telemetry()["error_count"] == 1

    # Malformed JSON handled cleanly
    conn_bad = GreenhouseConnector(max_retries=0)
    monkeypatch.setattr(
        conn_bad,
        "_execute_bounded_request",
        lambda *a, **kw: httpx.Response(200, content=b"{not-json", request=httpx.Request("GET", "https://boards-api.greenhouse.io/v1/boards/demo/jobs")),
    )
    try:
        conn_bad.fetch_jobs("demo")
        assert False, "Expected ValueError on malformed JSON"
    except ValueError as ve:
        assert "Malformed JSON" in str(ve)
        assert conn_bad.get_telemetry()["error_count"] >= 1

    # 2. Savepoint isolation (bad item in batch does not erase/rollback valid items)
    #    & failed subsequent sync preserves previously synced jobs!
    sfx = uuid.uuid4().hex[:6]
    comp_id = f"comp_rel_{sfx}"
    with SessionLocal() as db:
      try:
        get_search_backend(db).ensure_schema(db)
        comp = CompanyRegistryModel(
            id=comp_id,
            name="Resilient Corp",
            ats_provider="greenhouse",
            ats_board_token=f"res_{sfx}",
            career_page_url="https://boards.greenhouse.io/res",
            country="India",
            status="active",
            is_active=True,
            created_at="2026-12-01T00:00:00Z",
            updated_at="2026-12-01T00:00:00Z",
        )
        db.add(comp)
        db.commit()

        svc = JobDiscoveryService()
        batch = [
            {
                "id": f"ok1_{sfx}",
                "title": "Backend Python Engineer",
                "content": "Build FastAPI services.",
                "location": {"name": "Bengaluru, India"},
            },
            {
                "id": "",  # Missing mandatory external_job_id & title -> must skip via savepoint
                "title": None,
                "content": "Broken payload",
            },
            {
                "id": f"ok2_{sfx}",
                "title": "MLOps Engineer",
                "content": "Manage Docker & Kubernetes.",
                "location": {"name": "Remote, India"},
            },
        ]
        monkeypatch.setattr(svc.gh, "fetch_jobs", lambda board_token="": batch)
        r1 = svc.sync_company(db, comp)
        assert r1["status"] == "success"
        assert r1["inserted"] == 2
        assert r1["item_errors"] == 1
        assert r1["error_count"] == 1

        # Idempotent re-sync inserts 0, updates 2
        r2 = svc.sync_company(db, comp)
        assert r2["inserted"] == 0 and r2["updated"] == 2

        # Subsequent catastrophic connector failure MUST NOT delete or deactivate valid synced jobs
        def fail_fetch(board_token=""):
            raise httpx.ConnectError("upstream outage")
        monkeypatch.setattr(svc.gh, "fetch_jobs", fail_fetch)
        r_fail = svc.sync_company(db, comp)
        assert r_fail["status"] == "failed"
        active_cnt = db.query(JobListingModel).filter(
            JobListingModel.company_id == comp_id,
            JobListingModel.is_active == True,
        ).count()
        assert active_cnt == 2
      finally:
        db.rollback()
        db.query(JobListingModel).filter(JobListingModel.company_id == comp_id).delete(synchronize_session=False)
        db.query(JobSyncLogModel).filter(JobSyncLogModel.company_id == comp_id).delete(synchronize_session=False)
        db.query(CompanyRegistryModel).filter(CompanyRegistryModel.id == comp_id).delete(synchronize_session=False)
        db.commit()


def test_phase5_alembic_upgrade_downgrade(tmp_path):
    temp_db = tmp_path / "alembic_p5.db"
    cfg = Config(os.path.join(BASE_DIR, "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{temp_db.as_posix()}")

    command.upgrade(cfg, "head")
    command.check(cfg)


def test_fts5_rowid_sync_across_batch_alter_with_deleted_row_gaps(tmp_path):
    """
    Regression test for FTS5 rowid shift across `batch_alter_table` migrations
    when earlier rows were deleted (`MIN(rowid) > 1` / rowid gaps).
    Verifies exact FTS5/trigram/active parity and search results across upgrade,
    dedup merge, restore, and downgrade.
    """
    temp_db = tmp_path / "fts_gaps.db"
    cfg = Config(os.path.join(BASE_DIR, "alembic.ini"))
    db_url = f"sqlite:///{temp_db.as_posix()}"
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "f7a8b9c0d1e2")

    conn = sqlite3.connect(str(temp_db))
    now_iso = "2026-12-10T00:00:00Z"
    shared_desc = (
        "Build scalable search ranking pipelines in Python and FastAPI for distributed enterprise hiring workloads."
    )
    rows = [
        ("gap_del_1", "ghost_1", "GhostCorp", "lever", "https://jobs.lever.co/ghost/1", "Deleted Alpha Engineer", shared_desc, 1),
        ("gap_del_2", "ghost_2", "GhostCorp", "lever", "https://jobs.lever.co/ghost/2", "Deleted Beta Engineer", shared_desc, 1),
        ("gap_keep_1", "keep_1", "AcmeAI", "lever", "https://jobs.lever.co/acme/101", "Search Ranking Engineer", shared_desc, 1),
        ("gap_dup_2", "dup_2", "AcmeAI", "arbeitnow", "https://www.arbeitnow.com/jobs/acme-101", "Search Ranking Engineer", f"Aggregator. {shared_desc}", 1),
        ("gap_keep_3", "keep_3", "Initech", "greenhouse", "https://boards.greenhouse.io/initech/999", "Quantum Compiler Intern", "Design quantum IR passes in C++ and MLIR.", 1),
        ("gap_inact_4", "inact_4", "OldCorp", "greenhouse", "https://boards.greenhouse.io/old/1", "Quantum Compiler Legacy", "Design legacy compilers.", 0),
    ]
    for jid, ext_id, comp, src, url, title, desc, active in rows:
        conn.execute(
            """
            INSERT INTO job_listings (
                id, external_job_id, company_name, source_name, source_job_url, job_title, description,
                location, country, workplace_type, employment_type, experience_level,
                required_skills, preferred_skills, posted_at, application_url, is_active,
                verification_status, first_seen_at, last_seen_at, last_verified_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'Bengaluru, India', 'India', 'remote', 'full_time', 'mid',
                '["Python"]', '[]', ?, ?, ?, 'verified', ?, ?, ?, ?, ?)
            """,
            (jid, ext_id, comp, src, url, title, desc, now_iso, url, active, now_iso, now_iso, now_iso, now_iso, now_iso),
        )
    # Create rowid gaps before Phase 3 batch_alter_table
    conn.execute("DELETE FROM job_listings WHERE id IN ('gap_del_1', 'gap_del_2')")
    conn.commit()
    conn.close()

    command.upgrade(cfg, "head")

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    eng = create_engine(db_url, connect_args={"check_same_thread": False})
    LocalSession = sessionmaker(bind=eng)
    backend = get_search_backend(LocalSession())

    def _assert_index_parity(expected_active_ids):
        c = sqlite3.connect(str(temp_db))
        act = {r[0] for r in c.execute("SELECT id FROM job_listings WHERE is_active = 1").fetchall()}
        fts = c.execute("SELECT rowid, job_id FROM job_listings_fts").fetchall()
        tri = c.execute("SELECT rowid, job_id FROM job_listings_trigram").fetchall()
        mismatches = c.execute(
            "SELECT f.rowid, f.job_id, j.id, j.is_active FROM job_listings_fts f "
            "LEFT JOIN job_listings j ON j.rowid = f.rowid "
            "WHERE j.id IS NULL OR j.is_active != 1 OR f.job_id != j.id"
        ).fetchall()
        c.close()
        assert act == expected_active_ids
        assert [r[1] for r in fts] and set(r[1] for r in fts) == act and len(fts) == len(act)
        assert [r[1] for r in tri] and set(r[1] for r in tri) == act and len(tri) == len(act)
        assert mismatches == []

    # 1. Exact parity & search accuracy right after upgrade (without running backfill)
    _assert_index_parity({"gap_keep_1", "gap_dup_2", "gap_keep_3"})
    with LocalSession() as db:
        q_res = backend.search(db, parse_search_query("Quantum"))
        assert q_res.job_ids == ["gap_keep_3"]

        # 2. Apply dedup -> merges gap_dup_2 into gap_keep_1
        dedup_res = deduplicate_job_listings(db, dry_run=False)
        assert dedup_res["duplicates_merged"] == 1
        batch_id = dedup_res["merge_batch_id"]

    _assert_index_parity({"gap_keep_1", "gap_keep_3"})
    with LocalSession() as db:
        s_res = backend.search(db, parse_search_query("Search Ranking"))
        assert s_res.job_ids == ["gap_keep_1"]

        # 3. Restore dedup -> restores gap_dup_2 and both FTS/trigram entries
        rev = restore_dedup_merge(db, merge_batch_id=batch_id)
        assert rev["restored_count"] == 1

    _assert_index_parity({"gap_keep_1", "gap_dup_2", "gap_keep_3"})
    with LocalSession() as db:
        s_res2 = backend.search(db, parse_search_query("Search Ranking"))
        assert set(s_res2.job_ids) == {"gap_keep_1", "gap_dup_2"}

    eng.dispose()

    # 4. Downgrade through Phase 5 & c2d3e4f5a6b7 -> FTS/trigram stay synced
    command.downgrade(cfg, "b1c2d3e4f5a6")
    _assert_index_parity({"gap_keep_1", "gap_dup_2", "gap_keep_3"})
    command.upgrade(cfg, "head")
    _assert_index_parity({"gap_keep_1", "gap_dup_2", "gap_keep_3"})


def test_dedup_restore_endpoint_auth_csrf_and_validation():
    # 1. Unauthenticated -> 401
    anon = TestClient(app)
    assert anon.post("/api/jobs/dedup/restore", params={"merge_batch_id": "dedup_fake"}).status_code == 401

    # 2. Regular user (non-admin) -> 403
    user_client, u_csrf, _ = _create_user_client(role="user")
    assert user_client.post(
        "/api/jobs/dedup/restore",
        params={"merge_batch_id": "dedup_fake"},
        headers={"X-CSRF-Token": u_csrf},
    ).status_code == 403

    # 3. Admin without CSRF header -> 403
    admin_client, a_csrf, _ = _create_user_client(role="admin")
    assert admin_client.post("/api/jobs/dedup/restore", params={"merge_batch_id": "dedup_fake"}).status_code == 403

    # 4. Admin with valid CSRF but empty or conflicting selectors -> 400
    assert admin_client.post("/api/jobs/dedup/restore", headers={"X-CSRF-Token": a_csrf}).status_code == 400
    assert admin_client.post(
        "/api/jobs/dedup/restore",
        params={"merge_batch_id": "dedup_a", "loser_id": "job_b"},
        headers={"X-CSRF-Token": a_csrf},
    ).status_code == 400
    assert admin_client.post(
        "/api/jobs/dedup/restore",
        params={"merge_batch_id": "dedup_a", "revert_all": "true"},
        headers={"X-CSRF-Token": a_csrf},
    ).status_code == 400

    # 5. Valid explicit batch selector with CSRF -> 200 noop for non-existent batch
    ok = admin_client.post(
        "/api/jobs/dedup/restore",
        params={"merge_batch_id": "dedup_nonexistent_123"},
        headers={"X-CSRF-Token": a_csrf},
    )
    assert ok.status_code == 200
    assert ok.json()["status"] == "noop"

    conn = sqlite3.connect(str(temp_db))
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    cols = {r[1] for r in conn.execute("PRAGMA table_info(job_listings)").fetchall()}
    sync_cols = {r[1] for r in conn.execute("PRAGMA table_info(job_sync_logs)").fetchall()}
    conn.close()
    assert "job_dedup_audit" in tables
    assert {"canonical_url", "canonical_job_id", "dedup_fingerprint", "source_provenance"}.issubset(cols)
    assert {"duplicates_detected", "rate_limit_responses", "error_count"}.issubset(sync_cols)

    # Downgrade through Phase 5 audit migration -> dedup columns migration -> Phase 4 trigram
    command.downgrade(cfg, "b1c2d3e4f5a6")
    conn = sqlite3.connect(str(temp_db))
    tables_after = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    cols_after = {r[1] for r in conn.execute("PRAGMA table_info(job_listings)").fetchall()}
    triggers_after = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()}
    conn.close()
    assert "job_dedup_audit" not in tables_after
    assert "canonical_url" not in cols_after
    assert {
        "trg_job_listings_fts_ai", "trg_job_listings_fts_au", "trg_job_listings_fts_ad",
        "trg_job_listings_tri_ai", "trg_job_listings_tri_au", "trg_job_listings_tri_ad",
    }.issubset(triggers_after)

    command.upgrade(cfg, "head")
    command.check(cfg)


def test_fts5_rowid_sync_across_batch_alter_with_deleted_row_gaps(tmp_path):
    """
    Regression test for FTS5 rowid shift across `batch_alter_table` migrations
    when earlier rows were deleted (`MIN(rowid) > 1` / rowid gaps).
    Verifies exact FTS5/trigram/active parity and search results across upgrade,
    dedup merge, restore, and downgrade.
    """
    temp_db = tmp_path / "fts_gaps.db"
    cfg = Config(os.path.join(BASE_DIR, "alembic.ini"))
    db_url = f"sqlite:///{temp_db.as_posix()}"
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "f7a8b9c0d1e2")

    conn = sqlite3.connect(str(temp_db))
    now_iso = "2026-12-10T00:00:00Z"
    shared_desc = (
        "Build scalable search ranking pipelines in Python and FastAPI for distributed enterprise hiring workloads."
    )
    rows = [
        ("gap_del_1", "ghost_1", "GhostCorp", "lever", "https://jobs.lever.co/ghost/1", "Deleted Alpha Engineer", shared_desc, 1),
        ("gap_del_2", "ghost_2", "GhostCorp", "lever", "https://jobs.lever.co/ghost/2", "Deleted Beta Engineer", shared_desc, 1),
        ("gap_keep_1", "keep_1", "AcmeAI", "lever", "https://jobs.lever.co/acme/101", "Search Ranking Engineer", shared_desc, 1),
        ("gap_dup_2", "dup_2", "AcmeAI", "arbeitnow", "https://www.arbeitnow.com/jobs/acme-101", "Search Ranking Engineer", f"Aggregator. {shared_desc}", 1),
        ("gap_keep_3", "keep_3", "Initech", "greenhouse", "https://boards.greenhouse.io/initech/999", "Quantum Compiler Intern", "Design quantum IR passes in C++ and MLIR.", 1),
        ("gap_inact_4", "inact_4", "OldCorp", "greenhouse", "https://boards.greenhouse.io/old/1", "Quantum Compiler Legacy", "Design legacy compilers.", 0),
    ]
    for jid, ext_id, comp, src, url, title, desc, active in rows:
        conn.execute(
            """
            INSERT INTO job_listings (
                id, external_job_id, company_name, source_name, source_job_url, job_title, description,
                location, country, workplace_type, employment_type, experience_level,
                required_skills, preferred_skills, posted_at, application_url, is_active,
                verification_status, first_seen_at, last_seen_at, last_verified_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'Bengaluru, India', 'India', 'remote', 'full_time', 'mid',
                '["Python"]', '[]', ?, ?, ?, 'verified', ?, ?, ?, ?, ?)
            """,
            (jid, ext_id, comp, src, url, title, desc, now_iso, url, active, now_iso, now_iso, now_iso, now_iso, now_iso),
        )
    # Create rowid gaps before Phase 3 batch_alter_table
    conn.execute("DELETE FROM job_listings WHERE id IN ('gap_del_1', 'gap_del_2')")
    conn.commit()
    conn.close()

    command.upgrade(cfg, "head")

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    eng = create_engine(db_url, connect_args={"check_same_thread": False})
    LocalSession = sessionmaker(bind=eng)
    backend = get_search_backend(LocalSession())

    def _assert_index_parity(expected_active_ids):
        c = sqlite3.connect(str(temp_db))
        act = {r[0] for r in c.execute("SELECT id FROM job_listings WHERE is_active = 1").fetchall()}
        fts = c.execute("SELECT rowid, job_id FROM job_listings_fts").fetchall()
        tri = c.execute("SELECT rowid, job_id FROM job_listings_trigram").fetchall()
        mismatches = c.execute(
            "SELECT f.rowid, f.job_id, j.id, j.is_active FROM job_listings_fts f "
            "LEFT JOIN job_listings j ON j.rowid = f.rowid "
            "WHERE j.id IS NULL OR j.is_active != 1 OR f.job_id != j.id"
        ).fetchall()
        c.close()
        assert act == expected_active_ids
        assert [r[1] for r in fts] and set(r[1] for r in fts) == act and len(fts) == len(act)
        assert [r[1] for r in tri] and set(r[1] for r in tri) == act and len(tri) == len(act)
        assert mismatches == []

    # 1. Exact parity & search accuracy right after upgrade (without running backfill)
    _assert_index_parity({"gap_keep_1", "gap_dup_2", "gap_keep_3"})
    with LocalSession() as db:
        q_res = backend.search(db, parse_search_query("Quantum"))
        assert q_res.job_ids == ["gap_keep_3"]

        # 2. Apply dedup -> merges gap_dup_2 into gap_keep_1
        dedup_res = deduplicate_job_listings(db, dry_run=False)
        assert dedup_res["duplicates_merged"] == 1
        batch_id = dedup_res["merge_batch_id"]

    _assert_index_parity({"gap_keep_1", "gap_keep_3"})
    with LocalSession() as db:
        s_res = backend.search(db, parse_search_query("Search Ranking"))
        assert s_res.job_ids == ["gap_keep_1"]

        # 3. Restore dedup -> restores gap_dup_2 and both FTS/trigram entries
        rev = restore_dedup_merge(db, merge_batch_id=batch_id)
        assert rev["restored_count"] == 1

    _assert_index_parity({"gap_keep_1", "gap_dup_2", "gap_keep_3"})
    with LocalSession() as db:
        s_res2 = backend.search(db, parse_search_query("Search Ranking"))
        assert set(s_res2.job_ids) == {"gap_keep_1", "gap_dup_2"}

    eng.dispose()

    # 4. Downgrade through Phase 5 & c2d3e4f5a6b7 -> FTS/trigram stay synced
    command.downgrade(cfg, "b1c2d3e4f5a6")
    _assert_index_parity({"gap_keep_1", "gap_dup_2", "gap_keep_3"})
    command.upgrade(cfg, "head")
    _assert_index_parity({"gap_keep_1", "gap_dup_2", "gap_keep_3"})


def test_dedup_restore_endpoint_auth_csrf_and_validation():
    # 1. Unauthenticated -> 401
    anon = TestClient(app)
    assert anon.post("/api/jobs/dedup/restore", params={"merge_batch_id": "dedup_fake"}).status_code == 401

    # 2. Regular user (non-admin) -> 403
    user_client, u_csrf, _ = _create_user_client(role="user")
    assert user_client.post(
        "/api/jobs/dedup/restore",
        params={"merge_batch_id": "dedup_fake"},
        headers={"X-CSRF-Token": u_csrf},
    ).status_code == 403

    # 3. Admin without CSRF header -> 403
    admin_client, a_csrf, _ = _create_user_client(role="admin")
    assert admin_client.post("/api/jobs/dedup/restore", params={"merge_batch_id": "dedup_fake"}).status_code == 403

    # 4. Admin with valid CSRF but empty or conflicting selectors -> 400
    assert admin_client.post("/api/jobs/dedup/restore", headers={"X-CSRF-Token": a_csrf}).status_code == 400
    assert admin_client.post(
        "/api/jobs/dedup/restore",
        params={"merge_batch_id": "dedup_a", "loser_id": "job_b"},
        headers={"X-CSRF-Token": a_csrf},
    ).status_code == 400
    assert admin_client.post(
        "/api/jobs/dedup/restore",
        params={"merge_batch_id": "dedup_a", "revert_all": "true"},
        headers={"X-CSRF-Token": a_csrf},
    ).status_code == 400

    # 5. Valid explicit batch selector with CSRF -> 200 noop for non-existent batch
    ok = admin_client.post(
        "/api/jobs/dedup/restore",
        params={"merge_batch_id": "dedup_nonexistent_123"},
        headers={"X-CSRF-Token": a_csrf},
    )
    assert ok.status_code == 200
    assert ok.json()["status"] == "noop"
