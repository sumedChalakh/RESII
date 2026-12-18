"""
Reproducible Phase 7 Search Quality Evaluation Dataset, Deterministic Rubric,
and Retrieval Metric Harness for RESII Job Search.

NOTE ON JUDGMENT METHODOLOGY:
Relevance grades (0=irrelevant, 1=marginally relevant, 2=relevant, 3=highly relevant)
are generated programmatically across all active jobs using a transparent, deterministic
rubric (`grade_job_relevance`), NOT fabricated human annotations. Every judgment record
carries `judgment_source="deterministic_rubric"` alongside its limitations.
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

from api.jobs_engine.search.backend import CandidateProjection, SearchFilters, SqliteFts5Backend, _build_sql_filter_clauses
from api.jobs_engine.search.fuzzy import run_fuzzy_fallback
from api.jobs_engine.search.intent import interpret_query_intent
from api.jobs_engine.search.query_parser import parse_search_query
from api.jobs_engine.search.ranker import CandidateContext, RankingWeights, DEFAULT_RANKING_WEIGHTS, rank_candidates


@dataclass(frozen=True)
class EvalQueryCase:
    id: str
    category: str
    query: str
    expected_title_terms: Tuple[str, ...] = ()
    required_positive_terms: Tuple[str, ...] = ()
    excluded_terms: Tuple[str, ...] = ()
    expected_seniority: Tuple[str, ...] = ()
    expected_workplace: Optional[str] = None
    expected_locations: Tuple[str, ...] = ()
    filter_countries: Tuple[str, ...] = ()
    filter_locations: Tuple[str, ...] = ()
    filter_workplace_types: Tuple[str, ...] = ()
    filter_experience_levels: Tuple[str, ...] = ()
    filter_employment_types: Tuple[str, ...] = ()
    filter_function_ids: Tuple[str, ...] = ()
    expect_correction: bool = False
    expected_corrected_tokens: Tuple[str, ...] = ()
    expect_zero_results: bool = False
    judgment_source: str = "deterministic_rubric"


# 108 realistic job search queries spanning all 14 evaluation categories (>= 100 required)
EVAL_QUERIES: Tuple[EvalQueryCase, ...] = (
    # --- 1. AI Engineer (8) ---
    EvalQueryCase("q001", "ai_engineer", "AI Engineer", ("ai engineer", "artificial intelligence"), ("ai", "engineer")),
    EvalQueryCase("q002", "ai_engineer", "AI Engineer Python", ("ai engineer", "ai"), ("ai", "python")),
    EvalQueryCase("q003", "ai_engineer", "Senior AI Engineer", ("ai engineer", "ai"), ("ai", "senior"), expected_seniority=("senior", "lead", "director")),
    EvalQueryCase("q004", "ai_engineer", "Founding AI Engineer", ("ai engineer", "ai"), ("ai", "founding")),
    EvalQueryCase("q005", "ai_engineer", "Applied AI Engineer", ("applied ai", "ai engineer"), ("ai", "engineer")),
    EvalQueryCase("q006", "ai_engineer", "AI Systems Engineer", ("ai", "systems"), ("ai", "systems")),
    EvalQueryCase("q007", "ai_engineer", "AI Platform Engineer", ("ai", "platform"), ("ai", "platform")),
    EvalQueryCase("q008", "ai_engineer", "AI Software Engineer", ("ai", "software engineer"), ("ai", "software")),

    # --- 2. Machine Learning Engineer (8) ---
    EvalQueryCase("q009", "ml_engineer", "Machine Learning Engineer", ("machine learning engineer", "ml engineer", "machine learning"), ("machine learning",)),
    EvalQueryCase("q010", "ml_engineer", "ML Engineer PyTorch", ("machine learning", "ml engineer"), ("machine learning", "pytorch")),
    EvalQueryCase("q011", "ml_engineer", "Staff Machine Learning Engineer", ("machine learning", "ml engineer"), ("machine learning", "staff"), expected_seniority=("senior", "lead", "director")),
    EvalQueryCase("q012", "ml_engineer", "Applied ML Engineer", ("applied ml", "machine learning"), ("ml", "machine learning")),
    EvalQueryCase("q013", "ml_engineer", "ML Infrastructure Engineer", ("ml", "machine learning", "infrastructure"), ("machine learning", "infrastructure")),
    EvalQueryCase("q014", "ml_engineer", "MLOps Engineer", ("mlops", "ml ops", "machine learning"), ("mlops",)),
    EvalQueryCase("q015", "ml_engineer", "Deep Learning Engineer", ("deep learning", "machine learning", "ai"), ("deep learning",)),
    EvalQueryCase("q016", "ml_engineer", "Computer Vision Engineer", ("computer vision", "vision", "ml"), ("computer vision",)),

    # --- 3. Data Scientist (8) ---
    EvalQueryCase("q017", "data_scientist", "Data Scientist", ("data scientist", "data science"), ("data scientist",)),
    EvalQueryCase("q018", "data_scientist", "Data Scientist Python SQL", ("data scientist", "data science"), ("data scientist", "python", "sql")),
    EvalQueryCase("q019", "data_scientist", "Senior Data Scientist", ("data scientist",), ("data scientist", "senior"), expected_seniority=("senior", "lead", "director")),
    EvalQueryCase("q020", "data_scientist", "Applied Data Scientist", ("applied data scientist", "data scientist"), ("data scientist",)),
    EvalQueryCase("q021", "data_scientist", "Product Data Scientist", ("data scientist",), ("data scientist", "product")),
    EvalQueryCase("q022", "data_scientist", "NLP Data Scientist", ("data scientist", "nlp"), ("data scientist", "nlp")),
    EvalQueryCase("q023", "data_scientist", "Data Analyst", ("data analyst", "analytics"), ("data analyst",)),
    EvalQueryCase("q024", "data_scientist", "Quantitative Data Scientist", ("data scientist", "quant"), ("data scientist",)),

    # --- 4. GenAI Engineer (8) ---
    EvalQueryCase("q025", "genai_engineer", "Generative AI Engineer", ("generative ai", "genai", "llm"), ("generative ai",)),
    EvalQueryCase("q026", "genai_engineer", "GenAI Engineer", ("genai", "generative ai", "ai engineer"), ("genai",)),
    EvalQueryCase("q027", "genai_engineer", "LLM Engineer", ("llm", "large language", "generative ai"), ("llm",)),
    EvalQueryCase("q028", "genai_engineer", "Generative AI Python", ("generative ai", "genai", "llm"), ("generative ai", "python")),
    EvalQueryCase("q029", "genai_engineer", "NLP LLM Engineer", ("nlp", "llm", "language model"), ("nlp", "llm")),
    EvalQueryCase("q030", "genai_engineer", "Conversational AI Engineer", ("conversational ai", "ai engineer", "nlp"), ("ai",)),
    EvalQueryCase("q031", "genai_engineer", "Prompt Engineer GenAI", ("prompt", "genai", "generative ai", "ai"), ("generative ai",)),
    EvalQueryCase("q032", "genai_engineer", "LLM Evaluation Engineer", ("llm", "ai", "evaluation"), ("llm",)),

    # --- 5. RAG Engineer (7) ---
    EvalQueryCase("q033", "rag_engineer", "RAG Engineer", ("rag", "ai engineer", "llm"), ("rag",)),
    EvalQueryCase("q034", "rag_engineer", "Python RAG", ("ai", "llm", "python", "rag"), ("python", "rag")),
    EvalQueryCase("q035", "rag_engineer", "Vector Search RAG", ("search", "vector", "rag"), ("vector", "search")),
    EvalQueryCase("q036", "rag_engineer", "Retrieval Augmented Generation", ("rag", "llm", "ai"), ("retrieval augmented generation",)),
    EvalQueryCase("q037", "rag_engineer", "LangChain RAG Python", ("ai", "llm", "python"), ("langchain", "python")),
    EvalQueryCase("q038", "rag_engineer", "Knowledge Graph RAG", ("ai", "data", "search"), ("rag", "knowledge")),
    EvalQueryCase("q039", "rag_engineer", "Enterprise Search LLM", ("search", "llm", "ai"), ("search", "llm")),

    # --- 6. Agentic AI Engineer (7) ---
    EvalQueryCase("q040", "agentic_ai", "Agentic AI Engineer", ("agentic", "ai engineer", "agents"), ("agent", "ai")),
    EvalQueryCase("q041", "agentic_ai", "LangGraph Agentic AI", ("ai", "agent", "langgraph"), ("langgraph",)),
    EvalQueryCase("q042", "agentic_ai", "AI Agents Engineer", ("agent", "ai engineer"), ("agent", "ai")),
    EvalQueryCase("q043", "agentic_ai", "Multi Agent Systems AI", ("agent", "ai"), ("agent", "ai")),
    EvalQueryCase("q044", "agentic_ai", "Autonomous Agents LLM", ("agent", "llm", "ai"), ("agent", "llm")),
    EvalQueryCase("q045", "agentic_ai", "LangGraph Python", ("python", "ai", "engineer"), ("langgraph", "python")),
    EvalQueryCase("q046", "agentic_ai", "AI Workflow Automation Engineer", ("ai", "automation", "engineer"), ("ai", "automation")),

    # --- 7. Data Engineer (8) ---
    EvalQueryCase("q047", "data_engineer", "Data Engineer", ("data engineer", "data engineering"), ("data engineer",)),
    EvalQueryCase("q048", "data_engineer", "Data Engineer Python SQL", ("data engineer",), ("data engineer", "python", "sql")),
    EvalQueryCase("q049", "data_engineer", "PySpark Data Engineer", ("data engineer", "spark"), ("pyspark", "spark")),
    EvalQueryCase("q050", "data_engineer", "Databricks Data Engineer", ("data engineer", "databricks"), ("databricks",)),
    EvalQueryCase("q051", "data_engineer", "Snowflake Data Engineer", ("data engineer", "snowflake"), ("snowflake",)),
    EvalQueryCase("q052", "data_engineer", "ETL Data Pipeline Engineer", ("data engineer", "pipeline", "etl"), ("data engineer", "etl")),
    EvalQueryCase("q053", "data_engineer", "Analytics Engineer dbt", ("analytics engineer", "data engineer"), ("dbt",)),
    EvalQueryCase("q054", "data_engineer", "Kafka Streaming Data Engineer", ("data engineer", "streaming"), ("kafka",)),

    # --- 8. AI Internships & Fresher Roles (10) ---
    EvalQueryCase("q055", "internships_fresher", "AI Engineer Internship India", ("ai", "intern"), ("ai", "intern"), expected_seniority=("internship",), expected_locations=("india",), filter_countries=("India",), filter_experience_levels=("internship",)),
    EvalQueryCase("q056", "internships_fresher", "GenAI Intern Remote", ("genai", "generative ai", "ai", "intern"), ("intern",), expected_seniority=("internship",), expected_workplace="remote", filter_workplace_types=("remote",), filter_experience_levels=("internship",)),
    EvalQueryCase("q057", "internships_fresher", "Machine Learning Intern", ("machine learning", "ml", "intern"), ("machine learning", "intern"), expected_seniority=("internship",), filter_experience_levels=("internship",)),
    EvalQueryCase("q058", "internships_fresher", "ML Research Intern", ("research intern", "machine learning", "ai"), ("research", "intern"), expected_seniority=("internship",)),
    EvalQueryCase("q059", "internships_fresher", "Python Data Science Internship", ("data science", "data scientist", "intern"), ("python", "data", "intern"), expected_seniority=("internship",)),
    EvalQueryCase("q060", "internships_fresher", "Computer Vision Intern", ("computer vision", "vision", "intern"), ("vision", "intern"), expected_seniority=("internship",)),
    EvalQueryCase("q061", "internships_fresher", "Software Engineering Intern India", ("software", "intern"), ("software", "intern"), expected_seniority=("internship",), expected_locations=("india",), filter_countries=("India",), filter_experience_levels=("internship",)),
    EvalQueryCase("q062", "internships_fresher", "Data Engineering Intern", ("data", "intern"), ("data", "intern"), expected_seniority=("internship",)),
    EvalQueryCase("q063", "internships_fresher", "NLP Intern", ("nlp", "language", "intern"), ("nlp", "intern"), expected_seniority=("internship",)),
    EvalQueryCase("q064", "internships_fresher", "Remote internship Python", ("intern", "python"), ("python", "intern"), expected_seniority=("internship",), expected_workplace="remote"),

    # --- 9. Experience & Seniority Constraints (8) ---
    EvalQueryCase("q065", "seniority_constraints", "Machine Learning Engineer Fresher", ("machine learning", "ml"), ("machine learning",), expected_seniority=("fresher", "entry_level", "0-2 yrs", "internship")),
    EvalQueryCase("q066", "seniority_constraints", "Entry-Level Data Engineer", ("data engineer",), ("data engineer",), expected_seniority=("fresher", "entry_level", "0-2 yrs", "internship")),
    EvalQueryCase("q067", "seniority_constraints", "Entry-Level Software Engineer", ("software engineer", "developer"), ("software",), expected_seniority=("fresher", "entry_level", "0-2 yrs", "internship"), filter_experience_levels=("entry_level", "fresher")),
    EvalQueryCase("q068", "seniority_constraints", "Junior Python Developer", ("python", "developer", "engineer"), ("python",), expected_seniority=("fresher", "entry_level", "0-2 yrs", "associate")),
    EvalQueryCase("q069", "seniority_constraints", "Associate Product Manager", ("associate product", "product manager"), ("product",), expected_seniority=("associate", "entry_level", "0-2 yrs")),
    EvalQueryCase("q070", "seniority_constraints", "Senior Backend Engineer", ("backend", "senior"), ("backend", "senior"), expected_seniority=("senior", "lead", "director")),
    EvalQueryCase("q071", "seniority_constraints", "Lead Machine Learning Engineer", ("machine learning", "lead", "principal"), ("machine learning", "lead"), expected_seniority=("senior", "lead", "director")),
    EvalQueryCase("q072", "seniority_constraints", "Director of Engineering", ("director", "engineering"), ("director", "engineering"), expected_seniority=("director", "lead")),

    # --- 10. Location & Remote Preferences (10) ---
    EvalQueryCase("q073", "location_remote", "AI/ML jobs in Bangalore", ("ai", "machine learning", "ml"), ("ai",), expected_locations=("bangalore", "bengaluru")),
    EvalQueryCase("q074", "location_remote", "Software Engineer Bengaluru", ("software engineer", "developer", "backend"), ("software",), expected_locations=("bengaluru", "bangalore")),
    EvalQueryCase("q075", "location_remote", "Data Scientist India", ("data scientist", "data science"), ("data scientist",), expected_locations=("india",), filter_countries=("India",)),
    EvalQueryCase("q076", "location_remote", "Backend Engineer Pune", ("backend", "software engineer"), ("backend",), expected_locations=("pune",)),
    EvalQueryCase("q077", "location_remote", "Data Engineer Hyderabad", ("data engineer",), ("data engineer",), expected_locations=("hyderabad",)),
    EvalQueryCase("q078", "location_remote", "Remote AI Engineer", ("ai engineer", "ai"), ("ai",), expected_workplace="remote"),
    EvalQueryCase("q079", "location_remote", "Remote Software Engineer India", ("software engineer", "developer"), ("software",), expected_workplace="remote", expected_locations=("india",), filter_countries=("India",), filter_workplace_types=("remote",)),
    EvalQueryCase("q080", "location_remote", "Hybrid ML Engineer London", ("machine learning", "ml"), ("machine learning",), expected_workplace="hybrid", expected_locations=("london",)),
    EvalQueryCase("q081", "location_remote", "Backend Engineer United States", ("backend", "software engineer"), ("backend",), expected_locations=("united states", "us"), filter_countries=("United States",)),
    EvalQueryCase("q082", "location_remote", "Full-Stack Developer Germany", ("full-stack", "fullstack", "developer"), ("developer",), expected_locations=("germany",), filter_countries=("Germany",)),

    # --- 11. Required & Excluded Skills (8) ---
    EvalQueryCase("q083", "skills_and_exclusions", "AI Engineer -Senior", ("ai engineer", "ai"), ("ai", "engineer"), excluded_terms=("senior",)),
    EvalQueryCase("q084", "skills_and_exclusions", "GenAI Intern -Experienced", ("genai", "generative ai", "ai", "intern"), ("intern",), excluded_terms=("experienced",), expected_seniority=("internship",)),
    EvalQueryCase("q085", "skills_and_exclusions", "Python FastAPI PostgreSQL", ("python", "backend", "engineer"), ("python", "fastapi", "postgresql")),
    EvalQueryCase("q086", "skills_and_exclusions", "PyTorch Transformers -TensorFlow", ("machine learning", "ai", "pytorch"), ("pytorch",), excluded_terms=("tensorflow",)),
    EvalQueryCase("q087", "skills_and_exclusions", "React TypeScript -Angular", ("frontend", "react", "full-stack"), ("react", "typescript"), excluded_terms=("angular",)),
    EvalQueryCase("q088", "skills_and_exclusions", "Kubernetes Docker AWS -Intern", ("devops", "cloud", "platform", "sre"), ("kubernetes", "docker", "aws"), excluded_terms=("intern",)),
    EvalQueryCase("q089", "skills_and_exclusions", "Data Engineer Python -Lead", ("data engineer",), ("data engineer", "python"), excluded_terms=("lead",)),
    EvalQueryCase("q090", "skills_and_exclusions", "Backend Go Rust -Junior", ("backend", "engineer"), ("go", "rust"), excluded_terms=("junior",)),

    # --- 12. Quoted Phrases & OR Expressions (8) ---
    EvalQueryCase("q091", "phrases_and_or", '"Machine Learning Engineer"', ("machine learning engineer",), ("machine learning engineer",)),
    EvalQueryCase("q092", "phrases_and_or", '"Generative AI"', ("generative ai",), ("generative ai",)),
    EvalQueryCase("q093", "phrases_and_or", '"Data Scientist" Python', ("data scientist",), ("data scientist", "python")),
    EvalQueryCase("q094", "phrases_and_or", "AI OR ML", ("ai", "ml", "machine learning"), ("ai",)),
    EvalQueryCase("q095", "phrases_and_or", "PyTorch OR TensorFlow", ("machine learning", "deep learning", "ai"), ("pytorch",)),
    EvalQueryCase("q096", "phrases_and_or", '"Computer Vision" OR NLP', ("computer vision", "nlp"), ("computer vision",)),
    EvalQueryCase("q097", "phrases_and_or", '"Backend Engineer" OR "Platform Engineer"', ("backend engineer", "platform engineer"), ("backend",)),
    EvalQueryCase("q098", "phrases_and_or", '"Software Engineer" -"Senior Software Engineer"', ("software engineer",), ("software engineer",), excluded_terms=("senior software engineer",)),

    # --- 13. Typographical Errors (6) ---
    EvalQueryCase("q099", "typos", "Machne Learning", ("machine learning", "ml"), ("machine learning",), expect_correction=True, expected_corrected_tokens=("machine",)),
    EvalQueryCase("q100", "typos", "Pythn Developer", ("python", "developer", "engineer"), ("python", "developer"), expect_correction=True, expected_corrected_tokens=("python",)),
    EvalQueryCase("q101", "typos", "Genarative AI", ("generative ai", "ai"), ("generative ai",), expect_correction=True, expected_corrected_tokens=("generative",)),
    EvalQueryCase("q102", "typos", "Kuberntes Engineer", ("kubernetes", "devops", "platform"), ("kubernetes",), expect_correction=True, expected_corrected_tokens=("kubernetes",)),
    EvalQueryCase("q103", "typos", "Scintist Python", ("scientist", "data scientist"), ("scientist", "python"), expect_correction=True, expected_corrected_tokens=("scientist",)),
    EvalQueryCase("q104", "typos", "Enginere Backend", ("backend", "engineer"), ("engineer", "backend"), expect_correction=True, expected_corrected_tokens=("engineer",)),

    # --- 14. Ambiguous or Malformed Queries (4) ---
    EvalQueryCase("q105", "ambiguous_malformed", '"Machine Learning (unclosed', ("machine learning",), ("machine learning",)),
    EvalQueryCase("q106", "ambiguous_malformed", "Python AND", ("python", "engineer"), ("python",)),
    EvalQueryCase("q107", "ambiguous_malformed", "AI OR", ("ai", "engineer"), ("ai",)),
    EvalQueryCase("q108", "ambiguous_malformed", "???!!!", (), (), expect_zero_results=True),
)


@dataclass
class JobSnapshot:
    id: str
    job_title: str
    company_name: str
    description: str
    location: str
    city: str
    state: str
    country: str
    workplace_type: str
    employment_type: str
    experience_level: str
    posted_at: str
    skills_text: str
    functions: Tuple[str, ...]


def load_active_job_snapshots(db: Session) -> Dict[str, JobSnapshot]:
    """Loads active job projections once for reproducible deterministic grading."""
    rows = db.execute(
        text(
            "SELECT id, job_title, company_name, description, location, city, state, country, "
            "workplace_type, employment_type, experience_level, posted_at, "
            "coalesce(required_skills, '[]') || ' ' || coalesce(preferred_skills, '[]') || ' ' || coalesce(normalized_skills, '[]') AS sk, "
            "coalesce(functions, '[]') AS fns "
            "FROM job_listings WHERE is_active = 1"
        )
    ).fetchall()
    out: Dict[str, JobSnapshot] = {}
    for r in rows:
        fns = tuple(re.findall(r"[A-Z0-9_]+", str(r[13] or "")))
        out[r[0]] = JobSnapshot(
            id=r[0],
            job_title=r[1] or "",
            company_name=r[2] or "",
            description=r[3] or "",
            location=r[4] or "",
            city=r[5] or "",
            state=r[6] or "",
            country=r[7] or "",
            workplace_type=(r[8] or "on_site").lower(),
            employment_type=(r[9] or "full_time").lower(),
            experience_level=(r[10] or "mid").lower(),
            posted_at=r[11] or "",
            skills_text=str(r[12] or "").lower(),
            functions=fns,
        )
    return out


def _job_matches_locations(job: JobSnapshot, expected_locations: Sequence[str]) -> bool:
    if not expected_locations:
        return True
    hay = f"{job.location} {job.city} {job.state} {job.country}".lower()
    for loc in expected_locations:
        l = loc.lower()
        if l in ("bangalore", "bengaluru"):
            if "bangalore" in hay or "bengaluru" in hay:
                return True
        elif l == "us" or l == "united states":
            if "united states" in hay or re.search(r"(?<![a-z])u\.?s\.?a?(?![a-z])", hay):
                return True
        elif l in hay:
            return True
    return False


def is_seniority_mismatch(job: JobSnapshot, case: EvalQueryCase) -> bool:
    if not case.expected_seniority:
        return False
    exp_set = set(case.expected_seniority)
    je = job.experience_level
    tl = job.job_title.lower()
    # Treat explicit senior/lead/director title markers as senior even if level column lagged
    title_is_senior = any(k in tl for k in ("senior", "sr.", "sr ", "staff", "principal", "lead", "director", "head of"))
    title_is_intern = "intern" in tl or "internship" in tl

    if exp_set & {"internship", "fresher", "entry_level", "0-2 yrs"}:
        if je in ("senior", "lead", "director") or title_is_senior:
            return True
    if exp_set & {"senior", "lead", "director"}:
        if je == "internship" or title_is_intern:
            return True
    return False


def grade_job_relevance(job: JobSnapshot, case: EvalQueryCase) -> int:
    """
    Deterministic 0..3 relevance rubric across active database records.
    Returns:
      3 = Highly Relevant
      2 = Relevant
      1 = Marginally Relevant
      0 = Irrelevant
    """
    if case.expect_zero_results:
        return 0

    title_l = job.job_title.lower()
    desc_l = job.description.lower()
    full_hay = f"{title_l} {job.skills_text} {desc_l}"

    # Exclusion check (title, level, or skills/desc for explicit exclusions)
    for ex in case.excluded_terms:
        ex_l = ex.lower()
        if ex_l in title_l or ex_l in job.experience_level or ex_l in job.skills_text or ex_l in desc_l[:1500]:
            return 0

    # Strict filter constraints if present in case
    if case.filter_countries:
        allowed_c = {c.lower() for c in case.filter_countries}
        if job.country.lower() not in allowed_c:
            return 0
    if case.filter_experience_levels:
        if job.experience_level not in {e.lower() for e in case.filter_experience_levels}:
            return 0
    if case.filter_workplace_types:
        if job.workplace_type not in {w.lower() for w in case.filter_workplace_types}:
            return 0

    # Location requirement check
    if case.expected_locations and not _job_matches_locations(job, case.expected_locations):
        return 0

    # Title / term checks
    title_hit = any(t.lower() in title_l for t in case.expected_title_terms) if case.expected_title_terms else False
    pos_hits = 0
    for term in case.required_positive_terms:
        tl = term.lower()
        if len(tl) <= 2:
            if re.search(rf"(?<![a-z0-9]){re.escape(tl)}(?![a-z0-9])", f"{title_l} {job.skills_text}"):
                pos_hits += 1
        elif tl in full_hay:
            pos_hits += 1

    n_pos = len(case.required_positive_terms)
    pos_ratio = (pos_hits / n_pos) if n_pos > 0 else 0.0

    # For OR queries, any single alternative hit counts positively
    is_or_case = " OR " in case.query
    if not title_hit and pos_hits == 0:
        return 0
    if not is_or_case and n_pos >= 2 and pos_hits == 0:
        return 0

    sen_mismatch = is_seniority_mismatch(job, case)
    if sen_mismatch:
        return 1 if (title_hit or pos_ratio >= 0.5) else 0

    wp_ok = (case.expected_workplace is None) or (job.workplace_type == case.expected_workplace)

    if title_hit and (pos_ratio >= 0.75 or (is_or_case and pos_hits >= 1)) and wp_ok:
        return 3
    if title_hit or (pos_ratio >= 0.6 and wp_ok):
        return 2
    if pos_hits >= 1:
        return 1
    return 0


def _filters_from_case(case: EvalQueryCase) -> SearchFilters:
    return SearchFilters(
        countries=list(case.filter_countries),
        locations=list(case.filter_locations),
        workplace_types=list(case.filter_workplace_types),
        experience_levels=list(case.filter_experience_levels),
        employment_types=list(case.filter_employment_types),
        function_ids=list(case.filter_function_ids),
    )


def _baseline_ilike_search(db: Session, case: EvalQueryCase, limit: int = 20) -> List[str]:
    """Reproduces Phase 1 baseline SQL ILIKE + newest-first search."""
    fl = _filters_from_case(case)
    clauses, params = _build_sql_filter_clauses(fl, alias="j", is_sqlite=True)
    parsed = parse_search_query(case.query)
    if parsed.terms or parsed.phrases:
        or_parts = []
        for idx, tok in enumerate((parsed.phrases + parsed.terms)[:4]):
            pn = f"ilike_{idx}"
            params[pn] = f"%{tok.lower()}%"
            or_parts.append(f"(LOWER(j.job_title) LIKE :{pn} OR LOWER(j.description) LIKE :{pn})")
        if or_parts:
            # Phase 1 checked tokens loosely across newest-first records
            clauses.append("(" + " AND ".join(or_parts) + ")")
    elif case.query.strip() and not parsed.is_empty:
        params["ilike_raw"] = f"%{case.query.strip().lower()}%"
        clauses.append("(LOWER(j.job_title) LIKE :ilike_raw OR LOWER(j.description) LIKE :ilike_raw)")

    where_sql = " AND ".join(clauses)
    rows = db.execute(
        text(f"SELECT j.id FROM job_listings j WHERE {where_sql} ORDER BY j.posted_at DESC, j.id ASC LIMIT :lim"),
        {**params, "lim": limit},
    ).fetchall()
    return [r[0] for r in rows]


def _baseline_bm25_search(db: Session, backend: SqliteFts5Backend, case: EvalQueryCase, limit: int = 20) -> List[str]:
    """Phase 2 raw FTS5 weighted BM25 (no Phase 4 ranker, no typo fallback)."""
    fl = _filters_from_case(case)
    parsed = parse_search_query(case.query)
    res = backend.search(db, parsed_query=parsed, filters=fl, sort_by="relevance", limit=limit, offset=0)
    return list(res.job_ids)


def _ranked_engine_search(
    db: Session,
    backend: SqliteFts5Backend,
    case: EvalQueryCase,
    candidate_ctx: Optional[CandidateContext] = None,
    weights: RankingWeights = DEFAULT_RANKING_WEIGHTS,
    limit: int = 20,
) -> Tuple[List[str], Optional[str], bool]:
    """Current Phase 4-6 multi-component search with full-DB retrieval & typo fallback."""
    fl = _filters_from_case(case)
    parsed = parse_search_query(case.query)
    intent = interpret_query_intent(case.query, parsed=parsed, llm_enabled=False)
    cands, _ = backend.fetch_candidates(db, parsed_query=parsed, filters=fl)

    fuzzy_used = False
    corrected: Optional[str] = None
    rank_parsed = parsed
    if not parsed.is_empty and not parsed.is_pure_exclusion and len(cands) < 1:
        fz = run_fuzzy_fallback(db, backend, parsed, filters=fl, existing_candidates=cands, min_results=1)
        cands = fz.candidates
        fuzzy_used = fz.fuzzy_used
        corrected = fz.corrected_text
        if corrected:
            rank_parsed = parse_search_query(corrected)

    ranked = rank_candidates(
        cands,
        parsed_query=rank_parsed,
        intent=intent,
        candidate_ctx=candidate_ctx,
        weights=weights,
    )
    return [rc.projection.id for rc in ranked[:limit]], corrected, fuzzy_used


def _ndcg_at_k(rels: Sequence[int], ideal_rels: Sequence[int], k: int = 10) -> float:
    def dcg(vals: Sequence[int]) -> float:
        return sum(((2 ** r) - 1) / math.log2(idx + 2) for idx, r in enumerate(vals[:k]) if r > 0)

    idcg = dcg(sorted(ideal_rels, reverse=True))
    if idcg <= 0:
        return 0.0
    return dcg(rels) / idcg


def evaluate_search_modes(
    db: Session,
    queries: Sequence[EvalQueryCase] = EVAL_QUERIES,
    candidate_ctx: Optional[CandidateContext] = None,
    weights: RankingWeights = DEFAULT_RANKING_WEIGHTS,
) -> Dict[str, Any]:
    """
    Runs all `queries` against `baseline_ilike`, `baseline_bm25`, and `ranked_engine`
    and computes P@5, P@10, Recall@10, NDCG@10, MRR, zero-result rate, typo correction
    success rate, seniority mismatch rate, and location mismatch rate.
    """
    jobs_map = load_active_job_snapshots(db)
    backend = SqliteFts5Backend()
    backend.ensure_schema(db)

    modes = ("baseline_ilike", "baseline_bm25", "ranked_engine")
    per_mode_records: Dict[str, List[Dict[str, Any]]] = {m: [] for m in modes}

    t_start = time.perf_counter()
    for case in queries:
        # Ground-truth pool across all active jobs using deterministic rubric
        gt_rels: Dict[str, int] = {}
        relevant_pool_count = 0
        ideal_top_rels: List[int] = []
        if not case.expect_zero_results:
            for jid, snap in jobs_map.items():
                rel = grade_job_relevance(snap, case)
                if rel > 0:
                    gt_rels[jid] = rel
                    ideal_top_rels.append(rel)
                    if rel >= 2:
                        relevant_pool_count += 1

        # Execute each retrieval mode
        ilike_ids = _baseline_ilike_search(db, case, limit=20)
        bm25_ids = _baseline_bm25_search(db, backend, case, limit=20)
        ranked_ids, corrected_str, fuzzy_used = _ranked_engine_search(
            db, backend, case, candidate_ctx=candidate_ctx, weights=weights, limit=20
        )

        mode_outputs = {
            "baseline_ilike": (ilike_ids, None, False),
            "baseline_bm25": (bm25_ids, None, False),
            "ranked_engine": (ranked_ids, corrected_str, fuzzy_used),
        }

        for mode_name, (res_ids, corr_txt, fz_used) in mode_outputs.items():
            if case.expect_zero_results:
                rec = {
                    "id": case.id,
                    "category": case.category,
                    "expect_zero": True,
                    "zero_result": len(res_ids) == 0,
                    "p5": 1.0 if len(res_ids) == 0 else 0.0,
                    "p10": 1.0 if len(res_ids) == 0 else 0.0,
                    "r10": 1.0 if len(res_ids) == 0 else 0.0,
                    "ndcg10": 1.0 if len(res_ids) == 0 else 0.0,
                    "mrr": 1.0 if len(res_ids) == 0 else 0.0,
                    "corrected_ok": None,
                    "sen_mismatch_rate": None,
                    "loc_mismatch_rate": None,
                }
                per_mode_records[mode_name].append(rec)
                continue

            top10 = res_ids[:10]
            top5 = res_ids[:5]
            rels10 = [gt_rels.get(jid, 0) for jid in top10]
            rels20 = [gt_rels.get(jid, 0) for jid in res_ids[:20]]

            p5 = sum(1 for r in rels10[:5] if r >= 2) / max(1, min(5, len(top5))) if top5 else 0.0
            p10 = sum(1 for r in rels10 if r >= 2) / max(1, min(10, len(top10))) if top10 else 0.0
            hits10 = sum(1 for r in rels10 if r >= 2)
            r10 = (hits10 / min(10, relevant_pool_count)) if relevant_pool_count > 0 else (1.0 if not top10 else 0.0)
            # Normalized over max achievable hits@10 so small-pool queries (<10 rel) can achieve 1.0
            recall_full = (hits10 / relevant_pool_count) if relevant_pool_count > 0 else 0.0
            ndcg10 = _ndcg_at_k(rels10, ideal_top_rels, k=10) if relevant_pool_count > 0 or ideal_top_rels else 0.0

            mrr = 0.0
            for idx, r in enumerate(rels20):
                if r >= 2:
                    mrr = 1.0 / (idx + 1)
                    break

            sen_rate = None
            if case.expected_seniority and top10:
                sen_cnt = sum(1 for jid in top10 if jid in jobs_map and is_seniority_mismatch(jobs_map[jid], case))
                sen_rate = sen_cnt / len(top10)

            loc_rate = None
            if case.expected_locations and top10:
                loc_cnt = sum(
                    1 for jid in top10 if jid in jobs_map and not _job_matches_locations(jobs_map[jid], case.expected_locations)
                )
                loc_rate = loc_cnt / len(top10)

            corr_ok = None
            if case.expect_correction:
                corr_l = (corr_txt or "").lower()
                corr_ok = bool(
                    fz_used
                    and all(tok in corr_l for tok in case.expected_corrected_tokens)
                    and len(res_ids) > 0
                )

            per_mode_records[mode_name].append({
                "id": case.id,
                "category": case.category,
                "expect_zero": False,
                "relevant_pool": relevant_pool_count,
                "zero_result": len(res_ids) == 0,
                "p5": p5,
                "p10": p10,
                "r10": r10,
                "recall_full": recall_full,
                "ndcg10": ndcg10,
                "mrr": mrr,
                "corrected_ok": corr_ok,
                "sen_mismatch_rate": sen_rate,
                "loc_mismatch_rate": loc_rate,
            })

    def _agg(recs: List[Dict[str, Any]]) -> Dict[str, Any]:
        non_gibberish = [r for r in recs if not r["expect_zero"]]
        with_pool = [r for r in non_gibberish if r.get("relevant_pool", 0) > 0]
        target = with_pool or non_gibberish
        n = max(1, len(target))
        corr_recs = [r for r in recs if r["corrected_ok"] is not None]
        sen_recs = [r for r in recs if r["sen_mismatch_rate"] is not None]
        loc_recs = [r for r in recs if r["loc_mismatch_rate"] is not None]

        return {
            "queries": len(recs),
            "queries_with_relevant_pool": len(with_pool),
            "precision_at_5": round(sum(r["p5"] for r in target) / n, 4),
            "precision_at_10": round(sum(r["p10"] for r in target) / n, 4),
            "recall_at_10_capped": round(sum(r["r10"] for r in target) / n, 4),
            "recall_at_10_full": round(sum(r.get("recall_full", 0.0) for r in target) / n, 4),
            "ndcg_at_10": round(sum(r["ndcg10"] for r in target) / n, 4),
            "mrr": round(sum(r["mrr"] for r in target) / n, 4),
            "zero_result_rate": round(sum(1 for r in non_gibberish if r["zero_result"]) / max(1, len(non_gibberish)), 4),
            "correction_success_rate": round(sum(1 for r in corr_recs if r["corrected_ok"]) / len(corr_recs), 4) if corr_recs else None,
            "seniority_mismatch_rate": round(sum(r["sen_mismatch_rate"] for r in sen_recs) / len(sen_recs), 4) if sen_recs else None,
            "location_mismatch_rate": round(sum(r["loc_mismatch_rate"] for r in loc_recs) / len(loc_recs), 4) if loc_recs else None,
        }

    summary: Dict[str, Any] = {
        "dataset_size": len(queries),
        "active_jobs_evaluated": len(jobs_map),
        "judgment_source": "deterministic_rubric",
        "elapsed_seconds": round(time.perf_counter() - t_start, 2),
        "overall": {},
        "by_category": {},
    }

    cats = sorted({q.category for q in queries})
    for m in modes:
        recs = per_mode_records[m]
        summary["overall"][m] = _agg(recs)
        summary["by_category"][m] = {cat: _agg([r for r in recs if r["category"] == cat]) for cat in cats}

    return summary
