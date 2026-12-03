"""
Golden fixture unit tests for the versioned ATS Domain Policy (api/policy/ats.py)
and its integration with api/layout_engine.py.
"""

from api.policy.ats import POLICY_VERSION, DEFAULT_ATS_POLICY, ACTION_VERBS, WEAK_PHRASES
from api.layout_engine import compute_ats_detailed_analysis, compute_ats_score, calculate_layout_budget


def test_ats_policy_invariants():
    assert POLICY_VERSION == "2026.1"
    assert DEFAULT_ATS_POLICY.policy_version == "2026.1"
    assert abs((DEFAULT_ATS_POLICY.writing_weight + DEFAULT_ATS_POLICY.format_weight) - 1.0) < 1e-9

    contact_total = (
        DEFAULT_ATS_POLICY.contact_name_points
        + DEFAULT_ATS_POLICY.contact_email_points
        + DEFAULT_ATS_POLICY.contact_phone_points
        + DEFAULT_ATS_POLICY.contact_location_or_links_points
    )
    assert contact_total == 30

    section_total = (
        DEFAULT_ATS_POLICY.section_experience_points
        + DEFAULT_ATS_POLICY.section_education_points
        + DEFAULT_ATS_POLICY.section_skills_points
        + DEFAULT_ATS_POLICY.section_projects_or_extra_points
    )
    assert section_total == 70
    assert len(ACTION_VERBS) >= 24
    assert len(WEAK_PHRASES) >= 10


def test_ats_golden_strong_resume():
    strong_doc = {
        "header": {
            "name": "Jordan Blake",
            "title": "Senior Backend Engineer",
            "email": "jordan@example.com",
            "phone": "555-0199",
            "location": "San Francisco, CA",
        },
        "sections": [
            {
                "type": "experience",
                "title": "Experience",
                "blocks": [
                    {
                        "lines": [
                            {"text": "Architected distributed billing pipeline handling 50k requests per minute with 99% reliability across regions."},
                            {"text": "Reduced PostgreSQL query p99 latency by 45% through indexing and read-replica routing improvements."},
                        ]
                    }
                ],
            },
            {"type": "education", "title": "Education", "blocks": [{"lines": [{"text": "B.S. Computer Science"}]}]},
            {"type": "skills", "title": "Skills", "blocks": [{"lines": [{"text": "Python, FastAPI, PostgreSQL, Redis"}]}]},
            {"type": "projects", "title": "Projects", "blocks": [{"lines": [{"text": "Built open source tracer scoring 25% faster startup."}]}]},
        ],
    }

    res = compute_ats_detailed_analysis(strong_doc)
    assert res["policy_version"] == "2026.1"
    assert res["format_score"] == 98
    assert res["writing_score"] == 75
    assert res["ats_score"] == 85
    assert res["ats_score"] == compute_ats_score(strong_doc)


def test_ats_golden_weak_resume():
    weak_doc = {
        "header": {"name": "Alex"},
        "sections": [
            {
                "type": "experience",
                "title": "Experience",
                "blocks": [
                    {
                        "lines": [
                            {"text": "Responsible for working on stuff"},
                            {"text": "Helped with tasks"},
                        ]
                    }
                ],
            },
        ],
    }

    res = compute_ats_detailed_analysis(weak_doc)
    assert res["policy_version"] == "2026.1"
    assert res["writing_score"] == 42
    assert res["format_score"] == 48
    assert res["ats_score"] == 45


def test_ats_golden_empty_resume():
    empty_doc = {"header": {}, "sections": []}
    res = compute_ats_detailed_analysis(empty_doc)
    assert res["policy_version"] == "2026.1"
    assert res["writing_score"] == 50
    assert res["format_score"] == 45
    assert res["ats_score"] == 48


def test_layout_budget_thresholds():
    clean_doc = {"sections": [{"blocks": [{"lines": [{"text": "x"}] * 10}]}]}  # 2 + 2 + 10 = 14 lines
    b1 = calculate_layout_budget(clean_doc)
    assert b1["page_count"] == 1
    assert b1["tightened"] is False

    tight_doc = {"sections": [{"blocks": [{"lines": [{"text": "x"}] * 36}]}]}  # 2 + 2 + 36 = 40 lines
    b2 = calculate_layout_budget(tight_doc)
    assert b2["page_count"] == 1
    assert b2["tightened"] is True

    multi_doc = {"sections": [{"blocks": [{"lines": [{"text": "x"}] * 50}]}]}  # 2 + 2 + 50 = 54 lines
    b3 = calculate_layout_budget(multi_doc)
    assert b3["page_count"] == 2
    assert b3["tightened"] is True
