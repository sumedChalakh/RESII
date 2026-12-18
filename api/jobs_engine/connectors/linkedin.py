import datetime
import html
import re
from typing import Any, Dict, List, Optional

from api.config import settings
from api.jobs_engine.connectors.base import BaseJobConnector
from api.jobs_engine.normalizer import (
    extract_skills,
    infer_employment_type,
    infer_experience_level,
    infer_workplace_type,
)

_CARD_SPLIT_RE = re.compile(r'<div[^>]+class="[^"]*\bbase-card\b[^"]*"[^>]*>', re.IGNORECASE)
_URN_ID_RE = re.compile(r'data-entity-urn="urn:li:jobPosting:(\d+)"', re.IGNORECASE)
_URL_ID_RE = re.compile(r'/jobs/view/[^/?#]*?(\d+)(?:[/?#]|$)', re.IGNORECASE)
_LINK_RE = re.compile(r'<a[^>]+class="[^"]*\bbase-card__full-link\b[^"]*"[^>]+href="([^"]+)"', re.IGNORECASE)
_TITLE_RE = re.compile(r'<h3[^>]+class="[^"]*\bbase-search-card__title\b[^"]*"[^>]*>(.*?)</h3>', re.IGNORECASE | re.DOTALL)
_COMPANY_RE = re.compile(r'<h4[^>]+class="[^"]*\bbase-search-card__subtitle\b[^"]*"[^>]*>(.*?)</h4>', re.IGNORECASE | re.DOTALL)
_LOCATION_RE = re.compile(r'<span[^>]+class="[^"]*\bjob-search-card__location\b[^"]*"[^>]*>(.*?)</span>', re.IGNORECASE | re.DOTALL)
_TIME_RE = re.compile(r'<time[^>]+datetime="([^"]+)"[^>]*>(.*?)</time>', re.IGNORECASE | re.DOTALL)
_TAG_STRIP_RE = re.compile(r'<[^>]+>')


def _clean_html_text(raw: str) -> str:
    text = _TAG_STRIP_RE.sub(" ", raw or "")
    text = html.unescape(text)
    return re.sub(r'\s+', ' ', text).strip()


class LinkedInConnector(BaseJobConnector):
    """
    Connector for LinkedIn's public unauthenticated job search guest endpoint.
    Fetches job cards cleanly without bypassing any authentication or CAPTCHA gates.
    """

    def __init__(
        self,
        base_url: Optional[str] = None,
        timeout: Optional[float] = None,
        max_retries: Optional[int] = None,
    ):
        super().__init__(timeout=timeout, max_retries=max_retries)
        self.base_url = base_url or settings.jobs.LINKEDIN_JOBS_BASE_URL

    def parse_job_cards(self, html_text: str) -> List[Dict[str, Any]]:
        """Extracts structured job card dictionaries from LinkedIn guest search HTML."""
        if not html_text:
            return []

        parts = _CARD_SPLIT_RE.split(html_text)
        # Re-attach opening tag attributes captured before split? Actually URN is inside the opening div!
        # Use finditer on opening tag positions so we include the opening <div ...> attributes too.
        matches = list(_CARD_SPLIT_RE.finditer(html_text))
        cards: List[Dict[str, Any]] = []
        for idx, m in enumerate(matches):
            start = m.start()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(html_text)
            chunk = html_text[start:end]

            link_m = _LINK_RE.search(chunk)
            job_url = html.unescape(link_m.group(1)).split("?")[0].strip() if link_m else ""

            urn_m = _URN_ID_RE.search(chunk)
            url_id_m = _URL_ID_RE.search(job_url)
            ext_id = (urn_m.group(1) if urn_m else (url_id_m.group(1) if url_id_m else "")).strip()
            if not ext_id or not job_url:
                continue

            title_m = _TITLE_RE.search(chunk)
            comp_m = _COMPANY_RE.search(chunk)
            loc_m = _LOCATION_RE.search(chunk)
            time_m = _TIME_RE.search(chunk)

            title = _clean_html_text(title_m.group(1)) if title_m else ""
            company = _clean_html_text(comp_m.group(1)) if comp_m else ""
            location = _clean_html_text(loc_m.group(1)) if loc_m else ""
            posted_date = time_m.group(1).strip() if time_m else ""

            if not title:
                continue

            cards.append({
                "id": ext_id,
                "title": title,
                "company": company or "Employer",
                "location": location or settings.jobs.LINKEDIN_DEFAULT_LOCATION,
                "url": job_url,
                "posted_at": posted_date,
            })

        return cards

    def fetch_jobs(self, board_token: str = "", **kwargs) -> List[Dict[str, Any]]:
        """
        Fetches public job listings from LinkedIn guest search endpoint.
        Optional kwargs: query, location, pages, page_size.
        """
        query = kwargs.get("query") or settings.jobs.LINKEDIN_DEFAULT_QUERY
        location = kwargs.get("location") or settings.jobs.LINKEDIN_DEFAULT_LOCATION
        pages = int(kwargs.get("pages") or settings.jobs.LINKEDIN_SYNC_PAGES)
        page_size = int(kwargs.get("page_size") or settings.jobs.LINKEDIN_PAGE_SIZE)

        all_cards: List[Dict[str, Any]] = []
        seen_ids = set()

        for page in range(max(1, pages)):
            params = {
                "keywords": query,
                "location": location,
                "start": page * page_size,
            }
            try:
                resp = self._safe_get(self.base_url, params=params)
                if resp.status_code in (404, 429):
                    break
                resp.raise_for_status()
            except Exception as e:
                if page == 0 or not all_cards:
                    raise
                self.errors.append(f"Partial pagination stop at page {page + 1}: {str(e)[:120]}")
                break
            page_cards = self.parse_job_cards(resp.text)
            if not page_cards:
                break
            for card in page_cards:
                if card["id"] not in seen_ids:
                    seen_ids.add(card["id"])
                    all_cards.append(card)

        return all_cards

    def normalize_job(self, raw: Dict[str, Any], company_meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Normalizes a parsed LinkedIn job card into RESII JobListing schema."""
        ext_id = str(raw.get("id", "")).strip()
        title = (raw.get("title") or "").strip()
        company_name = (raw.get("company") or "Employer").strip()
        location = (raw.get("location") or settings.jobs.LINKEDIN_DEFAULT_LOCATION).strip()
        app_url = (raw.get("url") or "").strip()

        loc_lower = location.lower()
        city = location.split(",")[0].strip() if "," in location else None
        if "india" in loc_lower or any(c in loc_lower for c in ("bengaluru", "bangalore", "mumbai", "delhi", "hyderabad", "pune", "chennai", "noida", "gurgaon", "gurugram", "nagpur")):
            country = "India"
        elif any(us in loc_lower for us in ("united states", "usa", ", ca", ", ny", ", tx", ", wa")):
            country = "United States"
        else:
            country = settings.jobs.LINKEDIN_DEFAULT_LOCATION

        description = f"{title} at {company_name} ({location}). Apply directly via LinkedIn."
        workplace_type = infer_workplace_type(title, location, description)
        employment_type = infer_employment_type(title, description)
        experience_level = infer_experience_level(title, description)
        skills = extract_skills(f"{title} {description}")

        posted_raw = (raw.get("posted_at") or "").strip()
        if posted_raw and len(posted_raw) == 10:
            posted_at = f"{posted_raw}T00:00:00+00:00"
        elif posted_raw:
            posted_at = posted_raw
        else:
            posted_at = datetime.datetime.now(datetime.timezone.utc).isoformat()

        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

        return {
            "id": f"job_li_{ext_id}",
            "external_job_id": ext_id,
            "company_id": None,
            "company_name": company_name,
            "company_website": None,
            "source_name": "linkedin",
            "source_job_url": app_url,
            "job_title": title,
            "department": None,
            "description": description,
            "location": location,
            "city": city,
            "country": country,
            "workplace_type": workplace_type,
            "employment_type": employment_type,
            "experience_level": experience_level,
            "salary_min": None,
            "salary_max": None,
            "salary_currency": "INR" if country == "India" else "USD",
            "salary_formatted": None,
            "required_skills": skills[:6] if skills else ["Software Engineering"],
            "preferred_skills": skills[6:12] if len(skills) > 6 else [],
            "posted_at": posted_at,
            "expires_at": None,
            "application_url": app_url,
            "is_active": True,
            "verification_status": "unverified",
            "first_seen_at": now_iso,
            "last_seen_at": now_iso,
            "last_verified_at": now_iso,
            "created_at": now_iso,
            "updated_at": now_iso,
        }
