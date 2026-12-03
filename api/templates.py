from typing import Optional, Dict, Any, List
from fastapi import APIRouter, HTTPException, Depends, Response, status
from pydantic import BaseModel
from sqlalchemy.orm import Session
from api.auth import get_current_user_required, get_current_user_optional
from api.schemas import UserSession
from api.resumes import RESUMES_DB
from api.pdf_engine import generate_pdf
from api.docx_engine import generate_docx
from api.db import get_db
from api.ownership import get_owned_resume_or_404, require_owned_resume
from api.repositories.business_data import get_template_catalog, get_default_template_id

router = APIRouter(prefix="/api/v3/templates", tags=["Templates"])

class TemplateSwitchRequest(BaseModel):
    resume_id: str
    template_id: str

@router.get("/")
def list_templates(
    user: Optional[UserSession] = Depends(get_current_user_optional),
    db: Session = Depends(get_db)
):
    """Public template catalog listing available designs from DB without user-specific data."""
    templates = [
        {
            "id": t["id"],
            "name": t["name"],
            "description": t["description"],
            "category": t["category"],
            "thumbnail": t["thumbnail"],
            "accent_color": t["accent_color"],
            "font_family": t["font_family"],
            "page_budget_margin_mm": t["page_budget_margin_mm"],
            "is_ats_grade_a": t["is_ats_grade_a"],
        }
        for t in get_template_catalog(db)
    ]
    return {
        "templates": templates,
        "total": len(templates)
    }

@router.post("/switch")
def switch_template(
    req: TemplateSwitchRequest,
    user: UserSession = Depends(get_current_user_required),
    db: Session = Depends(get_db)
):
    """
    Switches the active layout template for a resume.
    Strictly verifies authenticated ownership; never falls back to arbitrary resumes.
    """
    resume = get_owned_resume_or_404(req.resume_id, user, db)

    templates = get_template_catalog(db)
    tpl = next((t for t in templates if t["id"] == req.template_id), None)
    if not tpl:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Template '{req.template_id}' not found."
        )

    resume["active_template"] = tpl["id"]
    resume["template_meta"] = {
        "template_name": tpl["name"],
        "accent_color": tpl["accent_color"],
        "font_family": tpl["font_family"],
        "margin_mm": tpl["page_budget_margin_mm"]
    }
    db.commit()

    return {
        "status": "success",
        "message": f"Successfully switched to '{tpl['name']}' without content loss.",
        "resume_id": req.resume_id,
        "template": tpl
    }

@router.get("/pdf/read/{resume_id}")
@router.post("/pdf/read")
def read_pdf_preview(
    resume_id: str = "primary",
    resume: Any = Depends(require_owned_resume),
    user: UserSession = Depends(get_current_user_required),
    db: Session = Depends(get_db)
):
    """
    Generates PDF preview payload for owned resume.
    Rejects unauthorized or cross-user access with HTTP 404.
    """
    tpl_id = resume.get("active_template") or get_default_template_id(db)
    doc_tree = resume.get("document", {})
    pdf_bytes = generate_pdf(doc_tree, template_id=tpl_id)

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"inline; filename=resii_{resume.id}.pdf"
        }
    )

@router.get("/word/read/{resume_id}")
def read_word_preview(
    resume_id: str = "primary",
    resume: Any = Depends(require_owned_resume),
    user: UserSession = Depends(get_current_user_required)
):
    """
    Generates Word export preview URL for owned resume.
    Rejects unauthorized access with HTTP 404.
    """
    return {
        "status": "ready",
        "resume_id": resume.id,
        "export_format": "docx",
        "download_url": f"/api/v3/templates/download/docx/{resume.id}"
    }

@router.get("/download/docx/{resume_id}")
def download_docx_preview(
    resume_id: str = "primary",
    resume: Any = Depends(require_owned_resume),
    user: UserSession = Depends(get_current_user_required),
    db: Session = Depends(get_db)
):
    """
    Downloads Word export preview for owned resume.
    Rejects unauthorized access with HTTP 404.
    """
    tpl_id = resume.get("active_template") or get_default_template_id(db)
    doc_tree = resume.get("document", {})
    docx_bytes = generate_docx(doc_tree, template_id=tpl_id)

    return Response(
        content=docx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f"attachment; filename=resii_{resume.id}.docx"
        }
    )
