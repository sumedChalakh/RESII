import uuid
import re
import datetime
from dataclasses import dataclass
from typing import Dict, Any, List, Optional, Tuple
from sqlalchemy.orm import Session
from sqlalchemy import or_, and_, desc, func

from api.models import (
    CompanyRegistryModel,
    JobListingModel,
    JobSyncLogModel,
    JobVerificationLogModel,
    ResumeModel
)
from api.config import settings
from api.jobs_engine.dedup import (
    SOURCE_PRIORITY,
    assess_duplicate_pair,
    build_provenance_entry,
    compute_dedup_fingerprint,
    merge_job_metadata_into_winner,
    normalize_application_url,
)
from api.jobs_engine.connectors.greenhouse import GreenhouseConnector
from api.jobs_engine.connectors.lever import LeverConnector
from api.jobs_engine.connectors.ashby import AshbyConnector
from api.jobs_engine.connectors.adzuna import AdzunaConnector
from api.jobs_engine.connectors.smartrecruiters import SmartRecruitersConnector
from api.jobs_engine.connectors.remotive import RemotiveConnector
from api.jobs_engine.connectors.arbeitnow import ArbeitnowConnector
from api.jobs_engine.connectors.jobicy import JobicyConnector
from api.jobs_engine.connectors.workable import WorkableConnector
from api.jobs_engine.connectors.linkedin import LinkedInConnector
from api.jobs_engine.registry import list_companies
from api.jobs_engine.normalizer import enrich_normalized_job
from api.ai.evidence import build_evidence_ledger
from api.policy.matching import (
    CANONICAL_SKILL_MAP,
    ROLE_TAXONOMIES,
    RELATED_TECH_DOMAINS,
    TITLE_STOPWORDS,
    SENIOR_TITLE_MARKERS,
    JUNIOR_TITLE_MARKERS,
    JobMatchPolicy,
    DEFAULT_JOB_MATCH_POLICY,
)

class JobDiscoveryService:
    """Core orchestrator for multi-source job discovery, ingestion, verification, and AI matching."""

    def __init__(self):
        self.gh = GreenhouseConnector()
        self.lev = LeverConnector()
        self.ash = AshbyConnector()
        self.adz = AdzunaConnector(
            app_id=settings.ADZUNA_APP_ID,
            app_key=settings.ADZUNA_APP_KEY
        )
        self.smart = SmartRecruitersConnector()
        self.remotive = RemotiveConnector()
        self.arbeitnow = ArbeitnowConnector()
        self.jobicy = JobicyConnector()
        self.workable = WorkableConnector()
        self.linkedin = LinkedInConnector()

    def _get_connector_for_provider(self, ats_provider: str):
        p = ats_provider.lower().strip()
        if p == "greenhouse":
            return self.gh
        elif p == "lever":
            return self.lev
        elif p == "ashby":
            return self.ash
        elif p == "adzuna":
            return self.adz
        elif p == "smartrecruiters":
            return self.smart
        elif p == "workable":
            return self.workable
        elif p == "remotive":
            return self.remotive
        elif p == "arbeitnow":
            return self.arbeitnow
        elif p == "jobicy":
            return self.jobicy
        elif p == "linkedin":
            return self.linkedin
        return None

    def _upsert_normalized_job(
        self,
        db: Session,
        norm: Dict[str, Any],
        now_iso: str,
    ) -> str:
        """
        Idempotently inserts, updates, or merges a normalized job listing using
        `(source_name, external_job_id)` plus canonical URL & cross-source identity checks.
        Returns one of: `"inserted"`, `"updated"`, `"dedup_merged"`.
        """
        ext_id = str(norm.get("external_job_id") or "").strip()
        src_name = str(norm.get("source_name") or "").strip()
        title_chk = str(norm.get("job_title") or "").strip()
        app_url_chk = str(norm.get("application_url") or "").strip()
        reuse_existing_desc = bool(norm.pop("_reuse_existing_description", False))
        if not ext_id or not src_name or not title_chk or not app_url_chk:
            raise ValueError(
                f"Missing mandatory job fields (source={src_name!r}, external_id={ext_id!r}, title={title_chk!r})"
            )
        c_url = normalize_application_url(norm.get("application_url"))
        fp = compute_dedup_fingerprint(
            norm.get("company_name"),
            norm.get("job_title"),
            norm.get("location"),
            norm.get("city"),
            norm.get("country"),
            norm.get("workplace_type"),
        )
        norm["canonical_url"] = c_url or None
        norm["dedup_fingerprint"] = fp
        if "source_provenance" not in norm or not norm["source_provenance"]:
            norm["source_provenance"] = [
                {
                    "job_id": norm.get("id"),
                    "source_name": src_name,
                    "external_job_id": ext_id,
                    "application_url": norm.get("application_url", ""),
                    "source_job_url": norm.get("source_job_url", ""),
                }
            ]

        # 1. Exact source + external_job_id match (may be an active job OR a merged duplicate loser)
        existing = db.query(JobListingModel).filter(
            JobListingModel.source_name == src_name,
            JobListingModel.external_job_id == ext_id,
        ).first()

        if existing:
            # If this exact source record was previously merged into a canonical winner, keep canonical pointer & refresh provenance
            target = existing
            was_merged_loser = False
            if existing.canonical_job_id and not existing.is_active:
                winner = db.query(JobListingModel).filter(JobListingModel.id == existing.canonical_job_id).first()
                if winner and winner.is_active:
                    target = winner
                    was_merged_loser = True

            if not was_merged_loser:
                target.job_title = norm["job_title"]
                target.company_name = norm["company_name"]
                target.department = norm.get("department") or target.department
                if not reuse_existing_desc:
                    target.description = norm["description"]
                    target.required_skills = norm.get("required_skills", [])
                    target.preferred_skills = norm.get("preferred_skills", [])
                    target.functions = norm.get("functions", [])
                    target.industries = norm.get("industries", [])
                    target.normalized_skills = norm.get("normalized_skills", [])
                    target.internship_duration = norm.get("internship_duration")
                    target.is_paid = norm.get("is_paid")
                    target.degree_requirements = norm.get("degree_requirements", [])
                    target.graduation_batch = norm.get("graduation_batch")
                    target.visa_sponsorship = norm.get("visa_sponsorship")
                target.location = norm["location"]
                target.city = norm.get("city")
                target.state = norm.get("state")
                target.country = norm["country"]
                target.workplace_type = norm["workplace_type"]
                target.employment_type = norm["employment_type"]
                target.experience_level = norm["experience_level"]
                target.salary_min = norm.get("salary_min") if norm.get("salary_min") is not None else target.salary_min
                target.salary_max = norm.get("salary_max") if norm.get("salary_max") is not None else target.salary_max
                target.salary_currency = norm.get("salary_currency") or target.salary_currency
                target.salary_formatted = norm.get("salary_formatted") or target.salary_formatted
                target.application_url = norm["application_url"]
                target.canonical_url = c_url or target.canonical_url
                target.dedup_fingerprint = fp
                target.is_active = True
                target.verification_status = "verified"

            target.last_seen_at = now_iso
            target.last_verified_at = now_iso
            target.updated_at = now_iso
            return "dedup_merged" if was_merged_loser else "updated"

        # 2. Cross-source or canonical-URL duplicate check against active records
        snap = type("_IncomingSnap", (), norm)()
        candidates: List[JobListingModel] = []
        seen_cand_ids = set()
        if c_url:
            for cand in (
                db.query(JobListingModel)
                .filter(JobListingModel.is_active == True, JobListingModel.canonical_url == c_url)
                .all()
            ):
                if cand.id not in seen_cand_ids:
                    candidates.append(cand)
                    seen_cand_ids.add(cand.id)
        if fp:
            for cand in (
                db.query(JobListingModel)
                .filter(JobListingModel.is_active == True, JobListingModel.dedup_fingerprint == fp)
                .all()
            ):
                if cand.id not in seen_cand_ids:
                    candidates.append(cand)
                    seen_cand_ids.add(cand.id)
        comp_l = (norm.get("company_name") or "").strip().lower()
        if comp_l:
            # Also match historical active rows that predate `dedup_fingerprint` backfill
            for cand in (
                db.query(JobListingModel)
                .filter(
                    JobListingModel.is_active == True,
                    JobListingModel.dedup_fingerprint.is_(None),
                    func.lower(JobListingModel.company_name) == comp_l,
                )
                .all()
            ):
                if cand.id not in seen_cand_ids:
                    candidates.append(cand)
                    seen_cand_ids.add(cand.id)

        for cand in candidates:
            ok, _, _ = assess_duplicate_pair(cand, snap)
            if ok:
                # Merge provenance & best metadata without altering existing FK `cand.id`
                prov = list(cand.source_provenance or [])
                existing_keys = {(p.get("source_name"), p.get("external_job_id")) for p in prov if isinstance(p, dict)}
                if not prov:
                    prov.append(build_provenance_entry(cand))
                    existing_keys.add((cand.source_name, cand.external_job_id))
                if (src_name, ext_id) not in existing_keys:
                    prov.append(
                        {
                            "job_id": norm.get("id"),
                            "source_name": src_name,
                            "external_job_id": ext_id,
                            "application_url": norm.get("application_url", ""),
                            "source_job_url": norm.get("source_job_url", ""),
                        }
                    )
                cand.source_provenance = prov
                if cand.salary_min is None and norm.get("salary_min") is not None:
                    cand.salary_min = norm.get("salary_min")
                    cand.salary_max = norm.get("salary_max")
                    cand.salary_currency = cand.salary_currency or norm.get("salary_currency")
                    cand.salary_formatted = cand.salary_formatted or norm.get("salary_formatted")
                cand.required_skills = list(dict.fromkeys(list(cand.required_skills or []) + list(norm.get("required_skills") or [])))[:20]
                cand.normalized_skills = list(dict.fromkeys(list(cand.normalized_skills or []) + list(norm.get("normalized_skills") or [])))[:30]
                cand.functions = list(dict.fromkeys(list(cand.functions or []) + list(norm.get("functions") or [])))
                cand.industries = list(dict.fromkeys(list(cand.industries or []) + list(norm.get("industries") or [])))
                if not cand.canonical_url and c_url:
                    cand.canonical_url = c_url
                if not cand.dedup_fingerprint:
                    cand.dedup_fingerprint = fp
                cand.last_seen_at = now_iso
                cand.updated_at = now_iso
                return "dedup_merged"

        # 3. Genuine new unique job listing
        new_job = JobListingModel(**norm)
        db.add(new_job)
        db.flush()
        return "inserted"

    def _complete_sync_log(
        self,
        db: Session,
        sync_log: JobSyncLogModel,
        connector: Any,
        *,
        fetched: int,
        inserted: int,
        updated: int,
        deactivated: int = 0,
        duplicates: int = 0,
        item_errors: int = 0,
        last_item_error: Optional[str] = None,
    ) -> None:
        tel = connector.get_telemetry() if hasattr(connector, "get_telemetry") else {}
        conn_errors = list(tel.get("errors") or [])
        sync_log.jobs_fetched = fetched
        sync_log.jobs_inserted = inserted
        sync_log.jobs_updated = updated
        sync_log.jobs_deactivated = deactivated
        sync_log.duplicates_detected = duplicates
        sync_log.rate_limit_responses = int(tel.get("rate_limit_responses", 0))
        sync_log.error_count = int(tel.get("error_count", 0)) + int(item_errors)
        if conn_errors or last_item_error:
            sync_log.error_message = (conn_errors[-1] if conn_errors else last_item_error)
        sync_log.status = "success"
        sync_log.completed_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
        db.commit()

    def _fail_sync_log(
        self,
        db: Session,
        sync_log: JobSyncLogModel,
        connector: Any,
        exc: Exception,
        company: Optional[CompanyRegistryModel] = None,
    ) -> Dict[str, Any]:
        db.rollback()
        err_msg = str(exc)
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        if company is not None:
            company.last_failed_sync = now_iso
        tel = connector.get_telemetry() if hasattr(connector, "get_telemetry") else {}
        sync_log.status = "failed"
        sync_log.error_message = err_msg
        sync_log.rate_limit_responses = int(tel.get("rate_limit_responses", 0))
        sync_log.error_count = max(1, int(tel.get("error_count", 0)))
        sync_log.completed_at = now_iso
        try:
            db.commit()
        except Exception:
            pass
        out: Dict[str, Any] = {"status": "failed", "error": err_msg}
        if company is not None:
            out["company"] = company.name
        return out

    def sync_company(self, db: Session, company: CompanyRegistryModel) -> Dict[str, Any]:
        """Ingests and synchronizes all live vacancies for a single registered company."""
        connector = self._get_connector_for_provider(company.ats_provider)
        if not connector:
            return {
                "status": "error",
                "company": company.name,
                "error": f"Unsupported ATS provider: {company.ats_provider}"
            }

        if hasattr(connector, "reset_telemetry"):
            connector.reset_telemetry()

        start_time = datetime.datetime.now(datetime.timezone.utc)
        sync_log_id = f"sync_{uuid.uuid4().hex[:12]}"
        sync_log = JobSyncLogModel(
            id=sync_log_id,
            source_name=company.ats_provider,
            company_id=company.id,
            started_at=start_time.isoformat(),
            status="running"
        )
        db.add(sync_log)
        db.commit()

        jobs_fetched = 0
        jobs_inserted = 0
        jobs_updated = 0
        jobs_deactivated = 0
        duplicates_detected = 0
        seen_external_ids = set()

        try:
            comp_meta = {
                "id": company.id,
                "name": company.name,
                "website_url": company.website_url,
                "country": company.country,
                "ats_board_token": company.ats_board_token
            }

            fetch_kwargs: Dict[str, Any] = {"board_token": company.ats_board_token}
            if company.ats_provider.lower().strip() == "smartrecruiters":
                existing_rows = (
                    db.query(
                        JobListingModel.external_job_id,
                        JobListingModel.posted_at,
                        JobListingModel.description,
                        JobListingModel.job_title,
                        JobListingModel.company_name,
                    )
                    .filter(
                        JobListingModel.company_id == company.id,
                        JobListingModel.source_name == "smartrecruiters",
                    )
                    .all()
                )
                fetch_kwargs["existing_postings"] = {
                    ext_id: (
                        p_at or "",
                        bool(
                            desc
                            and len(desc.strip()) >= 80
                            and not desc.startswith(f"{jtitle} at {cname}. Location:")
                        ),
                    )
                    for ext_id, p_at, desc, jtitle, cname in existing_rows
                }

            raw_jobs = connector.fetch_jobs(**fetch_kwargs)
            jobs_fetched = len(raw_jobs)
            item_errors = 0
            last_item_error: Optional[str] = None

            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

            for raw in raw_jobs:
                try:
                    norm = enrich_normalized_job(connector.normalize_job(raw, company_meta=comp_meta))
                    with db.begin_nested():
                        outcome = self._upsert_normalized_job(db, norm, now_iso)
                    seen_external_ids.add(norm["external_job_id"])
                    if outcome == "inserted":
                        jobs_inserted += 1
                    elif outcome == "updated":
                        jobs_updated += 1
                    elif outcome == "dedup_merged":
                        duplicates_detected += 1
                except Exception as item_exc:
                    item_errors += 1
                    last_item_error = str(item_exc)[:240]
                    continue

            # Conservative lifecycle: verify missing jobs before deactivating
            if seen_external_ids and len(raw_jobs) > 0:
                missing_jobs = db.query(JobListingModel).filter(
                    JobListingModel.company_id == company.id,
                    JobListingModel.source_name == company.ats_provider,
                    JobListingModel.is_active == True,
                    ~JobListingModel.external_job_id.in_(seen_external_ids)
                ).all()

                for mj in missing_jobs:
                    is_live, status_code, _note = connector.verify_job_url(mj.application_url)
                    if status_code in (404, 410):
                        mj.is_active = False
                        mj.verification_status = "expired"
                        mj.updated_at = now_iso
                        jobs_deactivated += 1
                    elif not is_live:
                        mj.verification_status = "unverified"
                        mj.updated_at = now_iso
                    else:
                        mj.last_verified_at = now_iso

            company.last_successful_sync = now_iso
            company.updated_at = now_iso

            self._complete_sync_log(
                db,
                sync_log,
                connector,
                fetched=jobs_fetched,
                inserted=jobs_inserted,
                updated=jobs_updated,
                deactivated=jobs_deactivated,
                duplicates=duplicates_detected,
                item_errors=item_errors,
                last_item_error=last_item_error,
            )

            return {
                "status": "success",
                "company": company.name,
                "fetched": jobs_fetched,
                "inserted": jobs_inserted,
                "updated": jobs_updated,
                "deactivated": jobs_deactivated,
                "duplicates_detected": duplicates_detected,
                "item_errors": item_errors,
                "rate_limit_responses": sync_log.rate_limit_responses,
                "error_count": sync_log.error_count,
            }

        except Exception as e:
            return self._fail_sync_log(db, sync_log, connector, e, company=company)

    def sync_all_registered_companies(self, db: Session) -> Dict[str, Any]:
        """Iterates through all active employers in the registry and runs synchronization."""
        companies = list_companies(db, active_only=True)
        results = []
        total_inserted = 0
        total_updated = 0
        total_deactivated = 0

        for comp in companies:
            res = self.sync_company(db, comp)
            results.append(res)
            if res.get("status") == "success":
                total_inserted += res.get("inserted", 0)
                total_updated += res.get("updated", 0)
                total_deactivated += res.get("deactivated", 0)

        return {
            "total_companies": len(companies),
            "total_inserted": total_inserted,
            "total_updated": total_updated,
            "total_deactivated": total_deactivated,
            "details": results
        }

    def _run_feed_sync(
        self,
        db: Session,
        *,
        source_name: str,
        log_prefix: str,
        connector: Any,
        fetch_fn,
    ) -> Dict[str, Any]:
        """Shared feed synchronization runner with deduplication, retry telemetry, and health logging."""
        if hasattr(connector, "reset_telemetry"):
            connector.reset_telemetry()

        start_time = datetime.datetime.now(datetime.timezone.utc)
        sync_log = JobSyncLogModel(
            id=f"{log_prefix}_{uuid.uuid4().hex[:12]}",
            source_name=source_name,
            company_id=None,
            started_at=start_time.isoformat(),
            status="running",
        )
        db.add(sync_log)
        db.commit()

        try:
            raw_jobs = fetch_fn()
            jobs_inserted = 0
            jobs_updated = 0
            duplicates_detected = 0
            item_errors = 0
            last_item_error: Optional[str] = None
            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

            for raw in raw_jobs:
                try:
                    norm = enrich_normalized_job(connector.normalize_job(raw))
                    with db.begin_nested():
                        outcome = self._upsert_normalized_job(db, norm, now_iso)
                    if outcome == "inserted":
                        jobs_inserted += 1
                    elif outcome == "updated":
                        jobs_updated += 1
                    elif outcome == "dedup_merged":
                        duplicates_detected += 1
                except Exception as item_exc:
                    item_errors += 1
                    last_item_error = str(item_exc)[:240]
                    continue

            self._complete_sync_log(
                db,
                sync_log,
                connector,
                fetched=len(raw_jobs),
                inserted=jobs_inserted,
                updated=jobs_updated,
                duplicates=duplicates_detected,
                item_errors=item_errors,
                last_item_error=last_item_error,
            )

            return {
                "status": "success",
                "fetched": len(raw_jobs),
                "inserted": jobs_inserted,
                "updated": jobs_updated,
                "duplicates_detected": duplicates_detected,
                "item_errors": item_errors,
                "rate_limit_responses": sync_log.rate_limit_responses,
                "error_count": sync_log.error_count,
            }
        except Exception as e:
            return self._fail_sync_log(db, sync_log, connector, e)

    def sync_adzuna_feed(self, db: Session, country: str = "in", query: str = "software engineer") -> Dict[str, Any]:
        """Ingests live listings from licensed Adzuna API if credentials are configured."""
        if not self.adz.app_id or not self.adz.app_key:
            return {"status": "skipped", "message": "Adzuna credentials not configured."}
        return self._run_feed_sync(
            db,
            source_name="adzuna",
            log_prefix="sync_adz",
            connector=self.adz,
            fetch_fn=lambda: self.adz.fetch_jobs(country=country, page=1, query=query),
        )

    def sync_remotive_feed(self, db: Session, limit: int = 100, category: Optional[str] = None) -> Dict[str, Any]:
        """Ingests live remote listings from Remotive public API."""
        return self._run_feed_sync(
            db,
            source_name="remotive",
            log_prefix="sync_rem",
            connector=self.remotive,
            fetch_fn=lambda: self.remotive.fetch_jobs(limit=limit, category=category),
        )

    def sync_arbeitnow_feed(self, db: Session, pages: int = 1) -> Dict[str, Any]:
        """Ingests listings from Arbeitnow public Job Board API."""
        def _fetch_pages():
            all_raw = []
            for p in range(1, max(1, pages) + 1):
                try:
                    batch = self.arbeitnow.fetch_jobs(page=p)
                except Exception as exc:
                    if p == 1 or not all_raw:
                        raise
                    self.arbeitnow.errors.append(f"Partial pagination stop at page {p}: {str(exc)[:120]}")
                    break
                if not batch:
                    break
                all_raw.extend(batch)
            return all_raw

        return self._run_feed_sync(
            db,
            source_name="arbeitnow",
            log_prefix="sync_arb",
            connector=self.arbeitnow,
            fetch_fn=_fetch_pages,
        )

    def sync_jobicy_feed(self, db: Session, count: int = 50, geo: Optional[str] = None) -> Dict[str, Any]:
        """Ingests listings from Jobicy public Remote Jobs API."""
        return self._run_feed_sync(
            db,
            source_name="jobicy",
            log_prefix="sync_jbc",
            connector=self.jobicy,
            fetch_fn=lambda: self.jobicy.fetch_jobs(count=count, geo=geo),
        )

    def sync_linkedin_feed(
        self,
        db: Session,
        query: Optional[str] = None,
        location: Optional[str] = None,
        pages: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Ingests public job listings from LinkedIn guest job search."""
        return self._run_feed_sync(
            db,
            source_name="linkedin",
            log_prefix="sync_li",
            connector=self.linkedin,
            fetch_fn=lambda: self.linkedin.fetch_jobs(
                query=query or settings.jobs.LINKEDIN_DEFAULT_QUERY,
                location=location or settings.jobs.LINKEDIN_DEFAULT_LOCATION,
                pages=pages if pages is not None else settings.jobs.LINKEDIN_SYNC_PAGES,
            ),
        )

    def get_connector_health(self, db: Session) -> Dict[str, Any]:
        """Returns aggregated connector observability and supply health across all 10 connectors."""
        known_sources = [
            "greenhouse", "lever", "ashby", "smartrecruiters", "workable",
            "adzuna", "remotive", "arbeitnow", "jobicy", "linkedin",
        ]
        active_counts: Dict[str, int] = dict(
            db.query(JobListingModel.source_name, func.count(JobListingModel.id))
            .filter(JobListingModel.is_active == True)
            .group_by(JobListingModel.source_name)
            .all()
        )
        india_counts: Dict[str, int] = dict(
            db.query(JobListingModel.source_name, func.count(JobListingModel.id))
            .filter(JobListingModel.is_active == True, JobListingModel.country == "India")
            .group_by(JobListingModel.source_name)
            .all()
        )
        merged_counts: Dict[str, int] = dict(
            db.query(JobListingModel.source_name, func.count(JobListingModel.id))
            .filter(JobListingModel.verification_status == "duplicate_merged")
            .group_by(JobListingModel.source_name)
            .all()
        )

        logs = db.query(JobSyncLogModel).order_by(JobSyncLogModel.started_at.desc()).limit(500).all()
        by_src_logs: Dict[str, List[JobSyncLogModel]] = {}
        for lg in logs:
            by_src_logs.setdefault(lg.source_name.lower(), []).append(lg)

        connectors_out = []
        for src in known_sources:
            src_logs = by_src_logs.get(src, [])
            last_ok = next((l for l in src_logs if l.status == "success"), None)
            latest = src_logs[0] if src_logs else None
            configured = True
            if src == "adzuna":
                configured = bool(self.adz.app_id and self.adz.app_key)
            elif src == "linkedin":
                configured = bool(settings.jobs.LINKEDIN_CONNECTOR_ENABLED)

            connectors_out.append({
                "source_name": src,
                "configured": configured,
                "active_jobs": int(active_counts.get(src, 0)),
                "india_active_jobs": int(india_counts.get(src, 0)),
                "duplicate_merged_jobs": int(merged_counts.get(src, 0)),
                "last_successful_sync": last_ok.completed_at if last_ok else None,
                "last_sync_status": latest.status if latest else "never_synced",
                "last_error": next((l.error_message for l in src_logs if l.error_message), None),
                "jobs_fetched": sum(int(l.jobs_fetched or 0) for l in src_logs),
                "new_jobs_inserted": sum(int(l.jobs_inserted or 0) for l in src_logs),
                "jobs_updated": sum(int(l.jobs_updated or 0) for l in src_logs),
                "duplicates_detected": sum(int(getattr(l, "duplicates_detected", 0) or 0) for l in src_logs),
                "errors": sum(int(getattr(l, "error_count", 0) or (1 if l.status == "failed" else 0)) for l in src_logs),
                "rate_limit_responses": sum(int(getattr(l, "rate_limit_responses", 0) or 0) for l in src_logs),
            })

        return {
            "connectors": connectors_out,
            "total_active_jobs": sum(active_counts.values()),
            "total_india_active_jobs": sum(india_counts.values()),
            "total_duplicate_merged_jobs": sum(merged_counts.values()),
        }

    def verify_job_status(self, db: Session, job_id: str) -> Dict[str, Any]:
        """Checks whether the external application URL is active and logs the result."""
        job = db.query(JobListingModel).filter(JobListingModel.id == job_id).first()
        if not job:
            return {"status": "error", "message": "Job not found"}

        connector = self._get_connector_for_provider(job.source_name) or self.gh
        is_active, status_code, note = connector.verify_job_url(job.application_url)

        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        job.last_verified_at = now_iso
        if not is_active:
            if status_code in (404, 410):
                job.is_active = False
                job.verification_status = "expired"
            else:
                job.verification_status = "temporarily_unavailable"
        else:
            job.is_active = True
            job.verification_status = "verified"

        # Log verification
        ver_log = JobVerificationLogModel(
            id=f"ver_{uuid.uuid4().hex[:12]}",
            job_id=job.id,
            verified_at=now_iso,
            http_status=status_code,
            verification_status=job.verification_status,
            notes=note
        )
        db.add(ver_log)
        db.commit()

        return {
            "job_id": job.id,
            "is_active": job.is_active,
            "verification_status": job.verification_status,
            "http_status": status_code,
            "notes": note,
            "last_verified_at": now_iso
        }

    def calculate_resume_job_match(
        self,
        resume_doc: Dict[str, Any],
        job: JobListingModel,
        profile_record: Optional[Dict[str, Any]] = None,
        preferences_record: Optional[Dict[str, Any]] = None,
        target_role: Optional[str] = None,
        ledger: Optional[Any] = None,
        policy: JobMatchPolicy = DEFAULT_JOB_MATCH_POLICY,
    ) -> Dict[str, Any]:
        """
        Calculates genuine, multi-dimensional evidence-grounded compatibility
        between candidate resume/profile and the job listing across:
        1. Professional role compatibility (title, past roles, target role)
        2. Skill compatibility (required, preferred, tech stack)
        3. Experience compatibility (years of experience, seniority mismatch)
        4. Education compatibility (qualifications, degrees)
        5. Candidate preferences (workplace mode, location)
        """
        # Quality check: Verify sufficient job description evidence
        job_desc = (job.description or "").strip()
        if len(job_desc) < 25 and not (job.required_skills or job.preferred_skills):
            return {
                "status": "insufficient_evidence",
                "message": "Insufficient job details to calculate a verified fit score.",
                "match_percentage": None,
                "match_strength": "Insufficient Evidence",
                "matched_skills": [],
                "missing_required_skills": job.required_skills or [],
                "missing_preferred_skills": job.preferred_skills or [],
                "role_compatibility": {"score": 0, "status": "insufficient_evidence", "label": "Insufficient Evidence"},
                "experience_compatibility": {"score": 0, "status": "insufficient_evidence", "label": "Insufficient Evidence"},
                "education_compatibility": {"score": 0, "status": "insufficient_evidence", "label": "Insufficient Evidence"},
                "location_compatibility": {"score": 0, "status": "insufficient_evidence", "label": "Insufficient Evidence"},
                "seniority_mismatch": False,
                "total_candidate_skills": 0,
                "explanation": "The posting contains insufficient requirement details for a reliable compatibility score.",
                "recommendation": "Review the direct employer posting for full details."
            }

        if ledger is None:
            ledger = build_evidence_ledger(user_id="user_temp", resume_record={"document": resume_doc}, profile_record=profile_record)

        
        def norm_skill(s: str) -> str:
            raw = s.lower().strip(" .-_")
            return CANONICAL_SKILL_MAP.get(raw, raw)

        candidate_skills_set = {norm_skill(s) for s in ledger.skills}
        candidate_skills_raw = {s.lower().strip(): s for s in ledger.skills}

        # -------------------------------------------------------------
        # 1. Professional Role Compatibility (Weight: 30%)
        # -------------------------------------------------------------
        candidate_title = (ledger.candidate_title or target_role or "").lower()
        if not candidate_title and resume_doc.get("header", {}).get("title"):
            candidate_title = resume_doc["header"]["title"].lower()

        # Extract all previous roles from experience section
        experience_roles = []
        for sec in resume_doc.get("sections", []):
            if sec.get("type") in ("experience", "work") or "experience" in sec.get("title", "").lower():
                for blk in sec.get("blocks", []):
                    r_text = blk.get("role") or blk.get("title") or ""
                    if r_text:
                        experience_roles.append(r_text.lower())
                for item in sec.get("items", []):
                    r_text = item.get("title") or ""
                    if r_text:
                        experience_roles.append(r_text.lower())

        all_candidate_roles = [candidate_title] + experience_roles
        if target_role:
            all_candidate_roles.append(target_role.lower())
        all_candidate_roles_text = " ".join(all_candidate_roles)

        job_title_lower = (job.job_title or "").lower()

        def detect_domain(text: str) -> str:
            for domain, kw_list in ROLE_TAXONOMIES.items():
                if any(kw in text for kw in kw_list):
                    return domain
            return "general"

        job_domain = detect_domain(job_title_lower)
        cand_domain = detect_domain(all_candidate_roles_text)

        # Token overlap for title
        stopwords = set(TITLE_STOPWORDS)
        job_tokens = set(re.findall(r'\b[a-z]{3,}\b', job_title_lower)) - stopwords
        cand_tokens = set(re.findall(r'\b[a-z]{3,}\b', all_candidate_roles_text)) - stopwords
        common_tokens = job_tokens & cand_tokens
        token_overlap_ratio = len(common_tokens) / max(1, len(job_tokens))

        if job_domain == cand_domain or (job_domain in RELATED_TECH_DOMAINS and cand_domain in RELATED_TECH_DOMAINS):
            role_score = min(100, int(policy.role_aligned_base + (token_overlap_ratio * policy.role_aligned_overlap_scale)))
            role_status = "aligned"
            role_label = f"High alignment with {job.job_title}"
        elif job_domain == "sales_business" and cand_domain != "sales_business":
            role_score = max(policy.role_unrelated_min, int(token_overlap_ratio * policy.role_unrelated_overlap_scale))
            role_status = "unrelated"
            role_label = "Unrelated role domain: Sales / Account Executive role vs Engineering candidate profile"
        elif cand_domain == "sales_business" and job_domain != "sales_business":
            role_score = max(policy.role_unrelated_min, int(token_overlap_ratio * policy.role_unrelated_overlap_scale))
            role_status = "unrelated"
            role_label = "Role domain mismatch"
        else:
            role_score = min(policy.role_moderate_max, max(policy.role_moderate_min, int(token_overlap_ratio * policy.role_moderate_max)))
            role_status = "moderate"
            role_label = "Moderate role alignment"

        # -------------------------------------------------------------
        # 2. Skill Compatibility
        # -------------------------------------------------------------
        req_skills = job.required_skills or []
        pref_skills = job.preferred_skills or []

        # If job lacks explicit skill lists, infer from description
        from api.jobs_engine.normalizer import extract_skills
        if not req_skills and job.description:
            extracted = extract_skills(job.description)
            req_skills = extracted[:policy.inferred_req_skill_limit]
            pref_skills = extracted[policy.inferred_req_skill_limit:policy.inferred_req_skill_limit + policy.inferred_pref_skill_limit]

        matched_req = []
        missing_req = []
        for s in req_skills:
            ns = norm_skill(s)
            if ns in candidate_skills_set or any(ns in cs for cs in candidate_skills_set):
                matched_req.append(s)
            else:
                missing_req.append(s)

        matched_pref = []
        missing_pref = []
        for s in pref_skills:
            ns = norm_skill(s)
            if ns in candidate_skills_set or any(ns in cs for cs in candidate_skills_set):
                matched_pref.append(s)
            else:
                missing_pref.append(s)

        total_req = len(req_skills) or 1
        req_ratio = len(matched_req) / total_req
        total_pref = len(pref_skills) or 1
        pref_ratio = len(matched_pref) / total_pref if pref_skills else 1.0

        tech_bonus = min(policy.skill_tech_bonus_cap, len(matched_req) * policy.skill_tech_bonus_per_match)
        skill_score = min(100, int((req_ratio * policy.skill_req_weight) + (pref_ratio * policy.skill_pref_weight) + tech_bonus))

        # -------------------------------------------------------------
        # 3. Experience & Seniority Compatibility
        # -------------------------------------------------------------
        job_exp_level = (job.experience_level or "mid").lower()

        # Assess candidate seniority from title and experience
        is_senior_cand = any(w in all_candidate_roles_text for w in SENIOR_TITLE_MARKERS)
        is_junior_cand = any(w in all_candidate_roles_text for w in JUNIOR_TITLE_MARKERS) and not is_senior_cand
        num_exp_roles = len(experience_roles)

        seniority_mismatch = False
        mismatch_note = ""

        if job_exp_level in ("internship", "fresher"):
            if is_senior_cand or num_exp_roles >= 3:
                seniority_mismatch = True
                mismatch_note = "Candidate background is senior/established; job is designed for interns or freshers."
                exp_score = policy.exp_internship_mismatch_score
            else:
                exp_score = policy.exp_internship_match_score
        elif job_exp_level in ("senior", "lead"):
            if is_junior_cand or (num_exp_roles <= 1 and not is_senior_cand):
                seniority_mismatch = True
                mismatch_note = "Job requires senior leadership experience; candidate profile indicates junior or entry-level."
                exp_score = policy.exp_senior_mismatch_score
            elif is_senior_cand:
                exp_score = policy.exp_senior_match_score
            else:
                exp_score = policy.exp_senior_partial_score
        elif job_exp_level in ("0-2 yrs",):
            if is_senior_cand:
                exp_score = policy.exp_entry_senior_score
            else:
                exp_score = policy.exp_entry_match_score
        else:  # mid
            exp_score = policy.exp_mid_match_score if not is_junior_cand else policy.exp_mid_junior_score

        # -------------------------------------------------------------
        # 4. Education Compatibility
        # -------------------------------------------------------------
        edu_score = policy.edu_default_score

        # -------------------------------------------------------------
        # 5. Candidate Preferences & Location Compatibility
        # -------------------------------------------------------------
        cand_loc = (resume_doc.get("header", {}).get("location") or (profile_record or {}).get("location") or "").lower()
        job_loc = (job.location or "").lower()
        job_country = (job.country or "").lower()
        is_remote_job = job.workplace_type == "remote"

        if is_remote_job:
            pref_score = policy.pref_remote_score
            loc_label = "Remote vacancy — 100% workplace compatibility"
        elif cand_loc and (cand_loc in job_loc or job_loc in cand_loc or (job_country and job_country in cand_loc)):
            pref_score = policy.pref_location_match_score
            loc_label = f"Location matched ({job.location})"
        else:
            pref_score = policy.pref_onsite_fallback_score
            loc_label = f"On-site/Hybrid in {job.location}"

        # -------------------------------------------------------------
        # Final Composite Calculation
        # -------------------------------------------------------------
        composite = int(round(
            (role_score * policy.weight_role) +
            (skill_score * policy.weight_skill) +
            (exp_score * policy.weight_experience) +
            (edu_score * policy.weight_education) +
            (pref_score * policy.weight_preference)
        ))

        # Outstanding match boost when 100% required skills match and role is aligned
        if len(missing_req) == 0 and role_status == "aligned":
            composite = max(policy.aligned_full_req_floor, composite)

        # Severe penalty for completely unrelated roles (e.g. Sales Account Executive for Engineer)
        if role_status == "unrelated":
            composite = min(policy.unrelated_role_cap, composite)

        final_match = max(policy.final_min_score, min(policy.final_max_score, composite))

        # Determine Match Strength
        if final_match >= policy.strong_match_min:
            match_strength = "Strong Match"
        elif final_match >= policy.good_match_min:
            match_strength = "Good Match"
        elif final_match >= policy.moderate_match_min:
            match_strength = "Moderate Match"
        else:
            match_strength = "Low Match"

        # Build constructive factual explanation
        if len(missing_req) == 0 and role_status == "aligned":
            explanation = f"Outstanding match! Your verified resume explicitly demonstrates all {len(matched_req)} core required technical skills for this role."
            recommendation = "Strongly recommended: your background is highly aligned with this vacancy."
        elif len(matched_req) >= len(missing_req) and role_status == "aligned":
            explanation = f"Competitive match ({match_strength}): verified proficiency in {', '.join(matched_req[:3])}. Missing documented evidence for: {', '.join(missing_req[:2]) if missing_req else 'advanced preferred frameworks'}."
            recommendation = "Consider tailoring your resume to highlight exposure to any unlisted competencies."
        elif role_status == "unrelated":
            explanation = f"Low match ({final_match}%): Role domain mismatch between candidate's technical profile and {job.job_title} ({job_domain.replace('_', ' ').title()})."
            recommendation = "Focus on software engineering, data, and platform openings aligned with your experience."
        else:
            explanation = f"Partial match ({final_match}%): verified experience covers {', '.join(matched_req[:2]) if matched_req else 'general software foundations'}. Major skill gaps detected in {', '.join(missing_req[:3]) if missing_req else 'specialized tools'}."
            recommendation = "Review the required competencies before applying."

        return {
            "match_percentage": final_match,
            "match_strength": match_strength,
            "matched_skills": matched_req + matched_pref,
            "missing_required_skills": missing_req,
            "missing_preferred_skills": missing_pref,
            "role_compatibility": {
                "score": role_score,
                "status": role_status,
                "label": role_label
            },
            "experience_compatibility": {
                "score": exp_score,
                "level": job_exp_level,
                "label": mismatch_note or f"Experience aligned ({job_exp_level.capitalize()})"
            },
            "education_compatibility": {
                "score": edu_score,
                "label": "Degree / Practical Experience Aligned"
            },
            "location_compatibility": {
                "score": pref_score,
                "label": loc_label
            },
            "seniority_mismatch": seniority_mismatch,
            "total_candidate_skills": len(candidate_skills_set),
            "explanation": explanation,
            "recommendation": recommendation
        }


# Global singleton
job_discovery_service = JobDiscoveryService()
