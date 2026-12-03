from fastapi import APIRouter, Response, Request, HTTPException, status
import uuid
from api.config import settings
from api.rate_limiter import check_rate_limit
from api.db import SessionLocal
from api.models import PublicCheckModel
from api.policy.ats import DEFAULT_PUBLIC_CHECKS_POLICY, PublicChecksPolicy

router = APIRouter(prefix="/public", tags=["public"])

# Store anonymous checks
public_checks_db = {}

@router.post("/visits/arrival", status_code=status.HTTP_204_NO_CONTENT)
def visit_arrival():
    """Telemetry arrival beacon matching Rezifi's 204 response."""
    return Response(status_code=status.HTTP_204_NO_CONTENT)

@router.get("/checks/config")
def checks_config(policy: PublicChecksPolicy = DEFAULT_PUBLIC_CHECKS_POLICY):
    max_mb = settings.uploads.MAX_UPLOAD_SIZE_BYTES / (1024 * 1024)
    return {
        "max_file_size_mb": int(max_mb) if max_mb.is_integer() else round(max_mb, 2),
        "allowed_extensions": list(policy.allowed_extensions),
        "supported_features": list(policy.supported_features),
        "scoring_model_version": policy.scoring_model_version,
    }

@router.post("/checks")
def create_check(request: Request, payload: dict = None):
    policy = DEFAULT_PUBLIC_CHECKS_POLICY
    limit, window_seconds = settings.rate_limits.get_pair("RATE_LIMIT_PUBLIC_CHECKS")
    check_rate_limit(request, "public_checks", limit=limit, window_seconds=window_seconds)

    from datetime import datetime, timezone
    from api.llm_service import llm_service
    from api.ingestion import parse_text_into_document_tree
    from api.layout_engine import compute_ats_detailed_analysis

    check_id = f"chk_{uuid.uuid4().hex[:10]}"
    req_data = payload or {}
    filename = req_data.get("filename", "Uploaded_Resume.pdf")
    raw_text = (req_data.get("text") or req_data.get("content") or "").strip()

    if raw_text:
        doc_tree = parse_text_into_document_tree(raw_text, filename)
        analysis = compute_ats_detailed_analysis(doc_tree)
        score_data = llm_service.score_ats_document(raw_text)
        ats_score = analysis["ats_score"]
        writing_score = analysis["writing_score"]
        format_score = analysis["format_score"]
        skills_found = llm_service.extract_semantic_skills(raw_text)[:policy.skills_sample_limit]
        has_metrics = score_data.get("quantifiable_outcomes_found", False)
        verb_count = score_data.get("action_verb_count", 0)

        keyword_score = min(100, int(round((len(skills_found) / float(policy.skills_sample_limit)) * 100)))
        findings = [
            {
                "category": "Writing & Impact",
                "score": writing_score,
                "status": "good" if writing_score >= policy.writing_good_threshold else "warning",
                "message": (
                    f"Detected {verb_count} strong action verb(s) with quantifiable outcomes."
                    if has_metrics
                    else f"Detected {verb_count} action verb(s); add measurable business outcomes."
                ),
            },
            {
                "category": "Keyword Density",
                "score": keyword_score,
                "status": "good" if len(skills_found) >= policy.keyword_good_min_count else "warning",
                "message": f"Core skills identified: {', '.join(skills_found)}." if skills_found else "Few technical keywords detected.",
            },
            {
                "category": "Formatting & Structure",
                "score": format_score,
                "status": "pass" if format_score >= policy.format_pass_threshold else "warning",
                "message": "Structured contact details and sections parsed cleanly." if format_score >= policy.format_pass_threshold else "Missing contact fields or standard section headings.",
            },
        ]

        rewrites = []
        for line in raw_text.splitlines()[:policy.rewrite_scan_line_limit]:
            line = line.strip().lstrip("•-* ")
            if (
                len(line) > policy.rewrite_min_line_chars
                and not line.isupper()
                and any(w in line.lower() for w in policy.weak_bullet_markers)
            ):
                rewrites.append({
                    "original": line,
                    "improved": llm_service.generate_bullet_rewrite(line),
                    "category": "Action Impact",
                })
                if len(rewrites) >= policy.rewrite_max_items:
                    break

        headline = analysis.get("recruiter_summary") or "ATS analysis computed from resume structure and text."
    else:
        ats_score = 0
        headline = "No resume text provided. Upload a file or paste resume text to generate an ATS breakdown."
        findings = []
        rewrites = []

    created_iso = datetime.now(timezone.utc).isoformat()
    check_record = {
        "id": check_id,
        "filename": filename,
        "ats_score": ats_score,
        "headline": headline,
        "findings": findings,
        "fixes_count": len([f for f in findings if f["status"] != "pass"]),
        "suggested_rewrites": rewrites,
        "created_at": created_iso,
    }

    public_checks_db[check_id] = check_record
    with SessionLocal() as db:
        try:
            db_chk = PublicCheckModel(id=check_id, data=check_record, created_at=created_iso)
            db.add(db_chk)
            db.commit()
        except Exception:
            db.rollback()
    return check_record


@router.get("/checks/{check_id}")
def get_check(check_id: str):
    with SessionLocal() as db:
        record = db.query(PublicCheckModel).filter(PublicCheckModel.id == check_id).first()
        if record:
            return record.data
    if check_id in public_checks_db:
        return public_checks_db[check_id]
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Public check not found.")

@router.post("/promotions/stop")
def stop_promotions():
    return {"status": "unsubscribed", "type": "promotions"}

@router.post("/season/stop")
def stop_season_emails():
    return {"status": "unsubscribed", "type": "season"}
