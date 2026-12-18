"""
Search backend abstraction and SQLite FTS5 weighted-BM25 implementation.

Supports Phase 2 FTS5 + safe query parsing and Phase 3 multi-value Simplify-style
filters, function/industry taxonomy filtering, date range, and `exclude_applied`.
"""

from __future__ import annotations

import datetime
import functools
import json
import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from api.jobs_engine.search.query_parser import ParsedSearchQuery
from api.jobs_engine.taxonomy import (
    FUNCTION_CATALOG,
    INDUSTRY_CATALOG,
    COUNTRY_ALIASES,
    normalize_country_name,
)

logger = logging.getLogger("resii.jobs_search")

# Column weights matching the 11 columns of `job_listings_fts`:
#   0: job_id (UNINDEXED -> 0.0)
#   1: job_title (10.0 - highest)
#   2: company_name (6.0 - high)
#   3: required_skills (6.0 - high)
#   4: preferred_skills (3.5)
#   5: location (2.5)
#   6: employment_type (2.0)
#   7: experience_level (2.0)
#   8: industry (1.5)
#   9: job_function (4.0)
#  10: description (1.0 - lower than title & skills)
FTS5_BM25_WEIGHTS: Tuple[float, ...] = (0.0, 10.0, 6.0, 6.0, 3.5, 2.5, 2.0, 2.0, 1.5, 4.0, 1.0)
_BM25_WEIGHT_ARGS = ", ".join(str(w) for w in FTS5_BM25_WEIGHTS)

_CREATE_FTS_SQL = """
CREATE VIRTUAL TABLE IF NOT EXISTS job_listings_fts USING fts5(
    job_id UNINDEXED,
    job_title,
    company_name,
    required_skills,
    preferred_skills,
    location,
    employment_type,
    experience_level,
    industry,
    job_function,
    description,
    tokenize = 'porter unicode61'
)
"""

_CREATE_TRIGGER_INSERT_SQL = """
CREATE TRIGGER IF NOT EXISTS trg_job_listings_fts_ai
AFTER INSERT ON job_listings
WHEN NEW.is_active = 1
BEGIN
    INSERT INTO job_listings_fts(
        rowid, job_id, job_title, company_name,
        required_skills, preferred_skills, location,
        employment_type, experience_level, industry, job_function, description
    ) VALUES (
        NEW.rowid,
        NEW.id,
        coalesce(NEW.job_title, ''),
        coalesce(NEW.company_name, ''),
        replace(replace(replace(replace(coalesce(NEW.required_skills, '') || ' ' || coalesce(NEW.normalized_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' '),
        replace(replace(replace(replace(coalesce(NEW.preferred_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' '),
        trim(coalesce(NEW.location, '') || ' ' || coalesce(NEW.city, '') || ' ' || coalesce(NEW.state, '') || ' ' || coalesce(NEW.country, '')),
        replace(coalesce(NEW.employment_type, ''), '_', ' '),
        replace(coalesce(NEW.experience_level, ''), '_', ' '),
        trim(coalesce(NEW.department, '') || ' ' || replace(replace(replace(replace(coalesce(NEW.industries, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' ')),
        trim(coalesce(NEW.department, '') || ' ' || replace(replace(replace(replace(coalesce(NEW.functions, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' ')),
        coalesce(NEW.description, '')
    );
END
"""

_CREATE_TRIGGER_UPDATE_SQL = """
CREATE TRIGGER IF NOT EXISTS trg_job_listings_fts_au
AFTER UPDATE ON job_listings
BEGIN
    DELETE FROM job_listings_fts WHERE rowid = OLD.rowid;
    INSERT INTO job_listings_fts(
        rowid, job_id, job_title, company_name,
        required_skills, preferred_skills, location,
        employment_type, experience_level, industry, job_function, description
    )
    SELECT
        NEW.rowid,
        NEW.id,
        coalesce(NEW.job_title, ''),
        coalesce(NEW.company_name, ''),
        replace(replace(replace(replace(coalesce(NEW.required_skills, '') || ' ' || coalesce(NEW.normalized_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' '),
        replace(replace(replace(replace(coalesce(NEW.preferred_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' '),
        trim(coalesce(NEW.location, '') || ' ' || coalesce(NEW.city, '') || ' ' || coalesce(NEW.state, '') || ' ' || coalesce(NEW.country, '')),
        replace(coalesce(NEW.employment_type, ''), '_', ' '),
        replace(coalesce(NEW.experience_level, ''), '_', ' '),
        trim(coalesce(NEW.department, '') || ' ' || replace(replace(replace(replace(coalesce(NEW.industries, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' ')),
        trim(coalesce(NEW.department, '') || ' ' || replace(replace(replace(replace(coalesce(NEW.functions, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' ')),
        coalesce(NEW.description, '')
    WHERE NEW.is_active = 1;
END
"""

_CREATE_TRIGGER_DELETE_SQL = """
CREATE TRIGGER IF NOT EXISTS trg_job_listings_fts_ad
AFTER DELETE ON job_listings
BEGIN
    DELETE FROM job_listings_fts WHERE rowid = OLD.rowid;
END
"""

_CREATE_TRIGRAM_SQL = """
CREATE VIRTUAL TABLE IF NOT EXISTS job_listings_trigram USING fts5(
    job_id UNINDEXED,
    job_title,
    company_name,
    skills_text,
    tokenize = 'trigram'
)
"""

_CREATE_TRI_INSERT_SQL = """
CREATE TRIGGER IF NOT EXISTS trg_job_listings_tri_ai
AFTER INSERT ON job_listings
WHEN NEW.is_active = 1
BEGIN
    INSERT INTO job_listings_trigram(rowid, job_id, job_title, company_name, skills_text)
    VALUES (
        NEW.rowid,
        NEW.id,
        coalesce(NEW.job_title, ''),
        coalesce(NEW.company_name, ''),
        replace(replace(replace(replace(coalesce(NEW.required_skills, '') || ' ' || coalesce(NEW.normalized_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' ')
    );
END
"""

_CREATE_TRI_UPDATE_SQL = """
CREATE TRIGGER IF NOT EXISTS trg_job_listings_tri_au
AFTER UPDATE ON job_listings
BEGIN
    DELETE FROM job_listings_trigram WHERE rowid = OLD.rowid;
    INSERT INTO job_listings_trigram(rowid, job_id, job_title, company_name, skills_text)
    SELECT
        NEW.rowid,
        NEW.id,
        coalesce(NEW.job_title, ''),
        coalesce(NEW.company_name, ''),
        replace(replace(replace(replace(coalesce(NEW.required_skills, '') || ' ' || coalesce(NEW.normalized_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' ')
    WHERE NEW.is_active = 1;
END
"""

_CREATE_TRI_DELETE_SQL = """
CREATE TRIGGER IF NOT EXISTS trg_job_listings_tri_ad
AFTER DELETE ON job_listings
BEGIN
    DELETE FROM job_listings_trigram WHERE rowid = OLD.rowid;
END
"""

_EXP_LEVEL_EXPANSION: Dict[str, Tuple[str, ...]] = {
    "internship": ("internship",),
    "intern": ("internship",),
    "entry_level": ("fresher", "entry_level", "0-2 yrs"),
    "entry": ("fresher", "entry_level", "0-2 yrs"),
    "fresher": ("fresher", "entry_level", "0-2 yrs"),
    "0-2 yrs": ("0-2 yrs", "entry_level", "fresher"),
    "associate": ("associate", "0-2 yrs"),
    "mid": ("mid",),
    "mid_level": ("mid",),
    "senior": ("senior",),
    "lead": ("lead",),
    "director": ("director", "lead"),
}

_EMP_TYPE_ALIASES: Dict[str, str] = {
    "internship": "internship",
    "intern": "internship",
    "full_time": "full_time",
    "full-time": "full_time",
    "fulltime": "full_time",
    "part_time": "part_time",
    "part-time": "part_time",
    "parttime": "part_time",
    "contract": "contract",
    "freelance": "contract",
    "co_op": "co_op",
    "co-op": "co_op",
    "coop": "co_op",
    "apprenticeship": "apprenticeship",
    "apprentice": "apprenticeship",
}

_WORKPLACE_ALIASES: Dict[str, str] = {
    "remote": "remote",
    "hybrid": "hybrid",
    "on_site": "on_site",
    "onsite": "on_site",
    "on-site": "on_site",
    "in_person": "on_site",
}


@dataclass
class SearchFilters:
    """Single- and multi-value SQL filters for `/api/jobs/feed` and `/api/jobs/search`."""
    # Legacy single-value params (backward compatibility)
    remote_only: bool = False
    workplace_type: Optional[str] = None
    country: Optional[str] = None
    location: Optional[str] = None
    company: Optional[str] = None
    experience_level: Optional[str] = None
    employment_type: Optional[str] = None
    source: Optional[str] = None

    # Phase 3 multi-value & Simplify-style filters
    workplace_types: List[str] = field(default_factory=list)
    countries: List[str] = field(default_factory=list)
    states: List[str] = field(default_factory=list)
    locations: List[str] = field(default_factory=list)
    companies: List[str] = field(default_factory=list)
    excluded_companies: List[str] = field(default_factory=list)
    experience_levels: List[str] = field(default_factory=list)
    employment_types: List[str] = field(default_factory=list)
    sources: List[str] = field(default_factory=list)
    function_ids: List[str] = field(default_factory=list)
    industry_ids: List[str] = field(default_factory=list)

    posted_within_days: Optional[int] = None
    posted_after: Optional[str] = None
    posted_before: Optional[str] = None

    min_salary: Optional[float] = None
    max_salary: Optional[float] = None
    is_paid: Optional[bool] = None
    internship_duration: Optional[str] = None
    degree_requirements: List[str] = field(default_factory=list)
    graduation_batch: Optional[str] = None
    visa_sponsorship: Optional[bool] = None
    strict_filters: bool = False

    exclude_applied: bool = False
    excluded_job_ids: List[str] = field(default_factory=list)
    excluded_company_titles: List[Tuple[str, str]] = field(default_factory=list)

    def has_selective_facet_filters(self) -> bool:
        return bool(
            self.remote_only
            or (self.workplace_type and self.workplace_type.lower() != "all")
            or (self.country and self.country.lower() != "all")
            or (self.experience_level and self.experience_level.lower() != "all")
            or (self.employment_type and self.employment_type.lower() != "all")
            or self.workplace_types
            or self.countries
            or self.experience_levels
            or self.employment_types
        )

    def has_non_base_filters(self) -> bool:
        return bool(
            self.remote_only
            or self.workplace_type
            or self.country
            or self.location
            or self.company
            or self.experience_level
            or self.employment_type
            or self.source
            or self.workplace_types
            or self.countries
            or self.states
            or self.locations
            or self.companies
            or self.excluded_companies
            or self.experience_levels
            or self.employment_types
            or self.sources
            or self.function_ids
            or self.industry_ids
            or self.posted_within_days is not None
            or self.posted_after
            or self.posted_before
            or self.min_salary is not None
            or self.max_salary is not None
            or self.is_paid is not None
            or self.internship_duration
            or self.degree_requirements
            or self.graduation_batch
            or self.visa_sponsorship is not None
            or (self.exclude_applied and (self.excluded_job_ids or self.excluded_company_titles))
        )


@dataclass
class CandidateProjection:
    """Lightweight Stage-1 job projection without full TEXT descriptions."""
    id: str
    job_title: str
    company_name: str
    location: str
    city: Optional[str] = None
    state: Optional[str] = None
    country: str = ""
    workplace_type: str = ""
    employment_type: str = ""
    experience_level: str = ""
    required_skills: List[str] = field(default_factory=list)
    preferred_skills: List[str] = field(default_factory=list)
    normalized_skills: List[str] = field(default_factory=list)
    functions: List[str] = field(default_factory=list)
    industries: List[str] = field(default_factory=list)
    posted_at: str = ""
    salary_min: Optional[float] = None
    salary_max: Optional[float] = None
    bm25_raw: float = 0.0
    bm25_pos: float = 0.0
    bm25_norm: float = 0.0


@dataclass
class SearchResult:
    """Result set returned by a `SearchBackend.search` invocation."""
    job_ids: List[str] = field(default_factory=list)
    total: int = 0
    bm25_scores: Dict[str, float] = field(default_factory=dict)
    raw_bm25: Dict[str, float] = field(default_factory=dict)
    normalized_scores: Dict[str, float] = field(default_factory=dict)
    backend_name: str = "sqlite_fts5"
    fallback_used: bool = False


@functools.lru_cache(maxsize=16384)
def _parse_json_tuple_cached(raw: str) -> Tuple[str, ...]:
    if not raw or raw == "[]" or raw == '""':
        return ()
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return tuple(str(x).strip() for x in parsed if x)
    except Exception:
        return tuple(x.strip() for x in re.split(r"[\[\],\"]+", raw) if x.strip())
    return (str(raw).strip(),)


def _json_list(raw: Any) -> Tuple[str, ...]:
    if not raw:
        return ()
    if isinstance(raw, str):
        return _parse_json_tuple_cached(raw)
    if isinstance(raw, (list, tuple, set)):
        return tuple(str(x).strip() for x in raw if x)
    return (str(raw).strip(),)


def _skills_to_text(raw_skills: Any, extra_skills: Any = None) -> str:
    combined = _json_list(raw_skills) + _json_list(extra_skills)
    return " ".join(dict.fromkeys(combined))


def _derive_function_and_industry(
    title: str,
    department: Optional[str],
    functions_raw: Any = None,
    industries_raw: Any = None,
) -> Tuple[str, str]:
    """Combines stored taxonomy IDs, catalog display labels, and department for FTS5."""
    dept = (department or "").strip()
    fns = _json_list(functions_raw)
    inds = _json_list(industries_raw)

    fn_tokens: List[str] = []
    ind_tokens: List[str] = []
    if dept:
        fn_tokens.append(dept)
        ind_tokens.append(dept)

    for fid in fns:
        fn_tokens.append(fid)
        if fid in FUNCTION_CATALOG:
            fn_tokens.append(FUNCTION_CATALOG[fid])
    for iid in inds:
        ind_tokens.append(iid)
        if iid in INDUSTRY_CATALOG:
            ind_tokens.append(INDUSTRY_CATALOG[iid])

    if not fns:
        text_lower = f"{title} {dept}".lower()
        if any(k in text_lower for k in ("genai", "generative ai", "llm", "nlp", "rag", "langgraph")):
            fn_tokens.append("NLP_LLM AI_ML NLP LLMs AI Machine Learning")
            ind_tokens.append("AI_ML AI Machine Learning")
        elif any(k in text_lower for k in ("machine learning", "ml ", "ai ", "ai/", "deep learning", "computer vision")):
            fn_tokens.append("AI_ML AI Machine Learning")
            ind_tokens.append("AI_ML AI Machine Learning")
        if any(k in text_lower for k in ("data scientist", "data science", "data engineer", "data analyst", "analytics")):
            fn_tokens.append("DATA_SCIENCE DATA_ENGINEERING Data Science Data Engineering Analytics")
            ind_tokens.append("DATA_ANALYTICS Data Analytics")
        if any(k in text_lower for k in ("backend", "frontend", "full-stack", "fullstack", "software", "sde", "developer")):
            fn_tokens.append("SOFTWARE_ENGINEERING Software Engineering")
            ind_tokens.append("SOFTWARE_CLOUD Software Technology")

    return " ".join(dict.fromkeys(fn_tokens)), " ".join(dict.fromkeys(ind_tokens))


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _expand_experience_levels(raw_levels: Sequence[str]) -> List[str]:
    expanded: List[str] = []
    for lvl in raw_levels:
        key = (lvl or "").strip().lower()
        if not key or key == "all":
            continue
        mapped = _EXP_LEVEL_EXPANSION.get(key, (key,))
        for m in mapped:
            if m not in expanded:
                expanded.append(m)
    return expanded


def _normalize_employment_types(raw_types: Sequence[str]) -> List[str]:
    out: List[str] = []
    for et in raw_types:
        key = (et or "").strip().lower()
        if not key or key == "all":
            continue
        val = _EMP_TYPE_ALIASES.get(key, key)
        if val not in out:
            out.append(val)
    return out


def _normalize_workplace_types(raw_modes: Sequence[str]) -> List[str]:
    out: List[str] = []
    for wm in raw_modes:
        key = (wm or "").strip().lower()
        if not key or key == "all":
            continue
        val = _WORKPLACE_ALIASES.get(key, key)
        if val not in out:
            out.append(val)
    return out


def _build_sql_filter_clauses(
    filters: Optional[SearchFilters],
    alias: str = "j",
    is_sqlite: bool = True,
) -> Tuple[List[str], Dict[str, Any]]:
    """Builds parameterized SQL WHERE fragments for `job_listings`."""
    clauses = [f"{alias}.is_active = 1" if is_sqlite else f"{alias}.is_active IS TRUE"]
    params: Dict[str, Any] = {}
    if not filters:
        return clauses, params

    # 1. Workplace modes (single + multi)
    workplaces = list(filters.workplace_types)
    if filters.remote_only:
        workplaces = ["remote"]
    elif filters.workplace_type and filters.workplace_type.lower() != "all":
        workplaces.append(filters.workplace_type)
    norm_workplaces = _normalize_workplace_types(workplaces)
    if norm_workplaces:
        ph = ", ".join(f":f_wp_{i}" for i in range(len(norm_workplaces)))
        for i, v in enumerate(norm_workplaces):
            params[f"f_wp_{i}"] = v
        clauses.append(f"{alias}.workplace_type IN ({ph})")

    # 2. Countries (single + multi, matching canonical & ISO forms using indexed equality)
    raw_countries = list(filters.countries)
    if filters.country and filters.country.lower() != "all":
        raw_countries.append(filters.country)
    country_exact: List[str] = []
    country_like: List[str] = []
    for c in raw_countries:
        cl = (c or "").strip().lower()
        if not cl or cl == "all":
            continue
        canon = normalize_country_name(c)
        if canon.lower() in COUNTRY_ALIASES or canon in COUNTRY_ALIASES.values():
            if canon not in country_exact:
                country_exact.append(canon)
            for iso, cname in COUNTRY_ALIASES.items():
                if len(iso) == 2 and cname == canon and iso.upper() not in country_exact:
                    country_exact.append(iso.upper())
        else:
            if cl not in country_like:
                country_like.append(cl)
    if country_exact or country_like:
        c_parts = []
        if country_exact:
            c_ph = ", ".join(f":f_ctry_eq_{i}" for i in range(len(country_exact)))
            for i, cv in enumerate(country_exact):
                params[f"f_ctry_eq_{i}"] = cv
            c_parts.append(f"{alias}.country IN ({c_ph})")
        for i, cval in enumerate(country_like):
            pname = f"f_ctry_lk_{i}"
            params[pname] = f"%{_escape_like(cval)}%"
            c_parts.append(f"LOWER({alias}.country) LIKE :{pname} ESCAPE '\\'")
        clauses.append("(" + " OR ".join(c_parts) + ")")

    # 3. States (multi)
    states = [s.strip().lower() for s in filters.states if s and s.strip()]
    if states:
        s_parts = []
        for i, st in enumerate(states):
            pname = f"f_state_{i}"
            params[pname] = f"%{_escape_like(st)}%"
            s_parts.append(
                f"(LOWER(coalesce({alias}.state, '')) LIKE :{pname} ESCAPE '\\' "
                f"OR LOWER({alias}.location) LIKE :{pname} ESCAPE '\\')"
            )
        clauses.append("(" + " OR ".join(s_parts) + ")")

    # 4. Locations (single + multi, OR across locations)
    raw_locs = list(filters.locations)
    if filters.location and filters.location.strip():
        raw_locs.append(filters.location.strip())
    locs = [l.strip().lower() for l in raw_locs if l and l.strip()]
    if locs:
        l_parts = []
        for i, loc in enumerate(locs):
            pname = f"f_loc_{i}"
            params[pname] = f"%{_escape_like(loc)}%"
            # Handle Bangalore/Bengaluru equivalence automatically
            alt_terms = [f"%{_escape_like(loc)}%"]
            if loc == "bangalore":
                alt_terms.append("%bengaluru%")
            elif loc == "bengaluru":
                alt_terms.append("%bangalore%")
            sub_parts = []
            for j_idx, pat in enumerate(alt_terms):
                sub_p = f"{pname}_{j_idx}"
                params[sub_p] = pat
                sub_parts.append(
                    f"LOWER({alias}.location) LIKE :{sub_p} ESCAPE '\\' "
                    f"OR LOWER(coalesce({alias}.city, '')) LIKE :{sub_p} ESCAPE '\\' "
                    f"OR LOWER(coalesce({alias}.state, '')) LIKE :{sub_p} ESCAPE '\\' "
                    f"OR LOWER({alias}.country) LIKE :{sub_p} ESCAPE '\\'"
                )
            l_parts.append("(" + " OR ".join(sub_parts) + ")")
        clauses.append("(" + " OR ".join(l_parts) + ")")

    # 5. Companies (include & exclude)
    inc_comps = list(filters.companies)
    if filters.company and filters.company.strip():
        inc_comps.append(filters.company.strip())
    inc_comps_clean = [c.strip().lower() for c in inc_comps if c and c.strip()]
    if inc_comps_clean:
        parts = []
        for i, comp in enumerate(inc_comps_clean):
            pname = f"f_comp_{i}"
            params[pname] = f"%{_escape_like(comp)}%"
            parts.append(f"LOWER({alias}.company_name) LIKE :{pname} ESCAPE '\\'")
        clauses.append("(" + " OR ".join(parts) + ")")

    exc_comps = [c.strip().lower() for c in filters.excluded_companies if c and c.strip()]
    for i, comp in enumerate(exc_comps):
        pname = f"f_xcomp_{i}"
        params[pname] = f"%{_escape_like(comp)}%"
        clauses.append(f"LOWER({alias}.company_name) NOT LIKE :{pname} ESCAPE '\\'")

    # 6. Experience levels (single + multi)
    raw_exps = list(filters.experience_levels)
    if filters.experience_level and filters.experience_level.lower() != "all":
        raw_exps.append(filters.experience_level)
    exp_levels = _expand_experience_levels(raw_exps)
    if exp_levels:
        ph = ", ".join(f":f_exp_{i}" for i in range(len(exp_levels)))
        for i, v in enumerate(exp_levels):
            params[f"f_exp_{i}"] = v
        clauses.append(f"{alias}.experience_level IN ({ph})")

    # 7. Employment types (single + multi)
    raw_emps = list(filters.employment_types)
    if filters.employment_type and filters.employment_type.lower() != "all":
        raw_emps.append(filters.employment_type)
    emp_types = _normalize_employment_types(raw_emps)
    if emp_types:
        ph = ", ".join(f":f_emp_{i}" for i in range(len(emp_types)))
        for i, v in enumerate(emp_types):
            params[f"f_emp_{i}"] = v
        clauses.append(f"{alias}.employment_type IN ({ph})")

    # 8. Sources (single + multi)
    raw_srcs = list(filters.sources)
    if filters.source and filters.source.lower() != "all":
        raw_srcs.append(filters.source)
    srcs = [s.strip().lower() for s in raw_srcs if s and s.strip() and s.strip().lower() != "all"]
    if srcs:
        ph = ", ".join(f":f_src_{i}" for i in range(len(srcs)))
        for i, v in enumerate(srcs):
            params[f"f_src_{i}"] = v
        clauses.append(f"{alias}.source_name IN ({ph})")

    # 9. Function & Industry taxonomy IDs
    fn_ids = [f.strip().upper() for f in filters.function_ids if f and f.strip()]
    if fn_ids:
        if is_sqlite:
            fn_ph = ", ".join(f":f_fn_{i}" for i in range(len(fn_ids)))
            for i, fid in enumerate(fn_ids):
                params[f"f_fn_{i}"] = fid
            clauses.append(
                f"EXISTS (SELECT 1 FROM json_each(coalesce({alias}.functions, '[]')) je "
                f"WHERE je.value IN ({fn_ph}))"
            )
        else:
            fn_parts = []
            for i, fid in enumerate(fn_ids):
                pname = f"f_fn_{i}"
                params[pname] = f'%"{fid}"%'
                fn_parts.append(f"CAST({alias}.functions AS TEXT) LIKE :{pname}")
            clauses.append("(" + " OR ".join(fn_parts) + ")")

    ind_ids = [ind.strip().upper() for ind in filters.industry_ids if ind and ind.strip()]
    if ind_ids:
        if is_sqlite:
            ind_ph = ", ".join(f":f_ind_{i}" for i in range(len(ind_ids)))
            for i, iid in enumerate(ind_ids):
                params[f"f_ind_{i}"] = iid
            clauses.append(
                f"EXISTS (SELECT 1 FROM json_each(coalesce({alias}.industries, '[]')) je "
                f"WHERE je.value IN ({ind_ph}))"
            )
        else:
            ind_parts = []
            for i, iid in enumerate(ind_ids):
                pname = f"f_ind_{i}"
                params[pname] = f'%"{iid}"%'
                ind_parts.append(f"CAST({alias}.industries AS TEXT) LIKE :{pname}")
            clauses.append("(" + " OR ".join(ind_parts) + ")")

    # 10. Date filters
    effective_after = filters.posted_after
    if filters.posted_within_days is not None and filters.posted_within_days > 0:
        cutoff = (
            datetime.datetime.now(datetime.timezone.utc)
            - datetime.timedelta(days=int(filters.posted_within_days))
        ).isoformat()
        if not effective_after or cutoff > effective_after:
            effective_after = cutoff
    if effective_after:
        params["f_posted_after"] = effective_after
        clauses.append(f"{alias}.posted_at >= :f_posted_after")
    if filters.posted_before:
        params["f_posted_before"] = filters.posted_before
        clauses.append(f"{alias}.posted_at <= :f_posted_before")

    # 11. Optional metadata filters (respecting strict_filters=False rule)
    if filters.min_salary is not None:
        params["f_min_sal"] = float(filters.min_salary)
        cond = f"coalesce({alias}.salary_max, {alias}.salary_min) >= :f_min_sal"
        if not filters.strict_filters:
            cond = f"({cond} OR ({alias}.salary_min IS NULL AND {alias}.salary_max IS NULL))"
        clauses.append(cond)

    if filters.max_salary is not None:
        params["f_max_sal"] = float(filters.max_salary)
        cond = f"coalesce({alias}.salary_min, {alias}.salary_max) <= :f_max_sal"
        if not filters.strict_filters:
            cond = f"({cond} OR ({alias}.salary_min IS NULL AND {alias}.salary_max IS NULL))"
        clauses.append(cond)

    if filters.is_paid is not None:
        params["f_is_paid"] = (1 if filters.is_paid else 0) if is_sqlite else bool(filters.is_paid)
        cond = f"{alias}.is_paid = :f_is_paid"
        if not filters.strict_filters:
            cond = f"({cond} OR {alias}.is_paid IS NULL)"
        clauses.append(cond)

    if filters.internship_duration:
        params["f_intern_dur"] = f"%{_escape_like(filters.internship_duration.strip().lower())}%"
        cond = f"LOWER(coalesce({alias}.internship_duration, '')) LIKE :f_intern_dur ESCAPE '\\'"
        if not filters.strict_filters:
            cond = f"({cond} OR {alias}.internship_duration IS NULL)"
        clauses.append(cond)

    deg_reqs = [d.strip().lower() for d in filters.degree_requirements if d and d.strip()]
    if deg_reqs:
        if is_sqlite:
            deg_ph = ", ".join(f":f_deg_{i}" for i in range(len(deg_reqs)))
            for i, d in enumerate(deg_reqs):
                params[f"f_deg_{i}"] = d
            cond = (
                f"EXISTS (SELECT 1 FROM json_each(coalesce({alias}.degree_requirements, '[]')) je "
                f"WHERE LOWER(je.value) IN ({deg_ph}))"
            )
            if not filters.strict_filters:
                cond = f"({cond} OR coalesce({alias}.degree_requirements, '[]') = '[]')"
            clauses.append(cond)
        else:
            deg_parts = []
            for i, d in enumerate(deg_reqs):
                pname = f"f_deg_{i}"
                params[pname] = f'%"{_escape_like(d)}"%'
                deg_parts.append(f"LOWER(CAST({alias}.degree_requirements AS TEXT)) LIKE :{pname} ESCAPE '\\'")
            cond = "(" + " OR ".join(deg_parts) + ")"
            if not filters.strict_filters:
                cond = f"({cond} OR {alias}.degree_requirements IS NULL OR CAST({alias}.degree_requirements AS TEXT) = '[]')"
            clauses.append(cond)

    if filters.graduation_batch:
        params["f_grad_batch"] = f"%{_escape_like(filters.graduation_batch.strip().lower())}%"
        cond = f"LOWER(coalesce({alias}.graduation_batch, '')) LIKE :f_grad_batch ESCAPE '\\'"
        if not filters.strict_filters:
            cond = f"({cond} OR {alias}.graduation_batch IS NULL)"
        clauses.append(cond)

    if filters.visa_sponsorship is not None:
        params["f_visa"] = (1 if filters.visa_sponsorship else 0) if is_sqlite else bool(filters.visa_sponsorship)
        cond = f"{alias}.visa_sponsorship = :f_visa"
        if not filters.strict_filters:
            cond = f"({cond} OR {alias}.visa_sponsorship IS NULL)"
        clauses.append(cond)

    # 12. Exclude jobs already in user's application tracker
    if filters.exclude_applied:
        if filters.excluded_job_ids:
            ex_ids = list(dict.fromkeys(filters.excluded_job_ids))
            ph = ", ".join(f":f_exjid_{i}" for i in range(len(ex_ids)))
            for i, jid in enumerate(ex_ids):
                params[f"f_exjid_{i}"] = jid
            clauses.append(f"{alias}.id NOT IN ({ph})")
        for i, (comp_l, title_l) in enumerate(filters.excluded_company_titles):
            if comp_l and title_l:
                pc = f"f_exct_c_{i}"
                pt = f"f_exct_t_{i}"
                params[pc] = comp_l
                params[pt] = title_l
                clauses.append(f"NOT (LOWER({alias}.company_name) = :{pc} AND LOWER({alias}.job_title) = :{pt})")

    return clauses, params


class SearchBackend(ABC):
    """Database-agnostic search backend contract for RESII job retrieval."""

    name: str = "base"

    @abstractmethod
    def ensure_schema(self, db: Session) -> None:
        """Idempotently ensures search indexes/virtual tables exist."""

    @abstractmethod
    def sync_job(self, db: Session, job_id: str) -> bool:
        """Synchronizes a single job record into the search index."""

    @abstractmethod
    def delete_job(self, db: Session, job_id: str) -> bool:
        """Removes a job record from the search index."""

    @abstractmethod
    def rebuild_index(self, db: Session, batch_size: int = 500) -> Dict[str, Any]:
        """Rebuilds the entire search index idempotently."""

    @abstractmethod
    def search(
        self,
        db: Session,
        parsed_query: Optional[ParsedSearchQuery],
        filters: Optional[SearchFilters] = None,
        sort_by: str = "relevance",
        limit: int = 20,
        offset: int = 0,
    ) -> SearchResult:
        """Executes a ranked/filtered search returning matching `job_id`s and scores."""

    @abstractmethod
    def fetch_candidates(
        self,
        db: Session,
        parsed_query: Optional[ParsedSearchQuery],
        filters: Optional[SearchFilters] = None,
    ) -> Tuple[List[CandidateProjection], bool]:
        """Stage-1 retrieval returning lightweight projections across all active matching jobs."""


class SqliteFts5Backend(SearchBackend):
    """SQLite FTS5 search backend with weighted BM25 scoring and trigger sync."""

    name: str = "sqlite_fts5"

    def ensure_schema(self, db: Session) -> None:
        """Creates `job_listings_fts`, `job_listings_trigram` and triggers if absent; backfills if unpopulated."""
        if not db.bind or db.bind.dialect.name != "sqlite":
            return

        expected = {
            "job_listings_fts",
            "trg_job_listings_fts_ai",
            "trg_job_listings_fts_au",
            "trg_job_listings_fts_ad",
            "job_listings_trigram",
            "trg_job_listings_tri_ai",
            "trg_job_listings_tri_au",
            "trg_job_listings_tri_ad",
        }
        existing_objs = {
            r[0]
            for r in db.execute(
                text(
                    "SELECT name FROM sqlite_master "
                    "WHERE name IN ("
                    "'job_listings_fts', 'trg_job_listings_fts_ai', 'trg_job_listings_fts_au', 'trg_job_listings_fts_ad', "
                    "'job_listings_trigram', 'trg_job_listings_tri_ai', 'trg_job_listings_tri_au', 'trg_job_listings_tri_ad'"
                    ")"
                )
            ).fetchall()
        }
        if expected.issubset(existing_objs):
            return

        fts_existed = "job_listings_fts" in existing_objs
        tri_existed = "job_listings_trigram" in existing_objs

        db.execute(text(_CREATE_FTS_SQL))
        db.execute(text(_CREATE_TRIGGER_INSERT_SQL))
        db.execute(text(_CREATE_TRIGGER_UPDATE_SQL))
        db.execute(text(_CREATE_TRIGGER_DELETE_SQL))
        db.execute(text(_CREATE_TRIGRAM_SQL))
        db.execute(text(_CREATE_TRI_INSERT_SQL))
        db.execute(text(_CREATE_TRI_UPDATE_SQL))
        db.execute(text(_CREATE_TRI_DELETE_SQL))
        db.commit()

        if not fts_existed or not tri_existed:
            active_count = db.execute(text("SELECT COUNT(*) FROM job_listings WHERE is_active = 1")).scalar() or 0
            if active_count > 0:
                self.rebuild_index(db)

    def sync_job(self, db: Session, job_id: str) -> bool:
        """Re-indexes a single job row (removing it if inactive or absent)."""
        self.ensure_schema(db)
        row = db.execute(
            text(
                "SELECT rowid, id, job_title, company_name, required_skills, preferred_skills, "
                "normalized_skills, functions, industries, "
                "location, city, state, country, employment_type, experience_level, department, description, is_active "
                "FROM job_listings WHERE id = :job_id"
            ),
            {"job_id": job_id},
        ).mappings().first()

        db.execute(text("DELETE FROM job_listings_fts WHERE job_id = :job_id"), {"job_id": job_id})
        db.execute(text("DELETE FROM job_listings_trigram WHERE job_id = :job_id"), {"job_id": job_id})
        if not row or not row["is_active"]:
            db.commit()
            return False

        fn_text, ind_text = _derive_function_and_industry(
            row["job_title"] or "",
            row["department"],
            functions_raw=row["functions"],
            industries_raw=row["industries"],
        )
        loc_text = " ".join(p for p in (row["location"], row["city"], row["state"], row["country"]) if p)
        req_text = _skills_to_text(row["required_skills"], row["normalized_skills"])
        db.execute(
            text(
                "INSERT INTO job_listings_fts("
                "rowid, job_id, job_title, company_name, required_skills, preferred_skills, "
                "location, employment_type, experience_level, industry, job_function, description"
                ") VALUES ("
                ":rowid, :job_id, :job_title, :company_name, :req_skills, :pref_skills, "
                ":location, :emp_type, :exp_level, :industry, :job_function, :description"
                ")"
            ),
            {
                "rowid": row["rowid"],
                "job_id": row["id"],
                "job_title": row["job_title"] or "",
                "company_name": row["company_name"] or "",
                "req_skills": req_text,
                "pref_skills": _skills_to_text(row["preferred_skills"]),
                "location": loc_text,
                "emp_type": (row["employment_type"] or "").replace("_", " "),
                "exp_level": (row["experience_level"] or "").replace("_", " "),
                "industry": ind_text,
                "job_function": fn_text,
                "description": row["description"] or "",
            },
        )
        db.execute(
            text(
                "INSERT INTO job_listings_trigram(rowid, job_id, job_title, company_name, skills_text) "
                "VALUES (:rowid, :job_id, :job_title, :company_name, :skills_text)"
            ),
            {
                "rowid": row["rowid"],
                "job_id": row["id"],
                "job_title": row["job_title"] or "",
                "company_name": row["company_name"] or "",
                "skills_text": req_text,
            },
        )
        db.commit()
        return True

    def delete_job(self, db: Session, job_id: str) -> bool:
        """Deletes a job entry from `job_listings_fts` and `job_listings_trigram`."""
        self.ensure_schema(db)
        res = db.execute(text("DELETE FROM job_listings_fts WHERE job_id = :job_id"), {"job_id": job_id})
        db.execute(text("DELETE FROM job_listings_trigram WHERE job_id = :job_id"), {"job_id": job_id})
        db.commit()
        return (res.rowcount or 0) > 0

    def rebuild_index(self, db: Session, batch_size: int = 500) -> Dict[str, Any]:
        """Idempotently clears and rebuilds FTS5 and trigram indexes from all active `job_listings`."""
        if not db.bind or db.bind.dialect.name != "sqlite":
            return {"status": "skipped", "indexed": 0}

        db.execute(text(_CREATE_FTS_SQL))
        db.execute(text(_CREATE_TRIGGER_INSERT_SQL))
        db.execute(text(_CREATE_TRIGGER_UPDATE_SQL))
        db.execute(text(_CREATE_TRIGGER_DELETE_SQL))
        db.execute(text(_CREATE_TRIGRAM_SQL))
        db.execute(text(_CREATE_TRI_INSERT_SQL))
        db.execute(text(_CREATE_TRI_UPDATE_SQL))
        db.execute(text(_CREATE_TRI_DELETE_SQL))
        db.execute(text("DELETE FROM job_listings_fts"))
        db.execute(text("DELETE FROM job_listings_trigram"))

        last_rowid = 0
        total_indexed = 0
        insert_fts_sql = text(
            "INSERT INTO job_listings_fts("
            "rowid, job_id, job_title, company_name, required_skills, preferred_skills, "
            "location, employment_type, experience_level, industry, job_function, description"
            ") VALUES ("
            ":rowid, :job_id, :job_title, :company_name, :req_skills, :pref_skills, "
            ":location, :emp_type, :exp_level, :industry, :job_function, :description"
            ")"
        )
        insert_tri_sql = text(
            "INSERT INTO job_listings_trigram(rowid, job_id, job_title, company_name, skills_text) "
            "VALUES (:rowid, :job_id, :job_title, :company_name, :skills_text)"
        )

        while True:
            rows = db.execute(
                text(
                    "SELECT rowid, id, job_title, company_name, required_skills, preferred_skills, "
                    "normalized_skills, functions, industries, "
                    "location, city, state, country, employment_type, experience_level, department, description "
                    "FROM job_listings "
                    "WHERE is_active = 1 AND rowid > :last_rowid "
                    "ORDER BY rowid ASC LIMIT :batch_size"
                ),
                {"last_rowid": last_rowid, "batch_size": batch_size},
            ).mappings().all()

            if not rows:
                break

            fts_payload = []
            tri_payload = []
            for r in rows:
                last_rowid = r["rowid"]
                fn_text, ind_text = _derive_function_and_industry(
                    r["job_title"] or "",
                    r["department"],
                    functions_raw=r["functions"],
                    industries_raw=r["industries"],
                )
                loc_text = " ".join(p for p in (r["location"], r["city"], r["state"], r["country"]) if p)
                req_text = _skills_to_text(r["required_skills"], r["normalized_skills"])
                fts_payload.append(
                    {
                        "rowid": r["rowid"],
                        "job_id": r["id"],
                        "job_title": r["job_title"] or "",
                        "company_name": r["company_name"] or "",
                        "req_skills": req_text,
                        "pref_skills": _skills_to_text(r["preferred_skills"]),
                        "location": loc_text,
                        "emp_type": (r["employment_type"] or "").replace("_", " "),
                        "exp_level": (r["experience_level"] or "").replace("_", " "),
                        "industry": ind_text,
                        "job_function": fn_text,
                        "description": r["description"] or "",
                    }
                )
                tri_payload.append(
                    {
                        "rowid": r["rowid"],
                        "job_id": r["id"],
                        "job_title": r["job_title"] or "",
                        "company_name": r["company_name"] or "",
                        "skills_text": req_text,
                    }
                )

            db.execute(insert_fts_sql, fts_payload)
            db.execute(insert_tri_sql, tri_payload)
            total_indexed += len(fts_payload)

        db.execute(text("INSERT INTO job_listings_fts(job_listings_fts) VALUES('optimize')"))
        db.execute(text("INSERT INTO job_listings_trigram(job_listings_trigram) VALUES('optimize')"))
        db.commit()
        return {"status": "rebuilt", "indexed": total_indexed, "backend": self.name}

    def _order_by_sql(self, sort_by: str, has_bm25: bool) -> str:
        s = (sort_by or "relevance").lower()
        if s == "newest":
            return "j.posted_at DESC, bm25_raw ASC, j.id ASC" if has_bm25 else "j.posted_at DESC, j.id ASC"
        if s == "oldest":
            return "j.posted_at ASC, bm25_raw ASC, j.id ASC" if has_bm25 else "j.posted_at ASC, j.id ASC"
        if s == "company":
            return "LOWER(j.company_name) ASC, j.posted_at DESC, j.id ASC"
        if s == "location":
            return "LOWER(j.location) ASC, j.posted_at DESC, j.id ASC"
        if s == "salary_high":
            if has_bm25:
                return "(j.salary_max IS NULL) ASC, j.salary_max DESC, bm25_raw ASC, j.posted_at DESC, j.id ASC"
            return "(j.salary_max IS NULL) ASC, j.salary_max DESC, j.posted_at DESC, j.id ASC"
        if has_bm25:
            # SQLite FTS5 bm25() returns negative floats: lower (more negative) == stronger match.
            return "bm25_raw ASC, j.posted_at DESC, j.id ASC"
        return "j.posted_at DESC, j.id ASC"

    def search(
        self,
        db: Session,
        parsed_query: Optional[ParsedSearchQuery],
        filters: Optional[SearchFilters] = None,
        sort_by: str = "relevance",
        limit: int = 20,
        offset: int = 0,
    ) -> SearchResult:
        self.ensure_schema(db)

        where_clauses, params = _build_sql_filter_clauses(filters, alias="j", is_sqlite=True)
        parsed = parsed_query or ParsedSearchQuery(raw_query="", is_empty=True)

        # Case 1: Empty query (filters only)
        if parsed.is_empty:
            where_sql = " AND ".join(where_clauses)
            total = db.execute(
                text(f"SELECT COUNT(*) FROM job_listings j WHERE {where_sql}"),
                params,
            ).scalar() or 0
            order_sql = self._order_by_sql(sort_by, has_bm25=False)
            rows = db.execute(
                text(
                    f"SELECT j.id FROM job_listings j WHERE {where_sql} "
                    f"ORDER BY {order_sql} LIMIT :limit OFFSET :offset"
                ),
                {**params, "limit": limit, "offset": offset},
            ).fetchall()
            return SearchResult(
                job_ids=[r[0] for r in rows],
                total=int(total),
                backend_name=self.name,
                fallback_used=parsed.fallback_used,
            )

        # Case 2: Pure exclusion query (e.g., `-Senior`), handled via SQL NOT LIKE
        if parsed.is_pure_exclusion or not parsed.fts_expression:
            return self._sql_like_search(db, parsed, where_clauses, params, sort_by, limit, offset, fallback_used=parsed.fallback_used)

        # Case 3: FTS5 MATCH with weighted BM25 ranking
        has_extra_filters = len(where_clauses) > 1
        fts_where = ["job_listings_fts MATCH :fts_expr"] + where_clauses
        fts_where_sql = " AND ".join(fts_where)
        fts_params = {**params, "fts_expr": parsed.fts_expression}

        try:
            if has_extra_filters:
                total = db.execute(
                    text(
                        f"SELECT COUNT(*) FROM job_listings_fts "
                        f"CROSS JOIN job_listings j ON j.rowid = job_listings_fts.rowid "
                        f"WHERE {fts_where_sql}"
                    ),
                    fts_params,
                ).scalar() or 0
            else:
                total = db.execute(
                    text("SELECT COUNT(*) FROM job_listings_fts WHERE job_listings_fts MATCH :fts_expr"),
                    {"fts_expr": parsed.fts_expression},
                ).scalar() or 0

            order_sql = self._order_by_sql(sort_by, has_bm25=True)
            rows = db.execute(
                text(
                    f"SELECT j.id, bm25(job_listings_fts, {_BM25_WEIGHT_ARGS}) AS bm25_raw "
                    f"FROM job_listings_fts "
                    f"CROSS JOIN job_listings j ON j.rowid = job_listings_fts.rowid "
                    f"WHERE {fts_where_sql} "
                    f"ORDER BY {order_sql} "
                    f"LIMIT :limit OFFSET :offset"
                ),
                {**fts_params, "limit": limit, "offset": offset},
            ).fetchall()

            job_ids: List[str] = []
            raw_bm25: Dict[str, float] = {}
            bm25_scores: Dict[str, float] = {}
            normalized_scores: Dict[str, float] = {}

            for jid, bm25_val in rows:
                raw_val = float(bm25_val if bm25_val is not None else 0.0)
                pos = max(0.0, -raw_val)
                job_ids.append(jid)
                raw_bm25[jid] = raw_val
                bm25_scores[jid] = round(pos, 6)
                normalized_scores[jid] = round((100.0 * pos / (pos + 10.0)) if pos > 0 else 0.0, 2)

            return SearchResult(
                job_ids=job_ids,
                total=int(total),
                bm25_scores=bm25_scores,
                raw_bm25=raw_bm25,
                normalized_scores=normalized_scores,
                backend_name=self.name,
                fallback_used=parsed.fallback_used,
            )
        except OperationalError as exc:
            logger.warning("FTS5 query execution failed for %r (%s); falling back to safe SQL filter.", parsed.raw_query, exc)
            return self._sql_like_search(db, parsed, where_clauses, params, sort_by, limit, offset, fallback_used=True)

    def _sql_like_search(
        self,
        db: Session,
        parsed: ParsedSearchQuery,
        base_where: List[str],
        base_params: Dict[str, Any],
        sort_by: str,
        limit: int,
        offset: int,
        fallback_used: bool,
    ) -> SearchResult:
        """Safe parameterized SQL LIKE/NOT LIKE fallback for pure-exclusion or unparseable FTS queries."""
        where = list(base_where)
        params = dict(base_params)

        for idx, clause in enumerate(parsed.clauses):
            alt_parts = []
            for a_idx, (val, _) in enumerate(clause.alternatives):
                pname = f"fb_pos_{idx}_{a_idx}"
                params[pname] = f"%{_escape_like(val.lower())}%"
                alt_parts.append(
                    f"(LOWER(j.job_title) LIKE :{pname} ESCAPE '\\' "
                    f"OR LOWER(j.company_name) LIKE :{pname} ESCAPE '\\' "
                    f"OR LOWER(j.description) LIKE :{pname} ESCAPE '\\' "
                    f"OR LOWER(j.location) LIKE :{pname} ESCAPE '\\')"
                )
            if alt_parts:
                where.append("(" + " OR ".join(alt_parts) + ")")

        for idx, neg in enumerate(parsed.excluded_phrases + parsed.excluded_terms):
            pname = f"fb_neg_{idx}"
            params[pname] = f"%{_escape_like(neg.lower())}%"
            where.append(
                f"(LOWER(j.job_title) NOT LIKE :{pname} ESCAPE '\\' "
                f"AND LOWER(j.company_name) NOT LIKE :{pname} ESCAPE '\\' "
                f"AND LOWER(j.description) NOT LIKE :{pname} ESCAPE '\\' "
                f"AND LOWER(j.experience_level) NOT LIKE :{pname} ESCAPE '\\')"
            )

        where_sql = " AND ".join(where)
        total = db.execute(text(f"SELECT COUNT(*) FROM job_listings j WHERE {where_sql}"), params).scalar() or 0
        order_sql = self._order_by_sql(sort_by, has_bm25=False)
        rows = db.execute(
            text(f"SELECT j.id FROM job_listings j WHERE {where_sql} ORDER BY {order_sql} LIMIT :limit OFFSET :offset"),
            {**params, "limit": limit, "offset": offset},
        ).fetchall()

        return SearchResult(
            job_ids=[r[0] for r in rows],
            total=int(total),
            backend_name="sql_like_fallback",
            fallback_used=fallback_used,
        )

    def _rows_to_projections(self, rows: Sequence[Any], has_bm25: bool = False) -> List[CandidateProjection]:
        out: List[CandidateProjection] = []
        for r in rows:
            raw_b = float(r[18]) if (has_bm25 and r[18] is not None) else 0.0
            pos_b = max(0.0, -raw_b)
            norm_b = round((100.0 * pos_b / (pos_b + 10.0)) if pos_b > 0 else 0.0, 2)
            out.append(
                CandidateProjection(
                    id=r[0],
                    job_title=r[1] or "",
                    company_name=r[2] or "",
                    location=r[3] or "",
                    city=r[4],
                    state=r[5],
                    country=r[6] or "Global",
                    workplace_type=r[7] or "on_site",
                    employment_type=r[8] or "full_time",
                    experience_level=r[9] or "mid",
                    required_skills=_json_list(r[10]),
                    preferred_skills=_json_list(r[11]),
                    normalized_skills=_json_list(r[12]),
                    functions=_json_list(r[13]),
                    industries=_json_list(r[14]),
                    posted_at=r[15] or "",
                    salary_min=r[16],
                    salary_max=r[17],
                    bm25_raw=raw_b,
                    bm25_pos=round(pos_b, 6),
                    bm25_norm=norm_b,
                )
            )
        return out

    _PROJ_COLS = (
        "j.id, j.job_title, j.company_name, j.location, j.city, j.state, j.country, "
        "j.workplace_type, j.employment_type, j.experience_level, "
        "j.required_skills, j.preferred_skills, j.normalized_skills, j.functions, j.industries, "
        "j.posted_at, j.salary_min, j.salary_max"
    )

    def fetch_candidates(
        self,
        db: Session,
        parsed_query: Optional[ParsedSearchQuery],
        filters: Optional[SearchFilters] = None,
    ) -> Tuple[List[CandidateProjection], bool]:
        """Stage-1 retrieval returning lightweight projections across ALL eligible active jobs."""
        self.ensure_schema(db)
        where_clauses, params = _build_sql_filter_clauses(filters, alias="j", is_sqlite=True)
        parsed = parsed_query or ParsedSearchQuery(raw_query="", is_empty=True)

        if parsed.is_empty:
            where_sql = " AND ".join(where_clauses)
            rows = db.execute(
                text(f"SELECT {self._PROJ_COLS} FROM job_listings j WHERE {where_sql}"),
                params,
            ).fetchall()
            return self._rows_to_projections(rows, has_bm25=False), parsed.fallback_used

        if parsed.is_pure_exclusion or not parsed.fts_expression:
            res = self._sql_like_search(db, parsed, where_clauses, params, sort_by="newest", limit=100000, offset=0, fallback_used=parsed.fallback_used)
            if not res.job_ids:
                return [], True
            ph = ", ".join(f":pid_{i}" for i in range(len(res.job_ids)))
            p_map = {f"pid_{i}": jid for i, jid in enumerate(res.job_ids)}
            rows = db.execute(text(f"SELECT {self._PROJ_COLS} FROM job_listings j WHERE j.id IN ({ph})"), p_map).fetchall()
            return self._rows_to_projections(rows, has_bm25=False), True

        fts_where_sql = " AND ".join(["job_listings_fts MATCH :fts_expr"] + where_clauses)
        # Allow SQLite planner to drive from ix_job_active_facets when selective SQL facets are active
        join_kw = "INNER JOIN" if (filters and filters.has_selective_facet_filters()) else "CROSS JOIN"
        try:
            rows = db.execute(
                text(
                    f"SELECT {self._PROJ_COLS}, bm25(job_listings_fts, {_BM25_WEIGHT_ARGS}) AS bm25_raw "
                    f"FROM job_listings_fts "
                    f"{join_kw} job_listings j ON j.rowid = job_listings_fts.rowid "
                    f"WHERE {fts_where_sql}"
                ),
                {**params, "fts_expr": parsed.fts_expression},
            ).fetchall()
            return self._rows_to_projections(rows, has_bm25=True), parsed.fallback_used
        except OperationalError as exc:
            logger.warning("FTS5 candidate fetch failed for %r (%s); using SQL fallback.", parsed.raw_query, exc)
            res = self._sql_like_search(db, parsed, where_clauses, params, sort_by="newest", limit=100000, offset=0, fallback_used=True)
            if not res.job_ids:
                return [], True
            ph = ", ".join(f":pid_{i}" for i in range(len(res.job_ids)))
            p_map = {f"pid_{i}": jid for i, jid in enumerate(res.job_ids)}
            rows = db.execute(text(f"SELECT {self._PROJ_COLS} FROM job_listings j WHERE j.id IN ({ph})"), p_map).fetchall()
            return self._rows_to_projections(rows, has_bm25=False), True

    def search_trigram(
        self,
        db: Session,
        trigram_expr: str,
        filters: Optional[SearchFilters] = None,
        limit: int = 200,
    ) -> List[CandidateProjection]:
        """Queries `job_listings_trigram` across title, company, and skills only."""
        self.ensure_schema(db)
        if not trigram_expr:
            return []
        where_clauses, params = _build_sql_filter_clauses(filters, alias="j", is_sqlite=True)
        where_sql = " AND ".join(["job_listings_trigram MATCH :tri_expr"] + where_clauses)
        try:
            rows = db.execute(
                text(
                    f"SELECT {self._PROJ_COLS}, bm25(job_listings_trigram, 0.0, 6.0, 3.0, 4.0) AS bm25_raw "
                    f"FROM job_listings_trigram "
                    f"CROSS JOIN job_listings j ON j.rowid = job_listings_trigram.rowid "
                    f"WHERE {where_sql} "
                    f"ORDER BY bm25_raw ASC, j.posted_at DESC LIMIT :tri_limit"
                ),
                {**params, "tri_expr": trigram_expr, "tri_limit": limit},
            ).fetchall()
            return self._rows_to_projections(rows, has_bm25=True)
        except OperationalError:
            return []


class SqlFallbackBackend(SearchBackend):
    """Generic SQL fallback backend for non-SQLite dialects (prior to Postgres tsvector)."""

    name: str = "sql_fallback"

    def ensure_schema(self, db: Session) -> None:
        return None

    def sync_job(self, db: Session, job_id: str) -> bool:
        return True

    def delete_job(self, db: Session, job_id: str) -> bool:
        return True

    def rebuild_index(self, db: Session, batch_size: int = 500) -> Dict[str, Any]:
        return {"status": "skipped", "indexed": 0, "backend": self.name}

    def search(
        self,
        db: Session,
        parsed_query: Optional[ParsedSearchQuery],
        filters: Optional[SearchFilters] = None,
        sort_by: str = "relevance",
        limit: int = 20,
        offset: int = 0,
    ) -> SearchResult:
        where_clauses, params = _build_sql_filter_clauses(filters, alias="j", is_sqlite=False)
        parsed = parsed_query or ParsedSearchQuery(raw_query="", is_empty=True)
        helper = SqliteFts5Backend()
        return helper._sql_like_search(db, parsed, where_clauses, params, sort_by, limit, offset, fallback_used=parsed.fallback_used)

    def fetch_candidates(
        self,
        db: Session,
        parsed_query: Optional[ParsedSearchQuery],
        filters: Optional[SearchFilters] = None,
    ) -> Tuple[List[CandidateProjection], bool]:
        where_clauses, params = _build_sql_filter_clauses(filters, alias="j", is_sqlite=False)
        parsed = parsed_query or ParsedSearchQuery(raw_query="", is_empty=True)
        helper = SqliteFts5Backend()
        res = helper._sql_like_search(db, parsed, where_clauses, params, sort_by="newest", limit=100000, offset=0, fallback_used=parsed.fallback_used)
        if not res.job_ids:
            return [], res.fallback_used
        ph = ", ".join(f":pid_{i}" for i in range(len(res.job_ids)))
        p_map = {f"pid_{i}": jid for i, jid in enumerate(res.job_ids)}
        rows = db.execute(text(f"SELECT {helper._PROJ_COLS} FROM job_listings j WHERE j.id IN ({ph})"), p_map).fetchall()
        return helper._rows_to_projections(rows, has_bm25=False), res.fallback_used


_SQLITE_BACKEND = SqliteFts5Backend()
_GENERIC_BACKEND = SqlFallbackBackend()


def get_search_backend(db: Session) -> SearchBackend:
    """Returns the appropriate `SearchBackend` for the active database dialect."""
    if db.bind and db.bind.dialect.name == "sqlite":
        return _SQLITE_BACKEND
    return _GENERIC_BACKEND


def rebuild_search_index(db: Session, batch_size: int = 500) -> Dict[str, Any]:
    """Idempotent helper to rebuild the active backend's job search index."""
    backend = get_search_backend(db)
    return backend.rebuild_index(db, batch_size=batch_size)
