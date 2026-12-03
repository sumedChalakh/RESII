"""
Tests for DB-backed business data tables (plans, plan_quotas, season_rules,
badge_definitions, template_catalog, seed_versions), idempotent seeding,
TTL cache invalidation, and template/plan switching without code edits.
"""

from fastapi.testclient import TestClient
from api.main import app
from api.db import SessionLocal
from api.models import PlanModel, PlanQuotaModel, TemplateCatalogModel, SeedVersionModel
from api.seed.loader import seed_business_data
from api.repositories.business_data import (
    get_plans,
    get_plan,
    get_active_season_rule,
    get_badge_definitions,
    get_template_catalog,
    get_default_template_id,
    invalidate_business_cache,
)

client = TestClient(app)


def test_seed_business_data_is_idempotent():
    with SessionLocal() as db:
        seed_business_data(db)
        plan_count_1 = db.query(PlanModel).count()
        quota_count_1 = db.query(PlanQuotaModel).count()
        version_1 = {r.seed_name: r.version for r in db.query(SeedVersionModel).all()}

        # Second run should not duplicate rows
        seed_business_data(db)
        plan_count_2 = db.query(PlanModel).count()
        quota_count_2 = db.query(PlanQuotaModel).count()
        version_2 = {r.seed_name: r.version for r in db.query(SeedVersionModel).all()}

        assert plan_count_1 == plan_count_2 == 3
        assert quota_count_1 == quota_count_2 == 9
        assert version_1 == version_2
        assert {"plans", "season_rules", "badges", "templates"}.issubset(set(version_1.keys()))


def test_business_data_cache_and_live_db_switch():
    with SessionLocal() as db:
        invalidate_business_cache()
        free = get_plan(db, "free")
        assert free is not None
        assert free["quotas"]["tailoring_runs_remaining"] == 3

        # Mutate DB row -> cache returns stale value until invalidated (or TTL expires)
        row = db.query(PlanQuotaModel).filter(
            PlanQuotaModel.plan_id == "free",
            PlanQuotaModel.quota_key == "tailoring_runs_remaining",
        ).first()
        orig_val = row.int_value
        try:
            row.int_value = 9
            db.commit()
            assert get_plan(db, "free")["quotas"]["tailoring_runs_remaining"] == orig_val

            invalidate_business_cache("plans")
            assert get_plan(db, "free")["quotas"]["tailoring_runs_remaining"] == 9
        finally:
            row.int_value = orig_val
            db.commit()
            invalidate_business_cache("plans")


def test_template_catalog_default_and_db_switch():
    with SessionLocal() as db:
        invalidate_business_cache()
        catalog = get_template_catalog(db)
        assert len(catalog) >= 5
        orig_default = get_default_template_id(db)
        assert orig_default == "classic_spruce"

        # Toggle default order in DB (lowest sort_order active template wins)
        old_row = db.query(TemplateCatalogModel).filter(TemplateCatalogModel.id == "classic_spruce").first()
        new_row = db.query(TemplateCatalogModel).filter(TemplateCatalogModel.id == "executive_serif").first()
        assert old_row and new_row
        orig_old_order = old_row.sort_order
        orig_new_order = new_row.sort_order
        try:
            old_row.sort_order = 10
            new_row.sort_order = 0
            db.commit()
            invalidate_business_cache()
            assert get_default_template_id(db) == "executive_serif"
        finally:
            old_row.sort_order = orig_old_order
            new_row.sort_order = orig_new_order
            db.commit()
            invalidate_business_cache()


def test_public_config_reads_plans_from_db():
    resp = client.get("/api/config/public")
    assert resp.status_code == 200
    data = resp.json()
    plan_ids = [p["id"] for p in data["billing"]["plans"]]
    assert plan_ids == ["free", "pro", "unlimited"]


def test_season_rules_and_badges_from_db():
    with SessionLocal() as db:
        invalidate_business_cache()
        rule = get_active_season_rule(db)
        badges = get_badge_definitions(db)
        assert rule["season_number"] == 3
        assert rule["xp_per_application"] == 50
        assert len(badges) == 5
