"""
Idempotent Phase 3 metadata backfill utility for existing `job_listings` rows.

Re-normalizes countries, states, functions, industries, normalized skills,
optional posting metadata, and (optionally) fixes experience/employment levels
without deleting or altering job IDs, descriptions, or application history.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List

from sqlalchemy import text
from sqlalchemy.orm import Session

from api.jobs_engine.normalizer import (
    infer_employment_type,
    infer_experience_level,
)
from api.jobs_engine.search.backend import (
    _CREATE_TRI_UPDATE_SQL,
    _CREATE_TRIGGER_UPDATE_SQL,
    rebuild_search_index,
)
from api.jobs_engine.taxonomy import (
    classify_job_functions,
    classify_job_industries,
    extract_posting_metadata,
    extract_skills_from_text,
    normalize_location_fields,
    normalize_skill_list,
)
from api.models import JobListingModel


def backfill_job_metadata(
    db: Session,
    batch_size: int = 500,
    fix_experience_levels: bool = True,
    normalize_countries: bool = True,
    rebuild_fts: bool = True,
) -> Dict[str, Any]:
    """
    Idempotently enriches existing `job_listings` records with Phase 3 taxonomy
    and metadata columns. Safe to run repeatedly on live or test databases.
    """
    processed = 0
    updated = 0
    experience_fixed = 0
    countries_normalized = 0

    is_sqlite = bool(db.bind and db.bind.dialect.name == "sqlite")
    paused_trigger = False
    if is_sqlite and rebuild_fts:
        # Pause per-row UPDATE triggers during bulk backfill; rebuild once at the end.
        db.execute(text("DROP TRIGGER IF EXISTS trg_job_listings_fts_au"))
        db.execute(text("DROP TRIGGER IF EXISTS trg_job_listings_tri_au"))
        db.commit()
        paused_trigger = True

    last_id = ""
    try:
        while True:
            batch: List[JobListingModel] = (
                db.query(JobListingModel)
                .filter(JobListingModel.id > last_id)
                .order_by(JobListingModel.id.asc())
                .limit(batch_size)
                .all()
            )
            if not batch:
                break

            for job in batch:
                last_id = job.id
                processed += 1
                changed = False

                title = job.job_title or ""
                desc = job.description or ""

                if normalize_countries:
                    norm_country, norm_state, norm_city = normalize_location_fields(
                        job.location,
                        raw_country=job.country,
                        existing_city=job.city,
                    )
                    if norm_country != job.country:
                        job.country = norm_country
                        countries_normalized += 1
                        changed = True
                    if norm_state != job.state:
                        job.state = norm_state
                        changed = True
                    if norm_city and not job.city:
                        job.city = norm_city
                        changed = True

                if fix_experience_levels:
                    new_exp = infer_experience_level(title, desc)
                    if new_exp != job.experience_level:
                        job.experience_level = new_exp
                        experience_fixed += 1
                        changed = True
                    new_emp = infer_employment_type(title, desc)
                    if new_emp != job.employment_type:
                        job.employment_type = new_emp
                        changed = True

                req_skills = normalize_skill_list(job.required_skills or [])
                pref_skills = normalize_skill_list(job.preferred_skills or [])
                extracted = extract_skills_from_text(f"{title} {desc[:2000]}")
                norm_skills = normalize_skill_list(req_skills + pref_skills + extracted)
                if norm_skills != (job.normalized_skills or []):
                    job.normalized_skills = norm_skills
                    changed = True

                fns = classify_job_functions(
                    title=title,
                    department=job.department,
                    skills=norm_skills,
                    description=desc,
                )
                if fns != (job.functions or []):
                    job.functions = fns
                    changed = True

                inds = classify_job_industries(
                    title=title,
                    company_name=job.company_name,
                    department=job.department,
                    description=desc,
                    functions=fns,
                )
                if inds != (job.industries or []):
                    job.industries = inds
                    changed = True

                meta = extract_posting_metadata(title, desc)
                if meta["is_paid"] is None and (job.salary_min is not None or job.salary_max is not None):
                    meta["is_paid"] = True

                if meta["internship_duration"] != job.internship_duration:
                    job.internship_duration = meta["internship_duration"]
                    changed = True
                if meta["is_paid"] != job.is_paid:
                    job.is_paid = meta["is_paid"]
                    changed = True
                if meta["degree_requirements"] != (job.degree_requirements or []):
                    job.degree_requirements = meta["degree_requirements"]
                    changed = True
                if meta["graduation_batch"] != job.graduation_batch:
                    job.graduation_batch = meta["graduation_batch"]
                    changed = True
                if meta["visa_sponsorship"] != job.visa_sponsorship:
                    job.visa_sponsorship = meta["visa_sponsorship"]
                    changed = True

                if changed:
                    updated += 1

            db.commit()
    finally:
        if paused_trigger:
            db.execute(text(_CREATE_TRIGGER_UPDATE_SQL))
            db.execute(text(_CREATE_TRI_UPDATE_SQL))
            db.commit()

    fts_result = None
    if rebuild_fts:
        fts_result = rebuild_search_index(db, batch_size=batch_size)

    return {
        "status": "completed",
        "processed": processed,
        "updated": updated,
        "experience_fixed": experience_fixed,
        "countries_normalized": countries_normalized,
        "fts_rebuild": fts_result,
    }
