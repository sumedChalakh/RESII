"""
Cross-source job identity normalization, similarity assessment, and safe deduplication.

Design invariants:
- Never delete existing `job_listings` rows or overwrite `job_applications` history.
- Never merge distinct postings from the same ATS with differing `external_job_id`s
  unless their canonical URLs or ATS requisition IDs match identically.
- Never merge separate office locations (e.g. Stockholm vs New York) just because title & company match.
- Always preserve full `source_provenance` on the surviving canonical job record.
"""

from __future__ import annotations

import datetime
import hashlib
import html
import re
import urllib.parse
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from sqlalchemy.orm import Session

from api.models import JobApplicationModel, JobDedupAuditModel, JobListingModel

SOURCE_PRIORITY: Dict[str, int] = {
    "greenhouse": 100,
    "lever": 100,
    "ashby": 95,
    "smartrecruiters": 90,
    "workable": 85,
    "direct": 85,
    "remotive": 60,
    "adzuna": 55,
    "jobicy": 50,
    "arbeitnow": 50,
    "linkedin": 45,
}

_TRACKING_PARAM_PREFIXES = ("utm_",)
_TRACKING_PARAMS = frozenset({
    "gh_src",
    "lever-source",
    "lever_origin",
    "ref",
    "referer",
    "referrer",
    "source",
    "src",
    "trk",
    "trkinfo",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "sid",
    "_hsenc",
    "_hsmi",
    "rb",
    "__hstc",
    "__hsfp",
    "hsctatracking",
})

_IDENTITY_QUERY_PARAMS = frozenset({
    "gh_jid",
    "jid",
    "jobid",
    "job_id",
    "id",
    "jk",
    "req",
    "requisition",
    "ashby_jid",
})

_COMPANY_SUFFIX_RE = re.compile(
    r"\b(?:inc\.?|incorporated|llc|ltd\.?|limited|corp\.?|corporation|gmbh|pvt\.?|private|"
    r"plc|ag|sa|bv|co\.?|ab|oy|as|aps|s\.a\.|s\.l\.)\b",
    re.IGNORECASE,
)

_GENDER_TAG_RE = re.compile(
    r"\((?:\s*[mwfdx]\s*/\s*[mwfdx](?:\s*/\s*[mwfdx])?\s*|all\s+genders?)\)",
    re.IGNORECASE,
)

_HTML_TAG_RE = re.compile(r"<[^>]+>")

_CITY_ALIASES: Dict[str, str] = {
    "bengaluru": "bangalore",
    "bangalore urban": "bangalore",
    "gurgaon": "gurugram",
    "new delhi": "delhi",
    "bombay": "mumbai",
    "madras": "chennai",
    "calcutta": "kolkata",
    "new york city": "new york",
    "nyc": "new york",
    "sf": "san francisco",
}


def normalize_application_url(url: Optional[str]) -> str:
    """
    Normalizes an application/job URL by stripping tracking query parameters,
    normalizing scheme/host/trailing slashes, and standardizing Lever `/apply` suffixes.
    Returns empty string for generic homepages without a meaningful job path/id.
    """
    raw = (url or "").strip()
    if not raw:
        return ""
    if raw.startswith("//"):
        raw = "https:" + raw

    try:
        parsed = urllib.parse.urlparse(raw)
    except Exception:
        return ""

    host = (parsed.hostname or "").lower().strip()
    if not host:
        return ""
    if host.startswith("www."):
        host = host[4:]

    scheme = "https" if parsed.scheme.lower() in ("http", "https", "") else parsed.scheme.lower()
    path = re.sub(r"/{2,}", "/", parsed.path or "/").rstrip("/") or "/"

    # Normalize Lever `<board>/<uuid>/apply` -> `<board>/<uuid>`
    if host == "jobs.lever.co" and path.endswith("/apply"):
        path = path[:-6] or "/"

    # Strip known tracking query params while preserving identity params & meaningful params
    kept_params: List[Tuple[str, str]] = []
    if parsed.query:
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False):
            kl = k.lower().strip()
            if kl.startswith(_TRACKING_PARAM_PREFIXES) or kl in _TRACKING_PARAMS:
                continue
            kept_params.append((kl, v.strip()))
    kept_params.sort()
    query_str = urllib.parse.urlencode(kept_params)

    # Guard against merging completely generic homepages like https://company.com/
    has_identity_query = any(k in _IDENTITY_QUERY_PARAMS for k, _ in kept_params)
    if path == "/" and not has_identity_query:
        return ""

    netloc = f"{host}:{parsed.port}" if parsed.port and parsed.port not in (80, 443) else host
    return urllib.parse.urlunparse((scheme, netloc, path, "", query_str, ""))


def extract_ats_requisition_key(url: Optional[str]) -> Optional[str]:
    """Extracts canonical `(ats_provider:requisition_id)` when identifiable from URL."""
    norm_u = normalize_application_url(url)
    if not norm_u:
        return None
    parsed = urllib.parse.urlparse(norm_u)
    host = parsed.netloc.lower()
    path = parsed.path
    q_dict = dict(urllib.parse.parse_qsl(parsed.query))

    if "gh_jid" in q_dict and q_dict["gh_jid"].isdigit():
        return f"greenhouse:{q_dict['gh_jid']}"
    m_gh = re.search(r"greenhouse\.io/[^/]+/jobs/(\d+)", f"{host}{path}")
    if m_gh:
        return f"greenhouse:{m_gh.group(1)}"

    m_lev = re.search(r"^jobs\.lever\.co/[^/]+/([0-9a-f-]{16,})", f"{host}{path}", re.IGNORECASE)
    if m_lev:
        return f"lever:{m_lev.group(1).lower()}"

    m_ash = re.search(r"^jobs\.ashbyhq\.com/[^/]+/([0-9a-f-]{16,})", f"{host}{path}", re.IGNORECASE)
    if m_ash:
        return f"ashby:{m_ash.group(1).lower()}"

    m_wk = re.search(r"^apply\.workable\.com/[^/]+/j/([a-z0-9]+)", f"{host}{path}", re.IGNORECASE)
    if m_wk:
        return f"workable:{m_wk.group(1).lower()}"

    m_li = re.search(r"linkedin\.com/jobs/view/[^/]*?(\d{6,})", f"{host}{path}")
    if m_li:
        return f"linkedin:{m_li.group(1)}"

    return None


def normalize_company_name(name: Optional[str]) -> str:
    txt = (name or "").strip().lower()
    if not txt:
        return ""
    txt = _COMPANY_SUFFIX_RE.sub(" ", txt)
    txt = re.sub(r"[^a-z0-9\s]", " ", txt)
    return re.sub(r"\s+", " ", txt).strip()


def normalize_title_for_dedup(title: Optional[str]) -> str:
    txt = (title or "").strip().lower()
    if not txt:
        return ""
    txt = _GENDER_TAG_RE.sub(" ", txt)
    txt = txt.replace("&", " and ")
    txt = re.sub(r"[^a-z0-9+#\s]", " ", txt)
    return re.sub(r"\s+", " ", txt).strip()


_REGION_AND_COUNTRY_TOKENS = frozenset({
    "remote", "distributed", "anywhere", "global", "hybrid", "worldwide",
    "india", "united states", "usa", "us", "uk", "united kingdom", "germany",
    "canada", "france", "spain", "italy", "ireland", "poland", "netherlands",
    "europe", "european union", "eu", "emea", "amer", "americas", "apac", "latam",
    "australia", "singapore", "japan", "brazil", "mexico",
})


def extract_city_token(location: Optional[str], city: Optional[str] = None) -> str:
    raw_city = (city or "").strip().lower()
    if raw_city:
        clean = re.sub(r"[^a-z0-9\s]", " ", raw_city)
        clean = re.sub(r"\s+", " ", clean).strip()
        if clean not in _REGION_AND_COUNTRY_TOKENS:
            return _CITY_ALIASES.get(clean, clean)

    loc = (location or "").strip().lower()
    if not loc:
        return ""
    if loc in _REGION_AND_COUNTRY_TOKENS:
        return ""
    first_seg = re.split(r"[,/|;]+", loc)[0].strip()
    first_seg = re.sub(r"\([^)]*\)", "", first_seg).strip()
    # Strip leading `remote` prefixes like "remote - us", "remote in the us", "remote, germany"
    first_seg = re.sub(r"^remote(?:\s+(?:in(?:\s+the)?|at|from|-|–|:))?\s*", "", first_seg).strip()
    first_seg = re.sub(r"[^a-z0-9\s]", " ", first_seg)
    first_seg = re.sub(r"\s+", " ", first_seg).strip()
    if not first_seg or first_seg in _REGION_AND_COUNTRY_TOKENS:
        return ""
    return _CITY_ALIASES.get(first_seg, first_seg)


def normalize_location_bucket(
    location: Optional[str],
    city: Optional[str] = None,
    country: Optional[str] = None,
    workplace_type: Optional[str] = None,
) -> str:
    cty = extract_city_token(location, city)
    ctry = re.sub(r"\s+", " ", (country or "").strip().lower())
    if ctry == "global":
        ctry = ""
    if not ctry and location:
        loc_l = location.lower()
        if any(k in loc_l for k in ("united states", "usa", "the us", "- us")):
            ctry = "united states"
        elif "united kingdom" in loc_l or re.search(r"\buk\b", loc_l):
            ctry = "united kingdom"
        elif "europe" in loc_l or "emea" in loc_l:
            ctry = "europe"
    if cty:
        return f"{cty}|{ctry}" if ctry else cty
    if (workplace_type or "").lower() == "remote" or "remote" in (location or "").lower() or ctry:
        return f"remote|{ctry}" if ctry else "remote"
    loc_clean = re.sub(r"[^a-z0-9\s]", " ", (location or "").lower())
    loc_clean = re.sub(r"\s+", " ", loc_clean).strip()
    return loc_clean or ctry or "unknown"


def compute_dedup_fingerprint(
    company_name: Optional[str],
    job_title: Optional[str],
    location: Optional[str],
    city: Optional[str] = None,
    country: Optional[str] = None,
    workplace_type: Optional[str] = None,
) -> str:
    nc = normalize_company_name(company_name)
    nt = normalize_title_for_dedup(job_title)
    lb = normalize_location_bucket(location, city, country, workplace_type)
    raw_key = f"{nc}|{nt}|{lb}"
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:32]


def _clean_description_words(description: Optional[str]) -> List[str]:
    if not description:
        return []
    txt = html.unescape(description)
    txt = _HTML_TAG_RE.sub(" ", txt)
    txt = re.sub(r"\s+", " ", txt).strip().lower()
    if len(txt) < 60:
        return []
    # Cap at leading ~2500 chars for O(1) bounded hashing on massive JD blobs
    return re.findall(r"[a-z0-9]+", txt[:2500])


def compute_description_containment(desc_a: Optional[str], desc_b: Optional[str]) -> float:
    """
    Computes 4-word shingle containment similarity between two descriptions.
    High containment handles aggregator postings that prepend/append boilerplate
    around the canonical ATS description. Returns -1.0 if either description is too short.
    """
    wa = _clean_description_words(desc_a)
    wb = _clean_description_words(desc_b)
    if len(wa) < 12 or len(wb) < 12:
        return -1.0

    sa = {" ".join(wa[i : i + 4]) for i in range(len(wa) - 3)}
    sb = {" ".join(wb[i : i + 4]) for i in range(len(wb) - 3)}
    if not sa or not sb:
        return -1.0

    overlap = len(sa & sb)
    containment = overlap / min(len(sa), len(sb))
    return round(containment, 4)


def assess_duplicate_pair(a: Any, b: Any) -> Tuple[bool, str, float]:
    """
    Evaluates whether two job records (ORM or dict/snapshot) represent the same posting.
    Returns `(should_merge, reason, confidence)`.
    """
    url_a = getattr(a, "canonical_url", None) or normalize_application_url(getattr(a, "application_url", None))
    url_b = getattr(b, "canonical_url", None) or normalize_application_url(getattr(b, "application_url", None))
    if url_a and url_b and url_a == url_b:
        return True, "canonical_url", 1.0

    req_a = extract_ats_requisition_key(getattr(a, "application_url", None))
    req_b = extract_ats_requisition_key(getattr(b, "application_url", None))
    if req_a and req_b and req_a == req_b:
        return True, "ats_requisition_id", 0.98

    src_a = (getattr(a, "source_name", "") or "").lower().strip()
    src_b = (getattr(b, "source_name", "") or "").lower().strip()
    ext_a = (getattr(a, "external_job_id", "") or "").strip()
    ext_b = (getattr(b, "external_job_id", "") or "").strip()

    # Never merge two distinct external requisitions from the SAME source without identical URL/req ID
    if src_a and src_b and src_a == src_b and ext_a != ext_b:
        return False, "same_source_distinct_requisition", 0.0

    comp_a = normalize_company_name(getattr(a, "company_name", None))
    comp_b = normalize_company_name(getattr(b, "company_name", None))
    title_a = normalize_title_for_dedup(getattr(a, "job_title", None))
    title_b = normalize_title_for_dedup(getattr(b, "job_title", None))
    if not comp_a or comp_a != comp_b or not title_a or title_a != title_b:
        return False, "distinct_company_or_title", 0.0

    city_a = extract_city_token(getattr(a, "location", None), getattr(a, "city", None))
    city_b = extract_city_token(getattr(b, "location", None), getattr(b, "city", None))
    if city_a and city_b and city_a != city_b:
        return False, "distinct_cities", 0.0

    ctry_a = (getattr(a, "country", None) or "").strip().lower()
    ctry_b = (getattr(b, "country", None) or "").strip().lower()
    if ctry_a and ctry_b and "global" not in (ctry_a, ctry_b) and ctry_a != ctry_b:
        return False, "distinct_countries", 0.0

    loc_a = normalize_location_bucket(
        getattr(a, "location", None), getattr(a, "city", None), getattr(a, "country", None), getattr(a, "workplace_type", None)
    )
    loc_b = normalize_location_bucket(
        getattr(b, "location", None), getattr(b, "city", None), getattr(b, "country", None), getattr(b, "workplace_type", None)
    )
    # Require compatible location bucket unless one side is generic remote in same country
    if loc_a != loc_b:
        remote_compat = (
            loc_a.startswith("remote") and loc_b.startswith("remote")
        ) or (
            not city_a and (loc_a == "remote" or loc_a == f"remote|{ctry_a}")
            and (getattr(a, "workplace_type", None) == "remote" or getattr(b, "workplace_type", None) == "remote")
        ) or (
            not city_b and (loc_b == "remote" or loc_b == f"remote|{ctry_b}")
            and (getattr(a, "workplace_type", None) == "remote" or getattr(b, "workplace_type", None) == "remote")
        )
        if not remote_compat and not (city_a and city_a == city_b):
            return False, "incompatible_location_bucket", 0.0

    sim = compute_description_containment(getattr(a, "description", None), getattr(b, "description", None))
    if sim >= 0.55:
        return True, "cross_source_identity_and_description", sim
    if sim < 0 and loc_a == loc_b:
        return True, "cross_source_identity_brief_card", 0.72

    return False, "low_description_similarity", max(0.0, sim)


def build_provenance_entry(job: Any) -> Dict[str, Any]:
    return {
        "job_id": getattr(job, "id", None),
        "source_name": getattr(job, "source_name", ""),
        "external_job_id": getattr(job, "external_job_id", ""),
        "application_url": getattr(job, "application_url", ""),
        "source_job_url": getattr(job, "source_job_url", ""),
    }


def _winner_sort_key(job: JobListingModel, applied_ids: Set[str]) -> Tuple[Any, ...]:
    src_prio = SOURCE_PRIORITY.get((job.source_name or "").lower(), 10)
    is_applied = 1 if job.id in applied_ids else 0
    is_verified = 1 if job.verification_status == "verified" else 0
    has_salary = 1 if (job.salary_min is not None or job.salary_max is not None) else 0
    desc_len = min(len(job.description or ""), 20000)
    skill_cnt = len(job.required_skills or []) + len(job.preferred_skills or [])
    return (is_applied, src_prio, is_verified, has_salary, desc_len, skill_cnt, job.posted_at or "", job.id)


def merge_job_metadata_into_winner(
    winner: JobListingModel,
    loser: JobListingModel,
    now_iso: str,
) -> None:
    """Preserves source provenance and keeps the best available description and metadata."""
    prov = list(winner.source_provenance or [])
    existing_keys = {(p.get("source_name"), p.get("external_job_id")) for p in prov if isinstance(p, dict)}

    for candidate in (winner, loser):
        key = (candidate.source_name, candidate.external_job_id)
        if key not in existing_keys:
            prov.append(build_provenance_entry(candidate))
            existing_keys.add(key)
        for p in (getattr(candidate, "source_provenance", None) or []):
            if isinstance(p, dict):
                pk = (p.get("source_name"), p.get("external_job_id"))
                if pk not in existing_keys:
                    prov.append(p)
                    existing_keys.add(pk)
    winner.source_provenance = prov

    # Keep longer non-empty description if loser has significantly richer copy
    w_clean = _clean_description_words(winner.description)
    l_clean = _clean_description_words(loser.description)
    if len(l_clean) > len(w_clean) + 25 and (len(loser.description or "") > len(winner.description or "")):
        winner.description = loser.description

    # Backfill missing salary / location / structured fields from loser
    if winner.salary_min is None and loser.salary_min is not None:
        winner.salary_min = loser.salary_min
        winner.salary_max = loser.salary_max
        winner.salary_currency = winner.salary_currency or loser.salary_currency
        winner.salary_formatted = winner.salary_formatted or loser.salary_formatted
    if not winner.city and loser.city:
        winner.city = loser.city
    if not winner.state and loser.state:
        winner.state = loser.state
    if (not winner.country or winner.country == "Global") and loser.country and loser.country != "Global":
        winner.country = loser.country
    if winner.internship_duration is None and loser.internship_duration is not None:
        winner.internship_duration = loser.internship_duration
    if winner.is_paid is None and loser.is_paid is not None:
        winner.is_paid = loser.is_paid
    if winner.visa_sponsorship is None and loser.visa_sponsorship is not None:
        winner.visa_sponsorship = loser.visa_sponsorship
    if winner.graduation_batch is None and loser.graduation_batch is not None:
        winner.graduation_batch = loser.graduation_batch

    # Merge skill / function / industry unions preserving order
    winner.required_skills = list(dict.fromkeys(list(winner.required_skills or []) + list(loser.required_skills or [])))[:20]
    winner.preferred_skills = list(dict.fromkeys(list(winner.preferred_skills or []) + list(loser.preferred_skills or [])))[:20]
    winner.normalized_skills = list(dict.fromkeys(list(winner.normalized_skills or []) + list(loser.normalized_skills or [])))[:30]
    winner.functions = list(dict.fromkeys(list(winner.functions or []) + list(loser.functions or [])))
    winner.industries = list(dict.fromkeys(list(winner.industries or []) + list(loser.industries or [])))

    if not winner.canonical_url:
        winner.canonical_url = normalize_application_url(winner.application_url)
    if not winner.dedup_fingerprint:
        winner.dedup_fingerprint = compute_dedup_fingerprint(
            winner.company_name, winner.job_title, winner.location, winner.city, winner.country, winner.workplace_type
        )
    winner.updated_at = now_iso


@dataclass
class DedupGroupPreview:
    winner_id: str
    winner_source: str
    winner_title: str
    winner_company: str
    loser_ids: List[str]
    loser_sources: List[str]
    reason: str
    confidence: float


_WINNER_SNAPSHOT_FIELDS: Tuple[str, ...] = (
    "description",
    "salary_min",
    "salary_max",
    "salary_currency",
    "salary_formatted",
    "city",
    "state",
    "country",
    "internship_duration",
    "is_paid",
    "visa_sponsorship",
    "graduation_batch",
    "required_skills",
    "preferred_skills",
    "normalized_skills",
    "functions",
    "industries",
    "source_provenance",
    "canonical_url",
    "dedup_fingerprint",
    "updated_at",
)


def _snapshot_winner(winner: JobListingModel) -> Dict[str, Any]:
    snap: Dict[str, Any] = {}
    for k in _WINNER_SNAPSHOT_FIELDS:
        val = getattr(winner, k, None)
        if isinstance(val, list):
            snap[k] = [dict(x) if isinstance(x, dict) else x for x in val]
        elif isinstance(val, dict):
            snap[k] = dict(val)
        else:
            snap[k] = val
    return snap


def deduplicate_job_listings(
    db: Session,
    *,
    dry_run: bool = True,
    sample_limit: int = 25,
) -> Dict[str, Any]:
    """
    Scans all active `job_listings` to detect cross-source and canonical-URL duplicates.
    When `dry_run=True`, makes zero DB writes and returns a detailed preview including
    rejected borderline candidates (for false-positive inspection).
    When `dry_run=False`, safely merges duplicates (idempotently), records durable
    pre-merge / post-merge snapshots in `job_dedup_audit`, sets `is_active=False`
    and `canonical_job_id` on merged losers without deleting rows, and preserves provenance.
    """
    merge_batch_id = f"dedup_{uuid.uuid4().hex[:12]}" if not dry_run else None
    active_jobs = db.query(JobListingModel).filter(JobListingModel.is_active == True).all()
    if not active_jobs:
        return {
            "dry_run": dry_run,
            "merge_batch_id": merge_batch_id,
            "active_scanned": 0,
            "duplicate_groups": 0,
            "duplicates_detected": 0,
            "duplicates_merged": 0,
            "rejected_borderline_count": 0,
            "sample_groups": [],
            "sample_rejected": [],
        }

    applied_ids: Set[str] = {
        str(jid)
        for (jid,) in db.query(JobApplicationModel.job_id).filter(JobApplicationModel.job_id.isnot(None)).all()
        if jid and not str(jid).startswith("custom_")
    }

    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

    # Precompute normalized keys in memory (and populate canonical columns when applying)
    comp_title_buckets: Dict[Tuple[str, str], List[JobListingModel]] = defaultdict(list)
    url_buckets: Dict[str, List[JobListingModel]] = defaultdict(list)
    req_buckets: Dict[str, List[JobListingModel]] = defaultdict(list)

    for job in active_jobs:
        c_url = normalize_application_url(job.application_url)
        if c_url:
            url_buckets[c_url].append(job)
        req_key = extract_ats_requisition_key(job.application_url)
        if req_key:
            req_buckets[req_key].append(job)
        comp_title_buckets[(normalize_company_name(job.company_name), normalize_title_for_dedup(job.job_title))].append(job)

    # Disjoint-set union over confirmed duplicate pairs, guarding against transitive
    # same-source requisition collisions (e.g. two distinct Greenhouse reqs via one aggregator)
    parent: Dict[str, str] = {j.id: j.id for j in active_jobs}
    comp_members: Dict[str, List[JobListingModel]] = {j.id: [j] for j in active_jobs}
    pair_reasons: Dict[str, Tuple[str, float]] = {}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x: str, y: str, reason: str, conf: float, allow_same_src: bool = False) -> bool:
        rx, ry = find(x), find(y)
        if rx == ry:
            return False
        if not allow_same_src:
            # Prevent merging two records from the same source with differing external_job_ids
            for ma in comp_members[rx]:
                for mb in comp_members[ry]:
                    sa = (ma.source_name or "").lower().strip()
                    sb = (mb.source_name or "").lower().strip()
                    if sa and sa == sb and ma.external_job_id != mb.external_job_id:
                        return False
        parent[ry] = rx
        comp_members[rx].extend(comp_members.pop(ry))
        pair_reasons[f"{min(x, y)}::{max(x, y)}"] = (reason, conf)
        return True

    # 1. Exact Canonical URL buckets
    for c_url, bucket in url_buckets.items():
        if len(bucket) > 1:
            anchor = bucket[0]
            for other in bucket[1:]:
                union(anchor.id, other.id, "canonical_url", 1.0, allow_same_src=True)

    # 2. Exact ATS Requisition ID buckets
    for req_key, bucket in req_buckets.items():
        if len(bucket) > 1:
            anchor = bucket[0]
            for other in bucket[1:]:
                union(anchor.id, other.id, "ats_requisition_id", 0.98, allow_same_src=True)

    # 3. Cross-source Company + Title candidate buckets
    rejected_samples: List[Dict[str, Any]] = []
    rejected_count = 0
    for (nc, nt), bucket in comp_title_buckets.items():
        if len(bucket) < 2 or not nc or not nt:
            continue
        bucket_sorted = sorted(bucket, key=lambda j: (SOURCE_PRIORITY.get((j.source_name or "").lower(), 10), j.id), reverse=True)
        for i in range(len(bucket_sorted)):
            a = bucket_sorted[i]
            for j_idx in range(i + 1, len(bucket_sorted)):
                b = bucket_sorted[j_idx]
                if find(a.id) == find(b.id):
                    continue
                ok, reason, conf = assess_duplicate_pair(a, b)
                if ok:
                    if not union(a.id, b.id, reason, conf, allow_same_src=False):
                        rejected_count += 1
                        if len(rejected_samples) < sample_limit:
                            rejected_samples.append({
                                "a_id": a.id,
                                "a_source": a.source_name,
                                "a_location": a.location,
                                "b_id": b.id,
                                "b_source": b.source_name,
                                "b_location": b.location,
                                "company": a.company_name,
                                "title": a.job_title,
                                "rejected_reason": "same_source_distinct_requisition",
                                "similarity": conf,
                            })
                elif a.source_name != b.source_name and reason in ("low_description_similarity", "distinct_cities", "distinct_countries"):
                    rejected_count += 1
                    if len(rejected_samples) < sample_limit:
                        rejected_samples.append({
                            "a_id": a.id,
                            "a_source": a.source_name,
                            "a_location": a.location,
                            "b_id": b.id,
                            "b_source": b.source_name,
                            "b_location": b.location,
                            "company": a.company_name,
                            "title": a.job_title,
                            "rejected_reason": reason,
                            "similarity": conf,
                        })

    # Collect merged groups
    groups_map: Dict[str, List[JobListingModel]] = defaultdict(list)
    for job in active_jobs:
        groups_map[find(job.id)].append(job)

    duplicate_groups = 0
    duplicates_detected = 0
    duplicates_merged = 0
    sample_groups: List[Dict[str, Any]] = []

    for root_id, members in groups_map.items():
        if len(members) < 2:
            continue
        duplicate_groups += 1
        members_sorted = sorted(members, key=lambda m: _winner_sort_key(m, applied_ids), reverse=True)
        winner = members_sorted[0]
        losers = members_sorted[1:]
        duplicates_detected += len(losers)

        # Pick representative merge reason
        rep_reason, rep_conf = ("cross_source_identity_and_description", 0.9)
        for l in losers:
            k = f"{min(winner.id, l.id)}::{max(winner.id, l.id)}"
            if k in pair_reasons:
                rep_reason, rep_conf = pair_reasons[k]
                break
            ok_r, r_str, r_conf = assess_duplicate_pair(winner, l)
            if ok_r:
                rep_reason, rep_conf = r_str, r_conf
                break

        if len(sample_groups) < sample_limit:
            sample_groups.append({
                "winner_id": winner.id,
                "winner_source": winner.source_name,
                "winner_title": winner.job_title,
                "winner_company": winner.company_name,
                "winner_location": winner.location,
                "loser_ids": [l.id for l in losers],
                "loser_sources": [l.source_name for l in losers],
                "reason": rep_reason,
                "confidence": rep_conf,
            })

        if not dry_run:
            for loser in losers:
                l_ok, l_reason, l_conf = assess_duplicate_pair(winner, loser)
                audit_reason = l_reason if l_ok else rep_reason
                audit_conf = float(l_conf if l_ok else rep_conf)

                prev_is_active = bool(loser.is_active)
                prev_verification_status = str(loser.verification_status or "verified")
                prev_canonical_job_id = loser.canonical_job_id
                prev_updated_at = str(loser.updated_at or now_iso)
                winner_prev = _snapshot_winner(winner)

                merge_job_metadata_into_winner(winner, loser, now_iso)
                winner_post = _snapshot_winner(winner)

                loser.is_active = False
                loser.canonical_job_id = winner.id
                loser.verification_status = "duplicate_merged"
                loser.updated_at = now_iso

                db.add(
                    JobDedupAuditModel(
                        id=f"daud_{uuid.uuid4().hex[:12]}",
                        merge_batch_id=merge_batch_id,
                        winner_id=winner.id,
                        loser_id=loser.id,
                        reason=audit_reason,
                        confidence=audit_conf,
                        loser_prev_is_active=prev_is_active,
                        loser_prev_verification_status=prev_verification_status,
                        loser_prev_canonical_job_id=prev_canonical_job_id,
                        loser_prev_updated_at=prev_updated_at,
                        winner_prev_snapshot=winner_prev,
                        winner_post_snapshot=winner_post,
                        status="applied",
                        merged_at=now_iso,
                    )
                )
                duplicates_merged += 1

    if not dry_run:
        db.commit()

    return {
        "dry_run": dry_run,
        "merge_batch_id": merge_batch_id,
        "active_scanned": len(active_jobs),
        "duplicate_groups": duplicate_groups,
        "duplicates_detected": duplicates_detected,
        "duplicates_merged": duplicates_merged,
        "rejected_borderline_count": rejected_count,
        "sample_groups": sample_groups,
        "sample_rejected": rejected_samples,
    }


def restore_dedup_merge(
    db: Session,
    *,
    merge_batch_id: Optional[str] = None,
    loser_id: Optional[str] = None,
    revert_all: bool = False,
) -> Dict[str, Any]:
    """
    Transactionally reverses soft-merged deduplication records using durable snapshots in
    `job_dedup_audit`. Preserves legitimate post-merge edits on both loser and winner records.
    """
    q = db.query(JobDedupAuditModel).filter(JobDedupAuditModel.status == "applied")
    if loser_id:
        q = q.filter(JobDedupAuditModel.loser_id == loser_id)
    elif merge_batch_id:
        q = q.filter(JobDedupAuditModel.merge_batch_id == merge_batch_id)
    elif not revert_all:
        latest = q.order_by(JobDedupAuditModel.merged_at.desc()).first()
        if not latest:
            return {
                "status": "noop",
                "merge_batch_id": None,
                "restored_count": 0,
                "skipped_post_merge_modified": 0,
                "winner_fields_preserved": 0,
            }
        merge_batch_id = latest.merge_batch_id
        q = db.query(JobDedupAuditModel).filter(
            JobDedupAuditModel.status == "applied",
            JobDedupAuditModel.merge_batch_id == merge_batch_id,
        )

    # Reverse chronologically descending so sequential multi-loser merges unwind cleanly
    audits = q.order_by(JobDedupAuditModel.merged_at.desc(), JobDedupAuditModel.id.desc()).all()
    if not audits:
        return {
            "status": "noop",
            "merge_batch_id": merge_batch_id,
            "restored_count": 0,
            "skipped_post_merge_modified": 0,
            "winner_fields_preserved": 0,
        }

    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    restored_count = 0
    skipped_post_merge_modified = 0
    winner_fields_preserved = 0

    for audit in audits:
        loser = db.query(JobListingModel).filter(JobListingModel.id == audit.loser_id).first()
        winner = db.query(JobListingModel).filter(JobListingModel.id == audit.winner_id).first()

        if loser is not None:
            # Only restore loser if it was not legitimately modified after merge (e.g. re-activated / re-verified by ATS sync)
            if loser.verification_status == "duplicate_merged" and loser.canonical_job_id == audit.winner_id:
                loser.is_active = bool(audit.loser_prev_is_active)
                loser.verification_status = audit.loser_prev_verification_status
                loser.canonical_job_id = audit.loser_prev_canonical_job_id
                loser.updated_at = audit.loser_prev_updated_at
                restored_count += 1
            else:
                skipped_post_merge_modified += 1

        if winner is not None and isinstance(audit.winner_prev_snapshot, dict) and isinstance(audit.winner_post_snapshot, dict):
            for field_name in _WINNER_SNAPSHOT_FIELDS:
                if field_name not in audit.winner_prev_snapshot or field_name not in audit.winner_post_snapshot:
                    continue
                curr_val = getattr(winner, field_name, None)
                post_val = audit.winner_post_snapshot[field_name]
                prev_val = audit.winner_prev_snapshot[field_name]
                if curr_val == post_val:
                    setattr(winner, field_name, prev_val)
                elif field_name != "updated_at":
                    # Preserve legitimate post-merge edit made to this winner field
                    winner_fields_preserved += 1

        audit.status = "reverted"
        audit.reverted_at = now_iso

    db.commit()
    return {
        "status": "restored",
        "merge_batch_id": merge_batch_id,
        "restored_count": restored_count,
        "skipped_post_merge_modified": skipped_post_merge_modified,
        "winner_fields_preserved": winner_fields_preserved,
    }
