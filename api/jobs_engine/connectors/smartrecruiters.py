from typing import Dict, Any, List, Optional, Tuple
import datetime
from api.jobs_engine.connectors.base import BaseJobConnector
from api.jobs_engine.normalizer import (
    strip_html,
    extract_skills,
    infer_workplace_type,
    infer_experience_level,
    infer_employment_type,
    parse_salary,
)


def _extract_smartrecruiters_detail_description(detail_payload: Any) -> str:
    """Safely extracts and cleans full description sections from SmartRecruiters posting detail JSON."""
    if not isinstance(detail_payload, dict):
        return ""
    job_ad = detail_payload.get("jobAd")
    if not isinstance(job_ad, dict):
        return ""
    sections = job_ad.get("sections")
    if not isinstance(sections, dict):
        return ""

    parts: List[str] = []
    for key in ("companyDescription", "jobDescription", "qualifications", "additionalInformation"):
        sec = sections.get(key)
        if isinstance(sec, dict):
            title = (sec.get("title") or "").strip()
            raw_text = sec.get("text") or ""
            clean_text = strip_html(str(raw_text)).strip()
            if clean_text:
                parts.append(f"{title}: {clean_text}" if title else clean_text)
    return "\n\n".join(parts).strip()


class SmartRecruitersConnector(BaseJobConnector):
    """
    Connector for the official public SmartRecruiters Job Posting API.
    Endpoint: https://api.smartrecruiters.com/v1/companies/{company_identifier}/postings
    Free, unauthenticated, official public access.
    """

    BASE_URL = "https://api.smartrecruiters.com/v1/companies"

    def fetch_posting_detail(self, board_token: str, posting_id: str) -> Optional[Dict[str, Any]]:
        """Fetches full posting JSON including `jobAd.sections` safely without crashing batch sync."""
        token = (board_token or "").strip()
        pid = (posting_id or "").strip()
        if not token or not pid:
            return None
        url = f"{self.BASE_URL}/{token}/postings/{pid}"
        try:
            resp = self._safe_get(url)
            if resp.status_code in (404, 410):
                return None
            if resp.status_code >= 400:
                return None
            data = self._safe_json(resp, url)
            return data if isinstance(data, dict) else None
        except Exception as e:
            msg = f"Detail fetch skipped for {token}/{pid}: {str(e)[:120]}"
            if msg not in self.errors:
                self.errors.append(msg)
            self._logger.warning(msg)
            return None

    def fetch_jobs(self, board_token: str, **kwargs) -> List[Dict[str, Any]]:
        """
        Fetches public job postings for a given company identifier with full multi-page
        pagination, partial-page resilience, and selective full-description enrichment.
        """
        token = (board_token or "").strip()
        if not token:
            return []
        url = f"{self.BASE_URL}/{token}/postings"
        limit = max(1, int(kwargs.get("limit", 100)))
        offset = max(0, int(kwargs.get("offset", 0)))
        max_pages = kwargs.get("max_pages", 25)
        max_pages = 25 if max_pages is None else max(1, int(max_pages))
        fetch_details = bool(kwargs.get("fetch_details", True))
        existing_meta: Dict[str, Tuple[str, bool]] = kwargs.get("existing_postings") or {}

        all_postings: List[Dict[str, Any]] = []
        seen_ids = set()

        for page in range(max_pages):
            params = {"offset": offset + (page * limit), "limit": limit}
            try:
                resp = self._safe_get(url, params=params)
                if resp.status_code == 404:
                    if page == 0:
                        return []
                    break
                resp.raise_for_status()
                data = self._safe_json(resp, url)
                if not isinstance(data, dict):
                    raise ValueError("Unexpected SmartRecruiters JSON structure (expected object)")
            except Exception as e:
                if page == 0 or not all_postings:
                    raise
                msg = f"Partial pagination stop at page {page + 1} for {token}: {str(e)[:120]}"
                self.errors.append(msg)
                self._logger.warning(msg)
                break

            postings = data.get("content") or []
            if not isinstance(postings, list) or not postings:
                break

            for p in postings:
                if not isinstance(p, dict):
                    continue
                pid = str(p.get("id") or "").strip()
                if pid and pid in seen_ids:
                    continue
                if pid:
                    seen_ids.add(pid)
                all_postings.append(p)

            total_found = int(data.get("totalFound") or 0)
            if (total_found and len(all_postings) >= total_found) or len(postings) < limit:
                break

        # Selective detail fetching: skip unchanged jobs that already have rich DB descriptions
        if fetch_details:
            for p in all_postings:
                if p.get("jobAd"):
                    continue
                pid = str(p.get("id") or "").strip()
                rel_date = str(p.get("releasedDate") or "")
                cached_entry = existing_meta.get(pid)
                if cached_entry is not None:
                    cached_posted_at, has_rich_desc = cached_entry
                    if has_rich_desc and cached_posted_at == rel_date and rel_date:
                        p["_reuse_existing_description"] = True
                        continue
                detail = self.fetch_posting_detail(token, pid)
                if detail:
                    p["_detail_payload"] = detail
                    if detail.get("jobAd"):
                        p["jobAd"] = detail["jobAd"]

        return all_postings

    def normalize_job(self, raw: Dict[str, Any], company_meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Normalizes SmartRecruiters posting JSON into RESII JobListing schema."""
        meta = company_meta or {}
        raw_comp = raw.get("company") if isinstance(raw.get("company"), dict) else {}
        comp_name = (meta.get("name") or raw_comp.get("name") or "Employer").strip()
        comp_id = meta.get("id")
        comp_website = meta.get("website_url")
        default_country = meta.get("country", "India")
        board_token = (meta.get("ats_board_token") or raw_comp.get("identifier") or "company").strip()

        raw_id = str(raw.get("id") or "").strip()
        title = (raw.get("name") or "").strip()

        # Location details
        loc_data = raw.get("location") if isinstance(raw.get("location"), dict) else {}
        city = loc_data.get("city")
        country_code = str(loc_data.get("country") or "").lower()
        full_location = loc_data.get("fullLocation") or city or "Remote"

        # Map country
        country = "India" if country_code == "in" else ("United States" if country_code == "us" else ("Global" if not country_code else country_code.upper()))
        if default_country == "India" and (country_code == "in" or "india" in str(full_location).lower()):
            country = "India"

        # Extract rich description if present, else clean synthesized placeholder
        detail_desc = _extract_smartrecruiters_detail_description(raw.get("_detail_payload") or raw)
        if not detail_desc and isinstance(raw.get("description"), str):
            detail_desc = strip_html(raw["description"]).strip()

        # Department / Function
        dept_obj = raw.get("department") if isinstance(raw.get("department"), dict) else {}
        fn_obj = raw.get("function") if isinstance(raw.get("function"), dict) else {}
        dept = dept_obj.get("label") or fn_obj.get("label")

        clean_desc = detail_desc or f"{title} at {comp_name}. Location: {full_location}. Department: {dept or 'General'}."

        # Workplace type
        is_remote = bool(loc_data.get("remote", False))
        is_hybrid = bool(loc_data.get("hybrid", False))
        if is_remote:
            workplace_type = "remote"
        elif is_hybrid:
            workplace_type = "hybrid"
        else:
            workplace_type = infer_workplace_type(title, str(full_location), clean_desc)

        # Employment type & Experience level
        emp_obj = raw.get("typeOfEmployment") if isinstance(raw.get("typeOfEmployment"), dict) else {}
        emp_type_raw = emp_obj.get("label") or emp_obj.get("id") or ""
        employment_type = infer_employment_type(str(emp_type_raw or title), clean_desc)

        exp_obj = raw.get("experienceLevel") if isinstance(raw.get("experienceLevel"), dict) else {}
        exp_raw = exp_obj.get("label") or exp_obj.get("id") or ""
        experience_level = infer_experience_level(f"{title} {exp_raw}", clean_desc)

        s_min, s_max, s_curr, s_formatted = parse_salary(
            None, None, "INR" if country == "India" else "USD", clean_desc
        )
        skills = extract_skills(f"{title} {clean_desc} {dept or ''}")

        posted_at = raw.get("releasedDate")
        if not posted_at:
            posted_at = datetime.datetime.now(datetime.timezone.utc).isoformat()

        app_url = f"https://jobs.smartrecruiters.com/{board_token}/{raw_id}" if raw_id else ""
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

        return {
            "id": f"job_sr_{board_token[:12]}_{raw_id[:16]}",
            "external_job_id": raw_id,
            "company_id": comp_id,
            "company_name": comp_name,
            "company_website": comp_website,
            "source_name": "smartrecruiters",
            "source_job_url": raw.get("ref") or app_url,
            "job_title": title,
            "department": dept,
            "description": clean_desc,
            "location": str(full_location),
            "city": city,
            "country": country,
            "workplace_type": workplace_type,
            "employment_type": employment_type,
            "experience_level": experience_level,
            "salary_min": s_min,
            "salary_max": s_max,
            "salary_currency": s_curr,
            "salary_formatted": s_formatted,
            "required_skills": skills[:6] if skills else ["Software Engineering"],
            "preferred_skills": skills[6:12] if len(skills) > 6 else [],
            "posted_at": str(posted_at),
            "expires_at": None,
            "application_url": app_url,
            "is_active": True,
            "verification_status": "verified",
            "first_seen_at": now_iso,
            "last_seen_at": now_iso,
            "last_verified_at": now_iso,
            "created_at": now_iso,
            "updated_at": now_iso,
            "_reuse_existing_description": bool(raw.get("_reuse_existing_description", False)),
        }
