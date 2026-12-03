"""
Versioned ATS Scoring & Layout Budget Domain Policy.

Captures the exact mathematical evaluation rules used across ingestion,
tailoring, public previews, and analytics:
- Overall ATS Score = 0.55 * writing_score + 0.45 * format_score
- Format Score (clamped 45..98) = contact_pts (max 30) + section_pts (max 70)
- Writing Score (clamped 42..97, or 50 if 0 bullets) =
    40 + 26 * verb_ratio + 26 * metric_ratio + 10 * length_ratio - 15 * weak_ratio
"""

from dataclasses import dataclass
from typing import FrozenSet, Tuple

POLICY_VERSION: str = "2026.1"

ACTION_VERBS: FrozenSet[str] = frozenset({
    "architected", "engineered", "spearheaded", "directed", "built", "developed",
    "orchestrated", "scaled", "reduced", "increased", "implemented", "designed",
    "automated", "delivered", "pioneered", "streamlined", "accelerated", "trained",
    "deployed", "benchmarked", "optimized", "formulated", "constructed", "launched",
})

WEAK_PHRASES: Tuple[str, ...] = (
    "responsible for",
    "helped with",
    "assisted in",
    "tasked with",
    "duties included",
    "worked on",
    "handled",
    "participated in",
    "served as",
    "contributed to",
)


@dataclass(frozen=True)
class ATSRubricPolicy:
    policy_version: str = POLICY_VERSION

    # Top-level blend weights
    writing_weight: float = 0.55
    format_weight: float = 0.45

    # Writing rubric parameters
    writing_base_score: int = 40
    writing_empty_bullets_score: int = 50
    writing_verb_points: int = 26
    writing_metric_points: int = 26
    writing_length_points: int = 10
    writing_weak_phrase_penalty: int = 15
    writing_min_score: int = 42
    writing_max_score: int = 97
    optimal_bullet_min_words: int = 10
    optimal_bullet_max_words: int = 30

    # Format rubric: Contact details (total 30 pts)
    contact_name_points: int = 8
    contact_email_points: int = 8
    contact_phone_points: int = 8
    contact_location_or_links_points: int = 6

    # Format rubric: Section structure completeness (total 70 pts)
    section_experience_points: int = 25
    section_education_points: int = 15
    section_skills_points: int = 15
    section_projects_or_extra_points: int = 15
    min_sections_for_extra_credit: int = 4

    format_min_score: int = 45
    format_max_score: int = 98

    # Layout pagination thresholds (lines)
    layout_clean_single_page_max_lines: int = 36
    layout_tightened_single_page_max_lines: int = 46
    layout_lines_per_page: int = 40

    # Fallback skills count & recruiter summary tone thresholds
    skills_fallback_with_section: int = 14
    skills_fallback_without_section: int = 6
    recruiter_strong_writing_min: int = 85
    recruiter_strong_metric_min: int = 3
    recruiter_baseline_writing_min: int = 70


DEFAULT_ATS_POLICY = ATSRubricPolicy()


@dataclass(frozen=True)
class PublicChecksPolicy:
    policy_version: str = POLICY_VERSION
    scoring_model_version: str = "v3.8-resii-ats"
    allowed_extensions: Tuple[str, ...] = (".pdf", ".docx", ".txt")
    supported_features: Tuple[str, ...] = (
        "ats_scoring",
        "machine_read",
        "grammar_analysis",
        "keyword_targeting",
    )
    weak_bullet_markers: Tuple[str, ...] = ("worked", "responsible", "helped", "assisted")
    skills_sample_limit: int = 6
    writing_good_threshold: int = 75
    keyword_good_min_count: int = 4
    format_pass_threshold: int = 80
    rewrite_scan_line_limit: int = 15
    rewrite_min_line_chars: int = 25
    rewrite_max_items: int = 2


DEFAULT_PUBLIC_CHECKS_POLICY = PublicChecksPolicy()
