"""
Versioned Job & Resume Matching Domain Policy.

Centralizes canonical skill aliases, domain role taxonomies, scoring weights,
thresholds, and clamps used by:
- api/jobs_engine/service.py (JobDiscoveryService.score_job_against_resume)
- api/ai/matcher.py (evaluate_match_heuristically)
"""

from dataclasses import dataclass, field
from typing import Dict, Tuple

POLICY_VERSION: str = "2026.1"

CANONICAL_SKILL_MAP: Dict[str, str] = {
    "postgres": "postgresql",
    "postgresql": "postgresql",
    "react.js": "react",
    "reactjs": "react",
    "react": "react",
    "k8s": "kubernetes",
    "kubernetes": "kubernetes",
    "golang": "go",
    "go": "go",
    "node": "node.js",
    "nodejs": "node.js",
    "node.js": "node.js",
    "ts": "typescript",
    "typescript": "typescript",
    "js": "javascript",
    "javascript": "javascript",
    "py": "python",
    "python": "python",
    "fastapi": "fastapi",
    "django": "django",
    "flask": "flask",
    "aws": "aws",
    "gcp": "gcp",
    "azure": "azure",
    "docker": "docker",
    "git": "git",
    "linux": "linux",
    "pytorch": "pytorch",
    "tensorflow": "tensorflow",
    "nextjs": "next.js",
    "next.js": "next.js",
}

ROLE_TAXONOMIES: Dict[str, Tuple[str, ...]] = {
    "software": (
        "software", "full-stack", "full stack", "fullstack", "backend", "frontend",
        "front-end", "web", "systems", "platform", "core", "api", "developer", "engineer",
    ),
    "ai_data": (
        "ai", "machine learning", "ml", "deep learning", "data scientist", "data engineer",
        "data analyst", "nlp", "computer vision", "llm", "neural", "applied ai", "codex",
    ),
    "cloud_devops": (
        "devops", "cloud", "infrastructure", "sre", "reliability", "platform engineer",
        "systems administrator", "kubernetes",
    ),
    "mobile": ("ios", "android", "mobile", "flutter", "swift", "react native"),
    "sales_business": (
        "account executive", "sales", "enterprise sales", "account director",
        "business development", "bdr", "sdr", "customer success", "sales director", "commercial",
    ),
    "product": ("product manager", "pm", "product owner", "technical product manager"),
    "management": (
        "engineering manager", "director of engineering", "vp of engineering",
        "cto", "lead engineer", "architect",
    ),
}

RELATED_TECH_DOMAINS: Tuple[str, ...] = ("software", "cloud_devops", "ai_data")
TITLE_STOPWORDS: Tuple[str, ...] = ("and", "for", "the", "with")
SENIOR_TITLE_MARKERS: Tuple[str, ...] = (
    "senior", "sr.", "staff", "principal", "lead", "architect", "head", "director",
)
JUNIOR_TITLE_MARKERS: Tuple[str, ...] = (
    "intern", "student", "trainee", "fresher", "junior", "associate",
)


@dataclass(frozen=True)
class JobMatchPolicy:
    policy_version: str = POLICY_VERSION

    # Composite dimension weights (must sum to 1.0)
    weight_role: float = 0.30
    weight_skill: float = 0.40
    weight_experience: float = 0.15
    weight_education: float = 0.05
    weight_preference: float = 0.10

    # Role scoring rules
    role_aligned_base: int = 75
    role_aligned_overlap_scale: int = 25
    role_unrelated_min: int = 5
    role_unrelated_overlap_scale: int = 30
    role_moderate_min: int = 20
    role_moderate_max: int = 70

    # Skill scoring rules
    skill_req_weight: int = 70
    skill_pref_weight: int = 15
    skill_tech_bonus_cap: int = 15
    skill_tech_bonus_per_match: int = 3
    inferred_req_skill_limit: int = 6
    inferred_pref_skill_limit: int = 4

    # Experience & education baseline scores
    exp_internship_mismatch_score: int = 45
    exp_internship_match_score: int = 95
    exp_senior_mismatch_score: int = 40
    exp_senior_match_score: int = 98
    exp_senior_partial_score: int = 75
    exp_entry_senior_score: int = 65
    exp_entry_match_score: int = 95
    exp_mid_match_score: int = 90
    exp_mid_junior_score: int = 60
    edu_default_score: int = 90

    # Location & workplace preference scores
    pref_remote_score: int = 100
    pref_location_match_score: int = 95
    pref_onsite_fallback_score: int = 65

    # Composite overrides & bounds
    aligned_full_req_floor: int = 80
    unrelated_role_cap: int = 35
    final_min_score: int = 10
    final_max_score: int = 98

    # Match strength bands
    strong_match_min: int = 80
    good_match_min: int = 65
    moderate_match_min: int = 50


DEFAULT_JOB_MATCH_POLICY = JobMatchPolicy()


@dataclass(frozen=True)
class HeuristicAIMatchPolicy:
    policy_version: str = POLICY_VERSION

    # Category weights (must sum to 1.0)
    weight_required_skills: float = 0.40
    weight_tech_stack: float = 0.25
    weight_experience: float = 0.15
    weight_seniority: float = 0.10
    weight_preferred_skills: float = 0.10

    exp_base_score: int = 60
    exp_points_per_claim: int = 3
    exp_max_score: int = 98
    seniority_base_score: int = 85
    seniority_senior_boost_score: int = 92
    seniority_senior_min_claims: int = 4

    overall_min_score: int = 20
    overall_max_score: int = 98
    confidence: float = 0.92
    quote_preview_chars: int = 180
    req_claim_limit: int = 3
    partial_claim_limit: int = 2
    pref_claim_limit: int = 2


DEFAULT_AI_MATCH_POLICY = HeuristicAIMatchPolicy()
