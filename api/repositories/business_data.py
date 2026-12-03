"""
TTL-cached repository for DB-backed business data:
- Plans & Quotas (with plan -> stripe price setting lookup via settings.billing)
- Season Rules (XP weights, level divisor, tier names, streak cap)
- Badge Definitions
- Template Catalog & Export Style Specs
"""

import time
import copy
import threading
from typing import Dict, Any, List, Optional
from sqlalchemy.orm import Session
from api.config import settings
from api.models import (
    PlanModel,
    PlanQuotaModel,
    SeasonRuleModel,
    BadgeDefinitionModel,
    TemplateCatalogModel,
)
from api.seed.loader import seed_business_data

_cache_lock = threading.Lock()
_cache: Dict[str, Dict[str, Any]] = {}


def invalidate_business_cache(bucket: Optional[str] = None) -> None:
    """Clears cached business data immediately (all buckets or a named bucket)."""
    with _cache_lock:
        if bucket:
            _cache.pop(bucket, None)
        else:
            _cache.clear()


def _get_cached(bucket: str, loader_fn):
    ttl = max(0, int(settings.PLAN_CACHE_TTL_SECONDS))
    now = time.monotonic()
    with _cache_lock:
        entry = _cache.get(bucket)
        if entry and ttl > 0 and (now - entry["ts"]) < ttl:
            return copy.deepcopy(entry["value"])

    value = loader_fn()
    with _cache_lock:
        _cache[bucket] = {"ts": now, "value": copy.deepcopy(value)}
    return value


def _ensure_seeded(db: Session) -> None:
    try:
        if db.query(PlanModel).count() == 0 or db.query(SeasonRuleModel).count() == 0 or db.query(TemplateCatalogModel).count() == 0:
            seed_business_data(db)
    except Exception:
        db.rollback()


def get_plans(db: Session) -> List[Dict[str, Any]]:
    """Returns all active plans with resolved quotas and Stripe price IDs from config."""
    def _load():
        _ensure_seeded(db)
        rows = db.query(PlanModel).filter(PlanModel.is_active == True).order_by(PlanModel.sort_order.asc()).all()
        result = []
        for p in rows:
            quotas_dict: Dict[str, Any] = {}
            for q in p.quotas:
                quotas_dict[q.quota_key] = "Unlimited" if q.is_unlimited else q.int_value
            price_id = getattr(settings.billing, p.stripe_price_env_key, None) if p.stripe_price_env_key else None
            result.append({
                "id": p.id,
                "name": p.name,
                "description": p.description,
                "stripe_price_id": price_id,
                "features": list(p.features or []),
                "quotas": quotas_dict,
            })
        return result

    return _get_cached("plans", _load)


def get_plan(db: Session, plan_id: str) -> Optional[Dict[str, Any]]:
    plans = get_plans(db)
    target = (plan_id or "").lower()
    return next((p for p in plans if p["id"] == target), None)


def get_active_season_rule(db: Session) -> Dict[str, Any]:
    def _load():
        _ensure_seeded(db)
        row = db.query(SeasonRuleModel).filter(SeasonRuleModel.is_active == True).first()
        if not row:
            raise RuntimeError("No active season_rules row found in database.")
        return {
            "id": row.id,
            "season_number": row.season_number,
            "title": row.title,
            "xp_per_application": row.xp_per_application,
            "xp_per_interview": row.xp_per_interview,
            "xp_per_offer": row.xp_per_offer,
            "xp_per_tailored_resume": row.xp_per_tailored_resume,
            "xp_per_resume": row.xp_per_resume,
            "level_xp_divisor": row.level_xp_divisor,
            "tier_names": list(row.tier_names or []),
            "max_streak_days": row.max_streak_days,
            "default_target_applications": row.default_target_applications,
            "default_target_tailored_resumes": row.default_target_tailored_resumes,
        }

    return _get_cached("season_rule", _load)


def get_badge_definitions(db: Session) -> List[Dict[str, Any]]:
    def _load():
        _ensure_seeded(db)
        rows = db.query(BadgeDefinitionModel).order_by(BadgeDefinitionModel.sort_order.asc()).all()
        return [
            {
                "id": b.id,
                "name": b.name,
                "description": b.description,
                "icon": b.icon,
                "criteria_metric": b.criteria_metric,
                "criteria_threshold": b.criteria_threshold,
            }
            for b in rows
        ]

    return _get_cached("badges", _load)


def get_template_catalog(db: Session, include_inactive: bool = False) -> List[Dict[str, Any]]:
    bucket = "templates_all" if include_inactive else "templates_active"

    def _load():
        _ensure_seeded(db)
        q = db.query(TemplateCatalogModel)
        if not include_inactive:
            q = q.filter(TemplateCatalogModel.is_active == True)
        rows = q.order_by(TemplateCatalogModel.sort_order.asc()).all()
        return [
            {
                "id": t.id,
                "name": t.name,
                "description": t.description,
                "category": t.category,
                "thumbnail": t.thumbnail,
                "accent_color": t.accent_color,
                "font_family": t.font_family,
                "page_budget_margin_mm": t.page_budget_margin_mm,
                "is_ats_grade_a": bool(t.is_ats_grade_a),
                "pdf_accent_rgb": list(t.pdf_accent_rgb),
                "pdf_font_reg": t.pdf_font_reg,
                "pdf_font_bold": t.pdf_font_bold,
                "pdf_font_italic": t.pdf_font_italic,
                "pdf_margin_mm": t.pdf_margin_mm,
                "docx_accent_rgb": list(t.docx_accent_rgb),
                "docx_margin_mm": t.docx_margin_mm,
                "is_active": bool(t.is_active),
            }
            for t in rows
        ]

    return _get_cached(bucket, _load)


def get_template_spec(db: Session, template_id: str) -> Optional[Dict[str, Any]]:
    all_tpls = get_template_catalog(db, include_inactive=True)
    return next((t for t in all_tpls if t["id"] == template_id), None)


def get_default_template_id(db: Session) -> str:
    active = get_template_catalog(db, include_inactive=False)
    if active:
        return active[0]["id"]
    all_tpls = get_template_catalog(db, include_inactive=True)
    if all_tpls:
        return all_tpls[0]["id"]
    raise RuntimeError("template_catalog is empty.")
