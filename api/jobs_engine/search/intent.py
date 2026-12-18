"""
Deterministic query-intent interpreter for RESII job search.

Extracts structured search signals (role, skills, seniority/experience level,
employment type, workplace mode, locations, function/domain, and exclusions)
while always preserving the original raw query.

Optional LLM enrichment is disabled by default (`SEARCH_LLM_INTENT_ENABLED=False`)
so search works reliably with zero external API calls or keys.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from api.jobs_engine.search.query_parser import ParsedSearchQuery, parse_search_query


# Canonical skills & common query aliases (matched safely with boundary guards)
_INTENT_SKILL_ALIASES: Tuple[Tuple[str, str], ...] = (
    ("python", "Python"),
    ("py", "Python"),
    ("typescript", "TypeScript"),
    ("ts", "TypeScript"),
    ("javascript", "JavaScript"),
    ("js", "JavaScript"),
    ("golang", "Go"),
    ("go", "Go"),
    ("rust", "Rust"),
    ("java", "Java"),
    ("c++", "C++"),
    ("c#", "C#"),
    (".net", ".NET"),
    ("sql", "SQL"),
    ("postgresql", "PostgreSQL"),
    ("postgres", "PostgreSQL"),
    ("mysql", "MySQL"),
    ("sqlite", "SQLite"),
    ("mongodb", "MongoDB"),
    ("redis", "Redis"),
    ("qdrant", "Qdrant"),
    ("pinecone", "Pinecone"),
    ("react", "React"),
    ("reactjs", "React"),
    ("next.js", "Next.js"),
    ("nextjs", "Next.js"),
    ("node.js", "Node.js"),
    ("nodejs", "Node.js"),
    ("fastapi", "FastAPI"),
    ("django", "Django"),
    ("flask", "Flask"),
    ("pytorch", "PyTorch"),
    ("tensorflow", "TensorFlow"),
    ("keras", "Keras"),
    ("scikit-learn", "scikit-learn"),
    ("sklearn", "scikit-learn"),
    ("xgboost", "XGBoost"),
    ("pandas", "Pandas"),
    ("numpy", "NumPy"),
    ("spark", "Apache Spark"),
    ("pyspark", "PySpark"),
    ("airflow", "Airflow"),
    ("databricks", "Databricks"),
    ("snowflake", "Snowflake"),
    ("langchain", "LangChain"),
    ("langgraph", "LangGraph"),
    ("llamaindex", "LlamaIndex"),
    ("huggingface", "Hugging Face"),
    ("hugging face", "Hugging Face"),
    ("rag", "RAG"),
    ("llm", "Large Language Models"),
    ("llms", "Large Language Models"),
    ("genai", "Generative AI"),
    ("gen ai", "Generative AI"),
    ("generative ai", "Generative AI"),
    ("nlp", "NLP"),
    ("computer vision", "Computer Vision"),
    ("deep learning", "Deep Learning"),
    ("machine learning", "Machine Learning"),
    ("mlops", "MLOps"),
    ("docker", "Docker"),
    ("kubernetes", "Kubernetes"),
    ("k8s", "Kubernetes"),
    ("terraform", "Terraform"),
    ("aws", "AWS"),
    ("gcp", "GCP"),
    ("azure", "Azure"),
    ("kafka", "Kafka"),
    ("graphql", "GraphQL"),
    ("power bi", "Power BI"),
    ("tableau", "Tableau"),
)

_LOCATION_PATTERNS: Tuple[Tuple[str, str], ...] = (
    ("bengaluru", "Bengaluru"),
    ("bangalore", "Bangalore"),
    ("blr", "Bengaluru"),
    ("mumbai", "Mumbai"),
    ("pune", "Pune"),
    ("hyderabad", "Hyderabad"),
    ("delhi", "Delhi"),
    ("ncr", "Delhi NCR"),
    ("gurgaon", "Gurugram"),
    ("gurugram", "Gurugram"),
    ("noida", "Noida"),
    ("chennai", "Chennai"),
    ("kolkata", "Kolkata"),
    ("nagpur", "Nagpur"),
    ("india", "India"),
    ("united states", "United States"),
    ("usa", "United States"),
    ("united kingdom", "United Kingdom"),
    ("uk", "United Kingdom"),
    ("germany", "Germany"),
    ("canada", "Canada"),
    ("singapore", "Singapore"),
    ("europe", "Europe"),
)

_FUNCTION_RULES: Tuple[Tuple[Tuple[str, ...], str, str], ...] = (
    (("genai", "gen ai", "generative ai", "llm", "llms", "nlp", "rag", "langgraph", "langchain"), "NLP & LLMs", "AI & Machine Learning"),
    (("ai research", "ml research", "research intern", "research scientist"), "AI Research", "AI & Machine Learning"),
    (("computer vision", "cv engineer", "opencv", "vision"), "Computer Vision", "AI & Machine Learning"),
    (("machine learning", "ml engineer", "ai engineer", "ai/ml", "deep learning", "pytorch", "tensorflow", "ml"), "AI & Machine Learning", "AI & Machine Learning"),
    (("data scientist", "data science"), "Data Science", "Data & Analytics"),
    (("data engineer", "etl", "pyspark", "airflow", "databricks", "snowflake"), "Data Engineering", "Data & Analytics"),
    (("data analyst", "data analytics", "business intelligence", "power bi", "tableau"), "Data Analytics", "Data & Analytics"),
    (("backend", "fastapi", "django", "flask", "spring boot", "api engineer"), "Backend Engineering", "Software & Technology"),
    (("frontend", "front-end", "react", "next.js", "vue", "angular"), "Frontend Engineering", "Software & Technology"),
    (("full-stack", "full stack", "fullstack"), "Full-Stack Engineering", "Software & Technology"),
    (("devops", "sre", "cloud", "kubernetes", "terraform", "platform engineer"), "Cloud & DevOps", "Cloud & Infrastructure"),
    (("cybersecurity", "security engineer", "appsec", "infosec"), "Cybersecurity", "Security"),
    (("product manager", "product management", "technical product"), "Product Management", "Product"),
    (("software engineer", "software developer", "sde", "developer"), "Software Engineering", "Software & Technology"),
)

_ROLE_LABELS: Tuple[Tuple[str, str], ...] = (
    ("generative ai engineer", "GenAI Engineer"),
    ("genai engineer", "GenAI Engineer"),
    ("genai intern", "GenAI Intern"),
    ("ai/ml", "AI/ML Engineer"),
    ("ai engineer", "AI Engineer"),
    ("machine learning engineer", "Machine Learning Engineer"),
    ("ml engineer", "Machine Learning Engineer"),
    ("data scientist", "Data Scientist"),
    ("data science", "Data Scientist"),
    ("data engineer", "Data Engineer"),
    ("data analyst", "Data Analyst"),
    ("computer vision", "Computer Vision Engineer"),
    ("nlp", "NLP Engineer"),
    ("full-stack", "Full-Stack Engineer"),
    ("full stack", "Full-Stack Engineer"),
    ("fullstack", "Full-Stack Engineer"),
    ("backend", "Backend Engineer"),
    ("frontend", "Frontend Engineer"),
    ("devops", "DevOps Engineer"),
    ("software engineer", "Software Engineer"),
    ("product manager", "Product Manager"),
    ("genai", "GenAI / AI Engineer"),
)


def _contains_token_or_phrase(text_lower: str, needle: str) -> bool:
    """Boundary-safe match handling symbols like `c++`, `c#`, `.net`, `node.js`."""
    escaped = re.escape(needle)
    pattern = r"(?<![a-z0-9_])" + escaped + r"(?![a-z0-9_])"
    return re.search(pattern, text_lower) is not None


@dataclass
class QueryIntent:
    """Structured interpretation of a user's job search query."""
    raw_query: str
    role: Optional[str] = None
    skills: List[str] = field(default_factory=list)
    experience_levels: List[str] = field(default_factory=list)
    employment_types: List[str] = field(default_factory=list)
    workplace_types: List[str] = field(default_factory=list)
    locations: List[str] = field(default_factory=list)
    functions: List[str] = field(default_factory=list)
    industries: List[str] = field(default_factory=list)
    excluded_terms: List[str] = field(default_factory=list)
    llm_used: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "raw_query": self.raw_query,
            "role": self.role,
            "skills": self.skills,
            "experience_levels": self.experience_levels,
            "employment_types": self.employment_types,
            "workplace_types": self.workplace_types,
            "locations": self.locations,
            "functions": self.functions,
            "industries": self.industries,
            "excluded_terms": self.excluded_terms,
            "llm_used": self.llm_used,
        }


def interpret_query_intent(
    raw_query: Optional[str],
    parsed: Optional[ParsedSearchQuery] = None,
    llm_enabled: bool = False,
) -> QueryIntent:
    """
    Interprets a natural-language or structured search query into structured intent
    deterministically without discarding the original query.

    `llm_enabled` is disabled by default and reserved for optional future enrichment.
    """
    raw = (raw_query or "").strip()
    if not raw:
        return QueryIntent(raw_query="")

    if parsed is None:
        parsed = parse_search_query(raw)

    # Strip negated fragments before extracting positive intent signals
    positive_text = re.sub(r'(?:^|\s)-(?:"[^"]*"|\S+)', " ", raw).strip()
    pos_lower = positive_text.lower()

    # 1. Skills
    skills: List[str] = []
    for alias, canonical in _INTENT_SKILL_ALIASES:
        if _contains_token_or_phrase(pos_lower, alias) and canonical not in skills:
            skills.append(canonical)

    # 2. Workplace types
    workplace_types: List[str] = []
    if any(_contains_token_or_phrase(pos_lower, k) for k in ("remote", "wfh", "work from home")):
        workplace_types.append("remote")
    if _contains_token_or_phrase(pos_lower, "hybrid"):
        workplace_types.append("hybrid")
    if any(_contains_token_or_phrase(pos_lower, k) for k in ("on-site", "onsite", "on site", "in-person", "in person")):
        workplace_types.append("on_site")

    # 3. Experience levels & employment types
    experience_levels: List[str] = []
    employment_types: List[str] = []
    if any(_contains_token_or_phrase(pos_lower, k) for k in ("intern", "internship", "internships", "co-op", "coop")):
        experience_levels.append("internship")
        employment_types.append("internship")
    if any(_contains_token_or_phrase(pos_lower, k) for k in ("fresher", "freshers", "entry level", "entry-level", "graduate", "new grad", "2026 graduate", "2027 graduate", "2027 graduates")):
        if "fresher" not in experience_levels:
            experience_levels.append("fresher")
    if any(_contains_token_or_phrase(pos_lower, k) for k in ("junior", "jr", "0-2", "1-2")):
        if "0-2 yrs" not in experience_levels:
            experience_levels.append("0-2 yrs")
    if any(_contains_token_or_phrase(pos_lower, k) for k in ("senior", "sr")):
        experience_levels.append("senior")
    if any(_contains_token_or_phrase(pos_lower, k) for k in ("staff", "principal", "lead", "architect")):
        experience_levels.append("lead")

    if any(_contains_token_or_phrase(pos_lower, k) for k in ("full-time", "full time", "fulltime")):
        employment_types.append("full_time")
    if any(_contains_token_or_phrase(pos_lower, k) for k in ("part-time", "part time")):
        employment_types.append("part_time")
    if any(_contains_token_or_phrase(pos_lower, k) for k in ("contract", "contractor", "freelance")):
        employment_types.append("contract")

    # 4. Locations
    locations: List[str] = []
    for needle, label in _LOCATION_PATTERNS:
        if _contains_token_or_phrase(pos_lower, needle) and label not in locations:
            locations.append(label)

    # 5. Functions & industries
    functions: List[str] = []
    industries: List[str] = []
    for keywords, fn_name, ind_name in _FUNCTION_RULES:
        if any(_contains_token_or_phrase(pos_lower, kw) for kw in keywords):
            if fn_name not in functions:
                functions.append(fn_name)
            if fn_name in ("NLP & LLMs", "AI Research", "Computer Vision") and "AI & Machine Learning" not in functions:
                functions.append("AI & Machine Learning")
            if ind_name not in industries:
                industries.append(ind_name)

    # 6. Role label
    role: Optional[str] = None
    for needle, role_label in _ROLE_LABELS:
        if _contains_token_or_phrase(pos_lower, needle):
            role = role_label
            break

    excluded = list(dict.fromkeys(parsed.excluded_phrases + parsed.excluded_terms))

    # Optional LLM enrichment hook remains disabled unless explicitly enabled
    llm_used = False
    if llm_enabled:
        # Reserved for optional future LLM refinement without affecting deterministic baseline.
        llm_used = False

    return QueryIntent(
        raw_query=raw,
        role=role,
        skills=skills,
        experience_levels=experience_levels,
        employment_types=employment_types,
        workplace_types=workplace_types,
        locations=locations,
        functions=functions,
        industries=industries,
        excluded_terms=excluded,
        llm_used=llm_used,
    )
