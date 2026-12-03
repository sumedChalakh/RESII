"""
Idempotent business-data seeder backed by api/seed/*.json and tracked via seed_versions.
"""

import os
import json
from datetime import datetime, timezone
from sqlalchemy.orm import Session
from api.models import (
    SeedVersionModel,
    PlanModel,
    PlanQuotaModel,
    SeasonRuleModel,
    BadgeDefinitionModel,
    TemplateCatalogModel,
)

SEED_DIR = os.path.dirname(os.path.abspath(__file__))


def _load_json(filename: str) -> dict:
    with open(os.path.join(SEED_DIR, filename), "r", encoding="utf-8") as f:
        return json.load(f)


def _needs_seed(db: Session, seed_name: str, target_version: str) -> bool:
    rec = db.query(SeedVersionModel).filter(SeedVersionModel.seed_name == seed_name).first()
    return rec is None or rec.version != target_version


def _mark_seeded(db: Session, seed_name: str, target_version: str) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    rec = db.query(SeedVersionModel).filter(SeedVersionModel.seed_name == seed_name).first()
    if rec:
        rec.version = target_version
        rec.applied_at = now_iso
    else:
        db.add(SeedVersionModel(seed_name=seed_name, version=target_version, applied_at=now_iso))


def seed_business_data(db: Session) -> dict:
    """
    Idempotently applies versioned seed files for plans, plan_quotas, season_rules,
    badge_definitions, and template_catalog. Skips seeds whose version already matches.
    """
    applied = []

    # 1. Plans & Quotas
    plans_doc = _load_json("plans.json")
    if _needs_seed(db, "plans", plans_doc["version"]) or db.query(PlanModel).count() == 0:
        for p in plans_doc["plans"]:
            plan = db.query(PlanModel).filter(PlanModel.id == p["id"]).first()
            if not plan:
                plan = PlanModel(
                    id=p["id"],
                    name=p["name"],
                    description=p["description"],
                    stripe_price_env_key=p.get("stripe_price_env_key"),
                    features=p["features"],
                    is_active=p.get("is_active", True),
                    sort_order=p.get("sort_order", 0),
                )
                db.add(plan)
            else:
                plan.name = p["name"]
                plan.description = p["description"]
                plan.stripe_price_env_key = p.get("stripe_price_env_key")
                plan.features = p["features"]
                plan.is_active = p.get("is_active", True)
                plan.sort_order = p.get("sort_order", 0)
            db.flush()

            for q in p.get("quotas", []):
                qid = f"{p['id']}:{q['quota_key']}"
                q_row = db.query(PlanQuotaModel).filter(PlanQuotaModel.id == qid).first()
                if not q_row:
                    db.add(PlanQuotaModel(
                        id=qid,
                        plan_id=p["id"],
                        quota_key=q["quota_key"],
                        int_value=q.get("int_value"),
                        is_unlimited=q.get("is_unlimited", False),
                    ))
                else:
                    q_row.int_value = q.get("int_value")
                    q_row.is_unlimited = q.get("is_unlimited", False)
        _mark_seeded(db, "plans", plans_doc["version"])
        applied.append("plans")

    # 2. Season Rules
    sr_doc = _load_json("season_rules.json")
    if _needs_seed(db, "season_rules", sr_doc["version"]) or db.query(SeasonRuleModel).count() == 0:
        for r in sr_doc["rules"]:
            rec = db.query(SeasonRuleModel).filter(SeasonRuleModel.id == r["id"]).first()
            if not rec:
                db.add(SeasonRuleModel(**r))
            else:
                for k, v in r.items():
                    setattr(rec, k, v)
        _mark_seeded(db, "season_rules", sr_doc["version"])
        applied.append("season_rules")

    # 3. Badge Definitions
    b_doc = _load_json("badges.json")
    if _needs_seed(db, "badges", b_doc["version"]) or db.query(BadgeDefinitionModel).count() == 0:
        for b in b_doc["badges"]:
            rec = db.query(BadgeDefinitionModel).filter(BadgeDefinitionModel.id == b["id"]).first()
            if not rec:
                db.add(BadgeDefinitionModel(**b))
            else:
                for k, v in b.items():
                    setattr(rec, k, v)
        _mark_seeded(db, "badges", b_doc["version"])
        applied.append("badges")

    # 4. Template Catalog
    t_doc = _load_json("templates.json")
    if _needs_seed(db, "templates", t_doc["version"]) or db.query(TemplateCatalogModel).count() == 0:
        for t in t_doc["templates"]:
            rec = db.query(TemplateCatalogModel).filter(TemplateCatalogModel.id == t["id"]).first()
            if not rec:
                db.add(TemplateCatalogModel(**t))
            else:
                for k, v in t.items():
                    setattr(rec, k, v)
        _mark_seeded(db, "templates", t_doc["version"])
        applied.append("templates")

    if applied:
        db.commit()

    return {"applied_seeds": applied}
