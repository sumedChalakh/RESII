"""
Centralized, extensible Job Function, Industry, Location, and Skills Taxonomy for RESII.

Provides deterministic, rule-based normalization across heterogeneous job sources
without requiring an external LLM or embedding service.
"""

from __future__ import annotations

import functools
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple


# ---------------------------------------------------------------------------
# 1. Skills Taxonomy & Alias Normalization
# ---------------------------------------------------------------------------

# Maps lowercase alias/variant -> canonical display name
SKILL_ALIAS_TO_CANONICAL: Dict[str, str] = {
    # Languages
    "python": "Python",
    "py": "Python",
    "typescript": "TypeScript",
    "ts": "TypeScript",
    "javascript": "JavaScript",
    "js": "JavaScript",
    "go": "Go",
    "golang": "Go",
    "rust": "Rust",
    "java": "Java",
    "c++": "C++",
    "cpp": "C++",
    "c#": "C#",
    "csharp": "C#",
    ".net": ".NET",
    "dotnet": ".NET",
    "ruby": "Ruby",
    "php": "PHP",
    "swift": "Swift",
    "kotlin": "Kotlin",
    "scala": "Scala",
    "r": "R",
    "sql": "SQL",
    "html": "HTML",
    "html5": "HTML",
    "css": "CSS",
    "css3": "CSS",
    "bash": "Bash",
    "shell": "Shell",
    # Frontend
    "react": "React",
    "react.js": "React",
    "reactjs": "React",
    "next.js": "Next.js",
    "nextjs": "Next.js",
    "vue": "Vue",
    "vue.js": "Vue",
    "vuejs": "Vue",
    "angular": "Angular",
    "svelte": "Svelte",
    "redux": "Redux",
    "tailwind": "Tailwind CSS",
    "tailwind css": "Tailwind CSS",
    "tailwindcss": "Tailwind CSS",
    "vite": "Vite",
    "webpack": "Webpack",
    # Backend & Frameworks
    "fastapi": "FastAPI",
    "django": "Django",
    "flask": "Flask",
    "node": "Node.js",
    "nodejs": "Node.js",
    "node.js": "Node.js",
    "express": "Express",
    "expressjs": "Express",
    "spring boot": "Spring Boot",
    "springboot": "Spring Boot",
    "nestjs": "NestJS",
    "ruby on rails": "Ruby on Rails",
    "asp.net": "ASP.NET",
    "graphql": "GraphQL",
    "rest api": "REST API",
    "rest apis": "REST API",
    "restful": "REST API",
    "grpc": "gRPC",
    "microservices": "Microservices",
    "distributed systems": "Distributed Systems",
    # AI / ML / Data
    "machine learning": "Machine Learning",
    "ml": "Machine Learning",
    "deep learning": "Deep Learning",
    "llm": "Large Language Models",
    "llms": "Large Language Models",
    "large language model": "Large Language Models",
    "large language models": "Large Language Models",
    "gen ai": "Generative AI",
    "genai": "Generative AI",
    "generative ai": "Generative AI",
    "nlp": "NLP",
    "natural language processing": "NLP",
    "computer vision": "Computer Vision",
    "opencv": "OpenCV",
    "rag": "RAG",
    "retrieval augmented generation": "RAG",
    "retrieval-augmented generation": "RAG",
    "pytorch": "PyTorch",
    "tensorflow": "TensorFlow",
    "keras": "Keras",
    "scikit-learn": "scikit-learn",
    "sklearn": "scikit-learn",
    "xgboost": "XGBoost",
    "lightgbm": "LightGBM",
    "hugging face": "Hugging Face",
    "huggingface": "Hugging Face",
    "transformers": "Transformers",
    "langchain": "LangChain",
    "langgraph": "LangGraph",
    "llamaindex": "LlamaIndex",
    "vllm": "vLLM",
    "mlops": "MLOps",
    "pandas": "Pandas",
    "numPy": "NumPy",
    "numpy": "NumPy",
    "scipy": "SciPy",
    "spark": "Apache Spark",
    "apache spark": "Apache Spark",
    "pyspark": "PySpark",
    "airflow": "Airflow",
    "apache airflow": "Airflow",
    "dbt": "dbt",
    "databricks": "Databricks",
    "openai": "OpenAI",
    "gemini": "Gemini API",
    "power bi": "Power BI",
    "powerbi": "Power BI",
    "tableau": "Tableau",
    "shap": "SHAP",
    # Cloud & DevOps
    "aws": "AWS",
    "amazon web services": "AWS",
    "gcp": "GCP",
    "google cloud": "GCP",
    "azure": "Azure",
    "microsoft azure": "Azure",
    "docker": "Docker",
    "kubernetes": "Kubernetes",
    "k8s": "Kubernetes",
    "terraform": "Terraform",
    "ansible": "Ansible",
    "ci/cd": "CI/CD",
    "github actions": "GitHub Actions",
    "kafka": "Kafka",
    "apache kafka": "Kafka",
    "rabbitmq": "RabbitMQ",
    "linux": "Linux",
    "prometheus": "Prometheus",
    "grafana": "Grafana",
    "git": "Git",
    # Databases & Vector Stores
    "postgresql": "PostgreSQL",
    "postgres": "PostgreSQL",
    "mysql": "MySQL",
    "mongodb": "MongoDB",
    "mongo": "MongoDB",
    "redis": "Redis",
    "elasticsearch": "Elasticsearch",
    "cassandra": "Cassandra",
    "snowflake": "Snowflake",
    "bigquery": "BigQuery",
    "dynamodb": "DynamoDB",
    "sqlite": "SQLite",
    "qdrant": "Qdrant",
    "pinecone": "Pinecone",
    "pgvector": "pgvector",
}

# Short/ambiguous tokens to ignore when scanning free-form description prose
# (still normalized if explicitly provided in structured skill lists).
_PROSE_SKIP_ALIASES: Set[str] = {"r", "go", "py", "ts", "js", "ml"}

# Single combined regex (longest aliases first) for fast O(N) single-pass extraction
_COMBINED_SKILL_ALIASES = sorted(
    (a for a in SKILL_ALIAS_TO_CANONICAL if a.lower() not in _PROSE_SKIP_ALIASES),
    key=len,
    reverse=True,
)
_COMBINED_SKILL_RE: re.Pattern = re.compile(
    r"(?<![a-z0-9_])(" + "|".join(re.escape(a.lower()) for a in _COMBINED_SKILL_ALIASES) + r")(?![a-z0-9_])",
    re.IGNORECASE,
)
_GO_CASE_RE: re.Pattern = re.compile(r"(?<![A-Za-z0-9_])(?:Go|Golang|golang)(?![A-Za-z0-9_])")

CANONICAL_SKILL_LIST: Tuple[str, ...] = tuple(dict.fromkeys(SKILL_ALIAS_TO_CANONICAL.values()))


def normalize_skill_name(raw_skill: str) -> str:
    """Returns canonical display skill name if known, otherwise cleaned original string."""
    cleaned = (raw_skill or "").strip()
    if not cleaned:
        return ""
    key = cleaned.lower()
    if key in SKILL_ALIAS_TO_CANONICAL:
        return SKILL_ALIAS_TO_CANONICAL[key]
    stripped = key.strip(" .-_")
    if stripped in SKILL_ALIAS_TO_CANONICAL:
        return SKILL_ALIAS_TO_CANONICAL[stripped]
    return cleaned


@functools.lru_cache(maxsize=4096)
def canonical_skill_key(raw_skill: str) -> str:
    """Returns lowercase canonical comparison key for matching/deduplication."""
    return normalize_skill_name(raw_skill).lower()


def normalize_skill_list(skills: Optional[Sequence[str]]) -> List[str]:
    """Normalizes and deduplicates a list of skills preserving order."""
    if not skills:
        return []
    seen: Set[str] = set()
    out: List[str] = []
    for s in skills:
        norm = normalize_skill_name(str(s))
        if norm and norm.lower() not in seen:
            seen.add(norm.lower())
            out.append(norm)
    return out


def extract_skills_from_text(text: str) -> List[str]:
    """
    Extracts normalized canonical technical skills from text in a single regex pass,
    safely handling symbol-containing skills (`C++`, `C#`, `.NET`, `CI/CD`).
    """
    if not text:
        return []
    found: List[str] = []
    seen: Set[str] = set()
    for match in _COMBINED_SKILL_RE.finditer(text):
        canonical = SKILL_ALIAS_TO_CANONICAL.get(match.group(1).lower())
        if canonical:
            key = canonical.lower()
            if key not in seen:
                seen.add(key)
                found.append(canonical)
    # Match standalone `Go` / `Golang` safely with capitalized `Go` or `Golang`
    if _GO_CASE_RE.search(text) and "go" not in seen:
        seen.add("go")
        found.append("Go")
    return found


# ---------------------------------------------------------------------------
# 2. Job Function & Industry Taxonomy
# ---------------------------------------------------------------------------

FUNCTION_CATALOG: Dict[str, str] = {
    "AI_ML": "AI & Machine Learning",
    "AI_RESEARCH": "AI Research",
    "APPLIED_ML": "Applied ML",
    "NLP_LLM": "NLP & LLMs",
    "DATA_SCIENCE": "Data Science",
    "DATA_ENGINEERING": "Data Engineering",
    "DATA_ANALYTICS": "Data Analytics",
    "BACKEND": "Backend Engineering",
    "FRONTEND": "Frontend Engineering",
    "FULL_STACK": "Full-Stack Engineering",
    "SOFTWARE_ENGINEERING": "Software Engineering",
    "CLOUD_DEVOPS": "Cloud & DevOps",
    "COMPUTER_VISION": "Computer Vision",
    "CYBERSECURITY": "Cybersecurity",
    "PRODUCT": "Product Management",
    "MOBILE": "Mobile Engineering",
}

INDUSTRY_CATALOG: Dict[str, str] = {
    "AI_ML": "AI & Machine Learning",
    "DATA_ANALYTICS": "Data & Analytics",
    "SOFTWARE_CLOUD": "Software & Cloud",
    "FINTECH": "Fintech",
    "CYBERSECURITY": "Cybersecurity",
    "ECOMMERCE": "E-commerce & Consumer",
    "HEALTHCARE_TECH": "Healthcare & Biotech",
    "ENTERPRISE_SAAS": "Enterprise SaaS",
}

# Rules ordered specifically; matching on title+department triggers multi-label classification
_FUNCTION_TITLE_RULES: Tuple[Tuple[Tuple[str, ...], Tuple[str, ...]], ...] = (
    # AI Research & Applied ML & NLP/LLMs & CV
    (("ai research", "ml research", "research scientist", "research intern", "machine learning research"), ("AI_RESEARCH", "AI_ML")),
    (("generative ai", "genai", "gen ai", "llm", "large language model", "nlp", "natural language", "agentic ai", "rag"), ("NLP_LLM", "AI_ML")),
    (("applied ml", "applied machine learning", "applied ai"), ("APPLIED_ML", "AI_ML")),
    (("computer vision", "vision engineer", "perception", "opencv", "multimodal"), ("COMPUTER_VISION", "AI_ML")),
    (("ai engineer", "ai/ml", "machine learning", "ml engineer", "mlops", "deep learning", "ai intern", "ml intern"), ("AI_ML",)),
    # Data roles
    (("data scientist", "data science"), ("DATA_SCIENCE",)),
    (("data engineer", "etl", "analytics engineer", "big data"), ("DATA_ENGINEERING",)),
    (("data analyst", "data analytics", "business intelligence", "bi analyst", "bi developer"), ("DATA_ANALYTICS",)),
    # Engineering & Security & Cloud & Product
    (("cybersecurity", "security engineer", "appsec", "infosec", "red team", "soc analyst", "cloud security"), ("CYBERSECURITY",)),
    (("devops", "sre", "site reliability", "cloud engineer", "infrastructure", "platform engineer", "kubernetes"), ("CLOUD_DEVOPS",)),
    (("full-stack", "full stack", "fullstack"), ("FULL_STACK", "SOFTWARE_ENGINEERING")),
    (("backend", "back-end", "api engineer", "distributed systems"), ("BACKEND", "SOFTWARE_ENGINEERING")),
    (("frontend", "front-end", "ui engineer", "react developer", "web developer"), ("FRONTEND", "SOFTWARE_ENGINEERING")),
    (("ios", "android", "mobile", "flutter", "react native"), ("MOBILE", "SOFTWARE_ENGINEERING")),
    (("product manager", "technical product", "product owner", "associate product"), ("PRODUCT",)),
    (("software engineer", "software developer", "sde", "swe", "developer", "programmer", "member of technical staff"), ("SOFTWARE_ENGINEERING",)),
)


@functools.lru_cache(maxsize=512)
def _phrase_pattern(phrase: str) -> re.Pattern:
    return re.compile(r"(?<![a-z0-9_])" + re.escape(phrase.lower()) + r"(?![a-z0-9_])")


def _match_phrase(text_lower: str, phrase: str) -> bool:
    return _phrase_pattern(phrase).search(text_lower) is not None


def classify_job_functions(
    title: str,
    department: Optional[str] = None,
    skills: Optional[Sequence[str]] = None,
    description: Optional[str] = None,
) -> List[str]:
    """
    Classifies a job posting into 1 or more canonical `FUNCTION_CATALOG` IDs.
    Prioritizes job title and department to prevent footer/company boilerplate
    from polluting classification.
    """
    title_l = (title or "").lower()
    dept_l = (department or "").lower()
    primary_text = f"{title_l} {dept_l}".strip()

    matched_ids: List[str] = []
    for keywords, fn_ids in _FUNCTION_TITLE_RULES:
        if any(_match_phrase(primary_text, kw) for kw in keywords):
            for fid in fn_ids:
                if fid not in matched_ids:
                    matched_ids.append(fid)

    # Secondary skill-based reinforcement for generic engineering titles (e.g. "Engineering Intern")
    if not matched_ids or matched_ids == ["SOFTWARE_ENGINEERING"]:
        skill_set = {canonical_skill_key(s) for s in (skills or [])}
        if skill_set & {"large language models", "generative ai", "langchain", "langgraph", "rag", "nlp"}:
            for fid in ("NLP_LLM", "AI_ML"):
                if fid not in matched_ids:
                    matched_ids.append(fid)
        elif skill_set & {"pytorch", "tensorflow", "scikit-learn", "machine learning", "deep learning"}:
            if "AI_ML" not in matched_ids:
                matched_ids.append("AI_ML")
        if skill_set & {"pyspark", "apache spark", "airflow", "dbt", "snowflake", "databricks"}:
            if "DATA_ENGINEERING" not in matched_ids:
                matched_ids.append("DATA_ENGINEERING")
        if not matched_ids and description:
            desc_head = description[:400].lower()
            for keywords, fn_ids in _FUNCTION_TITLE_RULES:
                if any(_match_phrase(desc_head, kw) for kw in keywords):
                    for fid in fn_ids:
                        if fid not in matched_ids:
                            matched_ids.append(fid)
                    break

    return matched_ids


def classify_job_industries(
    title: str,
    company_name: Optional[str] = None,
    department: Optional[str] = None,
    description: Optional[str] = None,
    functions: Optional[Sequence[str]] = None,
) -> List[str]:
    """Classifies a posting into canonical `INDUSTRY_CATALOG` IDs."""
    fns = set(functions or ())
    combined = f"{title or ''} {company_name or ''} {department or ''} {(description or '')[:800]}".lower()
    out: List[str] = []

    if fns & {"AI_ML", "AI_RESEARCH", "APPLIED_ML", "NLP_LLM", "COMPUTER_VISION"}:
        out.append("AI_ML")
    if fns & {"DATA_SCIENCE", "DATA_ENGINEERING", "DATA_ANALYTICS"}:
        out.append("DATA_ANALYTICS")
    if fns & {"CYBERSECURITY"} or any(_match_phrase(combined, k) for k in ("cybersecurity", "zero trust", "threat detection")):
        out.append("CYBERSECURITY")
    if any(_match_phrase(combined, k) for k in ("fintech", "payments", "banking", "lending", "credit", "stripe", "razorpay", "paypal")):
        out.append("FINTECH")
    if any(_match_phrase(combined, k) for k in ("ecommerce", "e-commerce", "marketplace", "retail", "meesho", "swiggy", "zomato")):
        out.append("ECOMMERCE")
    if any(_match_phrase(combined, k) for k in ("healthcare", "biotech", "clinical", "medical", "genomics")):
        out.append("HEALTHCARE_TECH")
    if fns & {"SOFTWARE_ENGINEERING", "BACKEND", "FRONTEND", "FULL_STACK", "CLOUD_DEVOPS", "MOBILE"} or not out:
        out.append("SOFTWARE_CLOUD")

    return list(dict.fromkeys(out))


# ---------------------------------------------------------------------------
# 3. Country, State & City Normalization
# ---------------------------------------------------------------------------

COUNTRY_ALIASES: Dict[str, str] = {
    "in": "India",
    "ind": "India",
    "india": "India",
    "us": "United States",
    "usa": "United States",
    "u.s.": "United States",
    "united states": "United States",
    "united states of america": "United States",
    "uk": "United Kingdom",
    "gb": "United Kingdom",
    "gbr": "United Kingdom",
    "united kingdom": "United Kingdom",
    "england": "United Kingdom",
    "de": "Germany",
    "deu": "Germany",
    "germany": "Germany",
    "deutschland": "Germany",
    "fr": "France",
    "fra": "France",
    "france": "France",
    "cn": "China",
    "chn": "China",
    "china": "China",
    "vn": "Vietnam",
    "vnm": "Vietnam",
    "vietnam": "Vietnam",
    "au": "Australia",
    "aus": "Australia",
    "australia": "Australia",
    "ca": "Canada",
    "can": "Canada",
    "canada": "Canada",
    "sg": "Singapore",
    "sgp": "Singapore",
    "singapore": "Singapore",
    "nl": "Netherlands",
    "netherlands": "Netherlands",
    "es": "Spain",
    "spain": "Spain",
    "pl": "Poland",
    "poland": "Poland",
    "jp": "Japan",
    "japan": "Japan",
    "br": "Brazil",
    "brazil": "Brazil",
    "ie": "Ireland",
    "ireland": "Ireland",
    "se": "Sweden",
    "sweden": "Sweden",
    "ch": "Switzerland",
    "switzerland": "Switzerland",
    "hu": "Hungary",
    "hungary": "Hungary",
    "ro": "Romania",
    "romania": "Romania",
    "mx": "Mexico",
    "mexico": "Mexico",
    "pt": "Portugal",
    "portugal": "Portugal",
    "it": "Italy",
    "italy": "Italy",
    "kr": "South Korea",
    "south korea": "South Korea",
    "ae": "United Arab Emirates",
    "uae": "United Arab Emirates",
    "global": "Global",
    "worldwide": "Global",
    "anywhere": "Global",
}

_INDIA_CITY_TO_STATE: Dict[str, Tuple[str, str]] = {
    "bengaluru": ("Bengaluru", "Karnataka"),
    "bangalore": ("Bengaluru", "Karnataka"),
    "pune": ("Pune", "Maharashtra"),
    "mumbai": ("Mumbai", "Maharashtra"),
    "navi mumbai": ("Navi Mumbai", "Maharashtra"),
    "nagpur": ("Nagpur", "Maharashtra"),
    "hyderabad": ("Hyderabad", "Telangana"),
    "chennai": ("Chennai", "Tamil Nadu"),
    "delhi": ("Delhi", "Delhi"),
    "new delhi": ("New Delhi", "Delhi"),
    "noida": ("Noida", "Uttar Pradesh"),
    "gurgaon": ("Gurugram", "Haryana"),
    "gurugram": ("Gurugram", "Haryana"),
    "kolkata": ("Kolkata", "West Bengal"),
    "ahmedabad": ("Ahmedabad", "Gujarat"),
    "jaipur": ("Jaipur", "Rajasthan"),
    "kochi": ("Kochi", "Kerala"),
    "indore": ("Indore", "Madhya Pradesh"),
}

_US_STATE_ABBREV: Dict[str, str] = {
    "ca": "California",
    "ny": "New York",
    "tx": "Texas",
    "wa": "Washington",
    "ma": "Massachusetts",
    "il": "Illinois",
    "co": "Colorado",
    "ga": "Georgia",
    "nc": "North Carolina",
    "va": "Virginia",
    "fl": "Florida",
    "pa": "Pennsylvania",
    "nj": "New Jersey",
    "az": "Arizona",
    "or": "Oregon",
    "ut": "Utah",
}

_CITY_TO_COUNTRY: Dict[str, str] = {
    "london": "United Kingdom",
    "manchester": "United Kingdom",
    "berlin": "Germany",
    "munich": "Germany",
    "münchen": "Germany",
    "stuttgart": "Germany",
    "frankfurt": "Germany",
    "hamburg": "Germany",
    "paris": "France",
    "amsterdam": "Netherlands",
    "toronto": "Canada",
    "vancouver": "Canada",
    "montreal": "Canada",
    "singapore": "Singapore",
    "sydney": "Australia",
    "melbourne": "Australia",
    "tokyo": "Japan",
    "dublin": "Ireland",
    "san francisco": "United States",
    "new york": "United States",
    "seattle": "United States",
    "austin": "United States",
    "boston": "United States",
    "chicago": "United States",
}


def normalize_country_name(raw_country: Optional[str]) -> str:
    """Normalizes ISO-2/3 codes and common variants into canonical country names."""
    if not raw_country:
        return "Global"
    cleaned = raw_country.strip()
    key = cleaned.lower()
    if key in COUNTRY_ALIASES:
        return COUNTRY_ALIASES[key]
    return cleaned


def normalize_location_fields(
    location: Optional[str],
    raw_country: Optional[str] = None,
    existing_city: Optional[str] = None,
) -> Tuple[str, Optional[str], Optional[str]]:
    """
    Normalizes `(country, state, city)` from a location string and optional country hint.
    """
    loc = (location or "").strip()
    loc_lower = loc.lower()

    city: Optional[str] = existing_city.strip() if existing_city and existing_city.strip() else None
    state: Optional[str] = None
    country = normalize_country_name(raw_country)

    # 1. Check Indian cities first
    for c_needle, (c_norm, st_norm) in _INDIA_CITY_TO_STATE.items():
        if _match_phrase(loc_lower, c_needle):
            country = "India"
            city = c_norm
            state = st_norm
            break

    # 2. Check explicit country mentions in location string
    if country in ("Global", "", None) or raw_country in ("Global", None, ""):
        for alias, canon in COUNTRY_ALIASES.items():
            if len(alias) >= 3 and _match_phrase(loc_lower, alias):
                country = canon
                break

    # 3. Check US state suffixes like "San Francisco, CA" or "Austin, TX, USA"
    if not state:
        parts = [p.strip() for p in re.split(r"[,;/|]+", loc) if p.strip()]
        for part in parts:
            pl = part.lower()
            if pl in _US_STATE_ABBREV:
                state = _US_STATE_ABBREV[pl]
                if country == "Global":
                    country = "United States"
            elif pl in COUNTRY_ALIASES and country == "Global":
                country = COUNTRY_ALIASES[pl]

    # 4. Check well-known non-India cities
    if country == "Global":
        for c_needle, c_country in _CITY_TO_COUNTRY.items():
            if _match_phrase(loc_lower, c_needle):
                country = c_country
                if not city:
                    city = c_needle.title()
                break

    if not city and "," in loc:
        first_part = loc.split(",")[0].strip()
        if first_part and first_part.lower() not in ("remote", "global", "hybrid", "anywhere"):
            city = first_part[:128]

    return country or "Global", state, city


# ---------------------------------------------------------------------------
# 4. Optional Structured Posting Metadata Extraction (Zero Fabrication)
# ---------------------------------------------------------------------------

_DURATION_RE = re.compile(r"\b(\d{1,2})\s*(?:-|to)?\s*(?:(\d{1,2})\s*)?(months?|mos|weeks?)\b", re.IGNORECASE)
_GRAD_BATCH_RE = re.compile(
    r"\b(?:class of|graduat(?:ing|ion|es?)|batch(?:\s+of)?)\s*(202[5-9](?:\s*[/\-&,]\s*202[5-9])?)\b"
    r"|\b(202[6-9])\s*(?:grad|graduates|batch|passout)\b",
    re.IGNORECASE,
)


def extract_posting_metadata(title: str, description: str) -> Dict[str, Any]:
    """
    Extracts structured optional metadata (`internship_duration`, `is_paid`,
    `degree_requirements`, `graduation_batch`, `visa_sponsorship`) ONLY when
    explicitly supported by posting text. Unknown attributes stay `None` / `[]`.
    """
    title_l = (title or "").lower()
    desc = description or ""
    desc_l = desc.lower()
    combined_l = f"{title_l}\n{desc_l}"

    # 1. Internship duration
    internship_duration: Optional[str] = None
    if _match_phrase(title_l, "intern") or _match_phrase(title_l, "internship") or _match_phrase(title_l, "co-op"):
        m_dur = _DURATION_RE.search(combined_l[:2000])
        if m_dur:
            n1, n2, unit = m_dur.group(1), m_dur.group(2), m_dur.group(3).lower()
            unit_norm = "months" if unit.startswith("mo") else "weeks"
            internship_duration = f"{n1}-{n2} {unit_norm}" if n2 else f"{n1} {unit_norm}"

    # 2. Paid / Unpaid (only when explicitly mentioned or salary exists)
    is_paid: Optional[bool] = None
    if re.search(r"\b(unpaid|voluntary|no stipend|without stipend)\b", combined_l):
        is_paid = False
    elif re.search(r"\b(paid internship|paid role|stipend|competitive compensation|competitive salary)\b", combined_l):
        is_paid = True

    # 3. Degree requirements
    degrees: List[str] = []
    if re.search(r"\b(b\.?tech|b\.?e\.?|b\.?s\.?|bachelor'?s|undergraduate)\b", combined_l):
        degrees.append("Bachelors")
    if re.search(r"\b(m\.?tech|m\.?s\.?|master'?s|mba|postgraduate)\b", combined_l):
        degrees.append("Masters")
    if re.search(r"\b(ph\.?d\.?|doctorate)\b", combined_l):
        degrees.append("PhD")

    # 4. Graduation batch
    graduation_batch: Optional[str] = None
    m_grad = _GRAD_BATCH_RE.search(combined_l[:2500])
    if m_grad:
        graduation_batch = (m_grad.group(1) or m_grad.group(2) or "").strip() or None

    # 5. Visa sponsorship
    visa_sponsorship: Optional[bool] = None
    if re.search(
        r"\b(does not sponsor|do not sponsor|no visa sponsorship|unable to sponsor|without visa sponsorship|will not sponsor|not eligible for sponsorship)\b",
        combined_l,
    ):
        visa_sponsorship = False
    elif re.search(
        r"\b(visa sponsorship available|sponsorship available|we sponsor visas|will sponsor|h-?1b sponsorship provided)\b",
        combined_l,
    ):
        visa_sponsorship = True

    return {
        "internship_duration": internship_duration,
        "is_paid": is_paid,
        "degree_requirements": degrees,
        "graduation_batch": graduation_batch,
        "visa_sponsorship": visa_sponsorship,
    }
