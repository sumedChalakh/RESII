"""
Golden-fixture regression tests for versioned domain policy modules:
- api/policy/ats.py (ATSRubricPolicy, PublicChecksPolicy)
- api/policy/matching.py (JobMatchPolicy, HeuristicAIMatchPolicy)
- api/policy/layout.py (PDFLayoutPolicy, DOCXLayoutPolicy + DB template lookup)
"""

import io
import fitz
import docx
from fastapi.testclient import TestClient

from api.main import app
from api.layout_engine import calculate_layout_budget, compute_ats_detailed_analysis
from api.policy.ats import ATSRubricPolicy, DEFAULT_ATS_POLICY, DEFAULT_PUBLIC_CHECKS_POLICY
from api.policy.matching import JobMatchPolicy, HeuristicAIMatchPolicy
from api.policy.layout import PDFLayoutPolicy, DOCXLayoutPolicy
from api.jobs_engine.service import job_discovery_service
from api.models import JobListingModel
from api.ai.schemas import CandidateEvidenceLedger, CandidateClaim, JobDescriptionAnalysis
from api.ai.matcher import evaluate_match_heuristically
from api.pdf_engine import generate_pdf
from api.docx_engine import generate_docx

client = TestClient(app)

GOLDEN_DOCUMENT = {
    "header": {
        "name": "Jordan Lee",
        "title": "Senior Backend Engineer",
        "email": "jordan@example.com",
        "phone": "+1-555-0100",
        "location": "San Francisco, CA",
        "links": ["https://github.com/jordan", "https://linkedin.com/in/jordan"],
    },
    "sections": [
        {
            "title": "Experience",
            "type": "experience",
            "blocks": [
                {
                    "role": "Senior Backend Engineer",
                    "company": "ScaleSystems",
                    "period": "2022 - Present",
                    "lines": [
                        {"text": "Architected FastAPI microservices cutting P99 API latency by 42% across 120K daily users."},
                        {"text": "Automated Kubernetes deployment pipelines and PostgreSQL read replicas reducing downtime by 65%."},
                    ],
                },
                {
                    "role": "Software Engineer",
                    "company": "DataFlow Inc",
                    "period": "2019 - 2022",
                    "lines": [
                        {"text": "Engineered Redis caching layers and Python batch workers processing 3M events daily."},
                    ],
                },
            ],
        },
        {
            "title": "Skills",
            "type": "skills",
            "blocks": [
                {"role": "Technical Stack", "lines": [{"text": "Languages: Python, TypeScript, Go, SQL | Infra: Docker, Kubernetes, PostgreSQL, Redis, FastAPI"}]}
            ],
        },
        {
            "title": "Education",
            "type": "education",
            "blocks": [
                {"role": "B.S. Computer Science", "company": "UC Berkeley", "period": "2019", "lines": []}
            ],
        },
        {
            "title": "Projects",
            "type": "projects",
            "blocks": [
                {"role": "Distributed Queue", "lines": [{"text": "Built lightweight Redis stream worker in Go."}]}
            ],
        },
    ],
}


def test_ats_rubric_golden_fixture_and_override():
    budget = calculate_layout_budget(GOLDEN_DOCUMENT)
    assert budget["page_count"] == 1
    assert budget["tightened"] is False

    res_default = compute_ats_detailed_analysis(GOLDEN_DOCUMENT, policy=DEFAULT_ATS_POLICY)
    assert 70 <= res_default["ats_score"] <= 98
    assert res_default["format_score"] == 98

    # Switching policy weights changes score predictably without altering engine code
    alt_policy = ATSRubricPolicy(writing_weight=0.0, format_weight=1.0)
    res_alt = compute_ats_detailed_analysis(GOLDEN_DOCUMENT, policy=alt_policy)
    assert res_alt["ats_score"] == res_alt["format_score"]


def test_job_match_policy_golden_fixtures():
    aligned_job = JobListingModel(
        id="job_gold_1",
        job_title="Senior Backend Software Engineer",
        company_name="Acme Cloud",
        location="San Francisco, CA",
        country="us",
        workplace_type="remote",
        experience_level="senior",
        required_skills=["Python", "FastAPI", "Postgres", "K8s"],
        preferred_skills=["Docker", "Go"],
        description="Build scalable Python and FastAPI microservices on Kubernetes and PostgreSQL.",
    )
    sales_job = JobListingModel(
        id="job_gold_2",
        job_title="Enterprise Account Executive",
        company_name="Acme Sales",
        location="New York, NY",
        country="us",
        workplace_type="onsite",
        experience_level="mid",
        required_skills=["Salesforce", "Cold Calling", "Quota Attainment"],
        preferred_skills=["HubSpot"],
        description="Own enterprise B2B SaaS outbound sales cycle and annual quota attainment.",
    )

    aligned_res = job_discovery_service.calculate_resume_job_match(GOLDEN_DOCUMENT, aligned_job)
    sales_res = job_discovery_service.calculate_resume_job_match(GOLDEN_DOCUMENT, sales_job)

    assert aligned_res["match_percentage"] >= 80
    assert aligned_res["match_strength"] == "Strong Match"
    assert aligned_res["role_compatibility"]["status"] == "aligned"

    assert sales_res["role_compatibility"]["status"] == "unrelated"
    assert sales_res["match_percentage"] <= 35

    custom_policy = JobMatchPolicy(unrelated_role_cap=20)
    capped = job_discovery_service.calculate_resume_job_match(GOLDEN_DOCUMENT, sales_job, policy=custom_policy)
    assert capped["match_percentage"] <= 20


def test_ai_heuristic_matcher_policy_golden():
    ledger = CandidateEvidenceLedger(
        user_id="usr_test",
        candidate_name="Jordan Lee",
        candidate_title="Senior Backend Engineer",
        skills=["Python", "FastAPI", "PostgreSQL", "Docker"],
        claims=[
            CandidateClaim(
                id="c1",
                text="Architected Python FastAPI APIs.",
                claim_type="experience",
                provenance="resume_source",
                source_entity="ScaleSystems",
            ),
            CandidateClaim(
                id="c2",
                text="Managed PostgreSQL and Docker deployments.",
                claim_type="experience",
                provenance="resume_source",
                source_entity="DataFlow Inc",
            ),
        ],
    )
    analysis = JobDescriptionAnalysis(
        job_title="Senior Backend Engineer",
        seniority="Senior",
        required_skills=["Python", "FastAPI", "Kubernetes"],
        preferred_skills=["Docker"],
        technology_stack=["Python", "FastAPI", "PostgreSQL"],
    )

    report = evaluate_match_heuristically(ledger, analysis)
    assert 20 <= report.overall_score <= 98
    assert report.confidence == 0.92
    assert "Kubernetes" in report.skill_gaps

    strict_policy = HeuristicAIMatchPolicy(confidence=0.80)
    alt = evaluate_match_heuristically(ledger, analysis, policy=strict_policy)
    assert alt.confidence == 0.80


def test_pdf_and_docx_layout_policy_and_db_templates():
    pdf_bytes = generate_pdf(GOLDEN_DOCUMENT, template_id="modern_tech")
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    assert len(doc) >= 1
    rect = doc[0].rect
    assert round(rect.width, 2) == 595.28
    assert round(rect.height, 2) == 841.89
    assert doc.metadata.get("creator") == PDFLayoutPolicy().creator_label
    doc.close()

    docx_bytes = generate_docx(GOLDEN_DOCUMENT, template_id="minimal_mono")
    d = docx.Document(io.BytesIO(docx_bytes))
    assert round(d.sections[0].left_margin.mm) == 15
    assert "JORDAN LEE" in d.paragraphs[0].text.upper()


def test_public_checks_config_uses_policy():
    resp = client.get("/public/checks/config")
    assert resp.status_code == 200
    body = resp.json()
    assert body["scoring_model_version"] == DEFAULT_PUBLIC_CHECKS_POLICY.scoring_model_version
    assert body["allowed_extensions"] == list(DEFAULT_PUBLIC_CHECKS_POLICY.allowed_extensions)
