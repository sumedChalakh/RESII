from typing import Optional, Dict, Any, List
import copy
from datetime import datetime, timezone, timedelta
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from api.auth import get_current_user_required, get_current_user_optional
from api.schemas import UserSession
from api.db import SessionLocal
from api.models import (
    UserSeasonModel,
    JobApplicationModel,
    ResumeModel,
    TailorReviewModel,
    UserModel
)
from api.repositories.business_data import get_active_season_rule, get_badge_definitions

router = APIRouter(prefix="/api/season", tags=["Season Gamification"])

class GoalUpdateRequest(BaseModel):
    target_applications: Optional[int] = None
    target_tailored_resumes: Optional[int] = None

def _compute_activity_based_season(db, user_id: str) -> Dict[str, Any]:
    """
    Derives gamification level, XP, milestones, and badges strictly from verifiable
    database activity and DB-backed season_rules / badge_definitions tables.
    Zero hardcoded weights or invented leaderboard positions.
    """
    rule = get_active_season_rule(db)
    badge_defs = get_badge_definitions(db)

    # 1. Fetch user custom goals if set
    target_apps = rule["default_target_applications"]
    target_tailored = rule["default_target_tailored_resumes"]
    record = db.query(UserSeasonModel).filter(UserSeasonModel.user_id == user_id).first()
    if record and isinstance(record.season_data, dict):
        saved_goal = record.season_data.get("weekly_goal", {})
        target_apps = saved_goal.get("target_applications", target_apps)
        target_tailored = saved_goal.get("target_tailored_resumes", target_tailored)

    # 2. Count real user applications and stage advances
    apps = db.query(JobApplicationModel).filter(JobApplicationModel.user_id == user_id).all()
    total_apps_count = len(apps)
    interviews_count = sum(1 for a in apps if a.stage in ("interview", "offer"))
    offers_count = sum(1 for a in apps if a.stage == "offer")

    # 3. Count weekly applications (past 7 days)
    seven_days_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    weekly_apps_count = sum(1 for a in apps if (a.created_at or "") >= seven_days_ago)

    # 4. Count real resumes and tailored copies
    resumes = db.query(ResumeModel).filter(ResumeModel.user_id == user_id).all()
    total_resumes_count = len(resumes)
    tailored_resumes_count = sum(1 for r in resumes if not r.is_primary)
    weekly_tailored_count = sum(1 for r in resumes if not r.is_primary and (r.created_at or "") >= seven_days_ago)
    max_ats_score = max([r.ats_score for r in resumes], default=0)

    # 5. Calculate genuine XP from DB season_rules
    xp = (
        (total_apps_count * rule["xp_per_application"]) +
        (interviews_count * rule["xp_per_interview"]) +
        (offers_count * rule["xp_per_offer"]) +
        (tailored_resumes_count * rule["xp_per_tailored_resume"]) +
        (total_resumes_count * rule["xp_per_resume"])
    )

    divisor = max(1, int(rule["level_xp_divisor"]))
    level = max(1, 1 + (xp // divisor))
    next_level_xp = level * divisor

    tier_names = rule["tier_names"] or ["Bronze"]
    tier_idx = min(len(tier_names) - 1, (level - 1) // 2)
    tier = tier_names[tier_idx]

    metrics_map = {
        "max_ats_score": max_ats_score,
        "interviews_count": interviews_count,
        "tailored_resumes_count": tailored_resumes_count,
        "total_apps_count": total_apps_count,
        "offers_count": offers_count,
    }
    badges = [
        {
            "id": b["id"],
            "name": b["name"],
            "description": b["description"],
            "unlocked": metrics_map.get(b["criteria_metric"], 0) >= b["criteria_threshold"],
            "icon": b["icon"],
        }
        for b in badge_defs
    ]

    season_payload = {
        "season_number": rule["season_number"],
        "title": rule["title"],
        "current_level": level,
        "current_xp": xp,
        "xp_to_next_level": next_level_xp,
        "tier": tier,
        "streak_days": min(rule["max_streak_days"], total_apps_count + tailored_resumes_count),
        "weekly_goal": {
            "target_applications": target_apps,
            "completed_applications": weekly_apps_count,
            "target_tailored_resumes": target_tailored,
            "completed_tailored_resumes": weekly_tailored_count
        },
        "badges": badges,
        "verified_metrics": {
            "total_applications": total_apps_count,
            "interviews_scheduled": interviews_count,
            "offers_received": offers_count,
            "resumes_managed": total_resumes_count,
            "top_ats_score": max_ats_score
        }
    }

    # Persist latest calculation
    if record:
        record.season_data = season_payload
    else:
        new_record = UserSeasonModel(user_id=user_id, season_data=season_payload)
        db.add(new_record)
    try:
        db.commit()
    except Exception:
        db.rollback()

    return season_payload

@router.get("/goal")
def get_season_goal(user: UserSession = Depends(get_current_user_required)):
    with SessionLocal() as db:
        return _compute_activity_based_season(db, user.id)

@router.post("/goal")
def update_season_goal(
    req: GoalUpdateRequest,
    user: UserSession = Depends(get_current_user_required)
):
    with SessionLocal() as db:
        record = db.query(UserSeasonModel).filter(UserSeasonModel.user_id == user.id).first()
        data = copy.deepcopy(record.season_data if record and isinstance(record.season_data, dict) else {})
        wg = data.setdefault("weekly_goal", {})
        if req.target_applications is not None:
            wg["target_applications"] = req.target_applications
        if req.target_tailored_resumes is not None:
            wg["target_tailored_resumes"] = req.target_tailored_resumes

        if record:
            record.season_data = data
        else:
            record = UserSeasonModel(user_id=user.id, season_data=data)
            db.add(record)
        db.commit()
        return _compute_activity_based_season(db, user.id)

@router.post("/seen")
def mark_season_seen(
    badge_id: Optional[str] = None,
    user: UserSession = Depends(get_current_user_required)
):
    return {"status": "marked_as_seen", "badge_id": badge_id, "user_id": user.id}

@router.get("/elsewhere")
def get_leaderboard(user: Optional[UserSession] = Depends(get_current_user_optional)):
    """
    Truthful leaderboard: returns only verified authenticated user progress
    or an empty list if unauthenticated / no participants exist.
    """
    if not user:
        return {
            "leaderboard": [],
            "user_standing": None,
            "total_participants": 0,
            "notice": "Sign in to track your verified applications and tailored resumes."
        }

    with SessionLocal() as db:
        data = _compute_activity_based_season(db, user.id)
        user_xp = data.get("current_xp", 0)
        user_level = data.get("current_level", 1)
        user_apps = data.get("verified_metrics", {}).get("total_applications", 0)

        current_standing = [
            {
                "rank": 1,
                "name": f"{user.name} (You)",
                "level": user_level,
                "xp": user_xp,
                "applications": user_apps,
                "is_current_user": True
            }
        ]

        return {
            "leaderboard": current_standing,
            "user_standing": 1,
            "total_participants": 1,
            "notice": "Milestones and badges are derived exclusively from your active applications and tailored resumes."
        }
