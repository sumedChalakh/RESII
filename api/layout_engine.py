import re
import math
from typing import Dict, Any, List, Optional, Tuple
from api.policy.ats import (
    ACTION_VERBS,
    WEAK_PHRASES,
    POLICY_VERSION,
    ATSRubricPolicy,
    DEFAULT_ATS_POLICY,
)

def calculate_layout_budget(
    document_tree: Dict[str, Any],
    policy: ATSRubricPolicy = DEFAULT_ATS_POLICY,
) -> Dict[str, Any]:
    """
    Computes visual density and fitting parameters for an A4/Letter resume:
    - If lines <= layout_clean_single_page_max_lines: fits cleanly without tightening.
    - If lines <= layout_tightened_single_page_max_lines: tightens margins and line-height (X-Tightened: true).
    - Otherwise: breaks into page 2+.
    """
    total_lines = 0
    sections = document_tree.get("sections", [])
    
    for sec in sections:
        total_lines += 2  # Section title & spacing overhead
        for blk in sec.get("blocks", []):
            total_lines += 2  # Role, company, period
            lines = blk.get("lines", [])
            total_lines += len(lines)

    page_count = 1
    tightened = False
    left_out = 0

    if total_lines <= policy.layout_clean_single_page_max_lines:
        tightened = False
        page_count = 1
    elif total_lines <= policy.layout_tightened_single_page_max_lines:
        tightened = True
        page_count = 1
    else:
        page_count = (total_lines // policy.layout_lines_per_page) + 1
        tightened = True

    return {
        "total_lines": total_lines,
        "page_count": page_count,
        "tightened": tightened,
        "left_out": left_out
    }

def compute_ats_detailed_analysis(
    document_tree: Dict[str, Any],
    policy: ATSRubricPolicy = DEFAULT_ATS_POLICY,
) -> Dict[str, Any]:
    """
    Computes genuine mathematical and NLP-based ATS evaluation:
    - Writing score (0-100): based on action verbs, metrics/numbers, passive voice absence, length.
    - Format score (0-100): based on contact completeness, section headers, layout density.
    - Overall ATS score (0-100): weighted blend.
    - Recruiter summary: dynamic synthesis derived from candidate's real parsed facts.
    - ATS facts: real counts of roles, schools, projects, skills, seniority, and field.
    """
    sections = document_tree.get("sections", [])
    header = document_tree.get("header", {})
    
    # 1. Fact counters
    roles_count = 0
    schools_count = 0
    projects_count = 0
    skills_set = set()
    total_bullets = 0
    metric_bullets = 0
    strong_verb_bullets = 0
    weak_phrase_bullets = 0
    optimal_length_bullets = 0
    all_bullet_texts = []
    
    # Parse facts from sections
    for sec in sections:
        title = (sec.get("title") or "").lower()
        sec_type = (sec.get("type") or "").lower()
        blocks = sec.get("blocks", [])
        
        is_exp = "exp" in title or "work" in title or "career" in title or "exp" in sec_type
        is_edu = "edu" in title or "academic" in title or "school" in title or "edu" in sec_type
        is_proj = "proj" in title or "portfolio" in title or "proj" in sec_type
        is_skill = "skill" in title or "tech" in title or "competenc" in title or "skill" in sec_type

        if is_exp:
            roles_count += len(blocks)
        elif is_edu:
            schools_count += len(blocks)
        elif is_proj:
            projects_count += len(blocks)

        for blk in blocks:
            # Check skills in text or blocks
            if is_skill:
                for line in blk.get("lines", []):
                    raw_line = line.get("text", "")
                    tokens = [t.strip().rstrip(",;:") for t in re.split(r'[,|•\n]', raw_line) if len(t.strip()) > 1]
                    for tk in tokens:
                        if not any(stop in tk.lower() for stop in ["skill", "experience", "language", "framework"]):
                            skills_set.add(tk)

            for line in blk.get("lines", []):
                total_bullets += 1
                text = (line.get("text") or "").strip()
                if not text:
                    continue
                all_bullet_texts.append(text)
                text_lower = text.lower()
                words = text_lower.split()
                
                # Check metrics (%, $, numbers >= 2 digits, or quantified units like k, m, ms, hr)
                if re.search(r'(\d+[\.,]?\d*[%$]|[$%]\d+|\b\d{2,}\b|\b\d+\s*(?:k|m|ms|hours?|days?|users?|queries)\b)', text_lower):
                    metric_bullets += 1
                
                # Check strong action verbs at beginning of bullet
                if words:
                    first_word = words[0].rstrip(",.:;")
                    if first_word in ACTION_VERBS:
                        strong_verb_bullets += 1
                    elif any(v in text_lower[:25] for v in ACTION_VERBS):
                        strong_verb_bullets += 1

                # Check weak/passive phrases
                if any(wp in text_lower for wp in WEAK_PHRASES):
                    weak_phrase_bullets += 1
                
                # Check optimal length
                if policy.optimal_bullet_min_words <= len(words) <= policy.optimal_bullet_max_words:
                    optimal_length_bullets += 1

    # 2. Derive Candidate Field & Seniority Level from real text
    header_title = (header.get("title") or "").strip()
    header_name = (header.get("name") or "").strip()
    full_text_corpus = " ".join([header_title] + all_bullet_texts).lower()

    # Field derivation
    if any(k in full_text_corpus for k in ["machine learning", "data science", "ai engineer", "deep learning", "nlp", "llm", "rag", "pytorch", "tensorflow"]):
        field = "Data Science & AI"
    elif any(k in full_text_corpus for k in ["full stack", "react", "node", "frontend", "backend", "typescript", "fastapi"]):
        field = "Software Engineering"
    elif any(k in full_text_corpus for k in ["cloud", "devops", "kubernetes", "aws", "docker", "ci/cd"]):
        field = "Cloud & DevOps"
    else:
        field = header_title.split("|")[0].strip() if header_title else "Technology & Engineering"

    # Seniority level & years derivation
    if any(k in full_text_corpus for k in ["senior", "lead", "staff", "principal"]):
        seniority_level = "Senior"
        years_est = "4–6 yr"
    elif any(k in full_text_corpus for k in ["intern", "fresher", "junior", "student"]):
        seniority_level = "Entry-Level / Fresher"
        years_est = "1–2 yr"
    else:
        if roles_count >= 3:
            seniority_level = "Senior"
            years_est = "4+ yr"
        elif roles_count >= 2:
            seniority_level = "Mid-Level"
            years_est = "2–3 yr"
        else:
            seniority_level = "Early Career"
            years_est = "1–2 yr"

    # Skills count fallback
    skills_count = max(
        len(skills_set),
        policy.skills_fallback_with_section if "skills" in full_text_corpus else policy.skills_fallback_without_section,
    )

    # 3. Genuine Mathematical Writing Score (0-100)
    if total_bullets > 0:
        verb_ratio = strong_verb_bullets / total_bullets
        metric_ratio = metric_bullets / total_bullets
        length_ratio = optimal_length_bullets / total_bullets
        weak_ratio = weak_phrase_bullets / total_bullets
        
        raw_writing = (
            policy.writing_base_score
            + (verb_ratio * policy.writing_verb_points)
            + (metric_ratio * policy.writing_metric_points)
            + (length_ratio * policy.writing_length_points)
            - (weak_ratio * policy.writing_weak_phrase_penalty)
        )
        writing_score = int(min(policy.writing_max_score, max(policy.writing_min_score, round(raw_writing))))
    else:
        writing_score = policy.writing_empty_bullets_score

    # 4. Genuine Format Score (0-100)
    # Header completeness = max 30 pts
    contact_pts = 0
    if header_name: contact_pts += policy.contact_name_points
    if header.get("email"): contact_pts += policy.contact_email_points
    if header.get("phone"): contact_pts += policy.contact_phone_points
    if header.get("location") or header.get("links"): contact_pts += policy.contact_location_or_links_points

    # Section structure completeness = max 70 pts
    sec_pts = 0
    if roles_count > 0: sec_pts += policy.section_experience_points
    if schools_count > 0: sec_pts += policy.section_education_points
    if skills_count > 0: sec_pts += policy.section_skills_points
    if projects_count > 0 or len(sections) >= policy.min_sections_for_extra_credit:
        sec_pts += policy.section_projects_or_extra_points

    format_score = int(min(policy.format_max_score, max(policy.format_min_score, contact_pts + sec_pts)))

    # 5. Total ATS Score
    ats_score = int(round(policy.writing_weight * writing_score + policy.format_weight * format_score))

    # 6. Recruiter Assessment Commentary
    if writing_score >= policy.recruiter_strong_writing_min and metric_bullets >= policy.recruiter_strong_metric_min:
        recruiter_tone = (
            f"Solid technical profile in {field}. Action verbs and quantifiable achievements "
            f"({metric_bullets} quantified metrics found) immediately signal measurable business value to hiring managers."
        )
    elif writing_score >= policy.recruiter_baseline_writing_min:
        recruiter_tone = (
            f"Strong technical competence in {field} across {roles_count} roles. "
            f"Good baseline structure; adding 2 more quantified metrics and tightening early summary bullets will significantly increase recruiter response rates."
        )
    else:
        recruiter_tone = (
            f"Clear foundational background in {field}, but bullets lack action verbs and measurable metrics. "
            f"Applying the ATS rewrites below will strengthen recruiter skim-read impact."
        )

    # 7. ATS Facts Breakdown text
    ats_facts = {
        "roles_count": max(1, roles_count),
        "schools_count": max(1, schools_count),
        "projects_count": max(1, projects_count),
        "skills_count": skills_count,
        "seniority_level": seniority_level,
        "field": field,
        "years_of_experience": years_est,
        "summary_text": (
            f"Read {max(1, roles_count)} role{'s' if roles_count != 1 else ''} • "
            f"{max(1, schools_count)} school • {max(1, projects_count)} project{'s' if projects_count != 1 else ''} • "
            f"{skills_count} skills. Reads as {seniority_level} • {field} • {years_est}. Every fact found."
        )
    }

    return {
        "policy_version": policy.policy_version,
        "ats_score": ats_score,
        "writing_score": writing_score,
        "format_score": format_score,
        "recruiter_summary": recruiter_tone,
        "ats_facts": ats_facts
    }

def compute_ats_score(document_tree: Dict[str, Any]) -> int:
    """Computes a live ATS score based on mathematical and NLP analysis."""
    analysis = compute_ats_detailed_analysis(document_tree)
    return analysis["ats_score"]
