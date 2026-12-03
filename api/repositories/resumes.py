"""
Resume Repository for database-backed resume persistence.
Eliminates in-memory RESUMES_DB store and provides clean per-request queries.
"""
from typing import Optional, List, Dict, Any
from datetime import datetime, timezone
from sqlalchemy.orm import Session
from api.models import ResumeModel


def get_resume_by_id(db: Session, resume_id: str) -> Optional[ResumeModel]:
    """Retrieve resume by unique ID."""
    return db.query(ResumeModel).filter(ResumeModel.id == resume_id).first()


def get_user_primary_resume(db: Session, user_id: str) -> Optional[ResumeModel]:
    """Retrieve the primary resume for a specific user, fallback to most recently updated."""
    pri = db.query(ResumeModel).filter(
        ResumeModel.user_id == user_id,
        ResumeModel.is_primary == True
    ).order_by(ResumeModel.updated_at.desc()).first()
    if not pri:
        pri = db.query(ResumeModel).filter(
            ResumeModel.user_id == user_id
        ).order_by(ResumeModel.updated_at.desc()).first()
    return pri


def get_owned_resume(
    db: Session,
    resume_id: str,
    user_id: str,
    is_admin: bool = False
) -> Optional[ResumeModel]:
    """
    Retrieve resume ensuring ownership isolation.
    If resume_id is 'primary' or empty, resolves to user's primary resume.
    Admin may access any resume by explicit ID.
    """
    if not resume_id or resume_id == "primary":
        return get_user_primary_resume(db, user_id)

    if is_admin:
        return get_resume_by_id(db, resume_id)

    return db.query(ResumeModel).filter(
        ResumeModel.id == resume_id,
        ResumeModel.user_id == user_id
    ).first()


def list_resumes_by_user(db: Session, user_id: str) -> List[ResumeModel]:
    """List all resumes owned by a specific user ordered by updated_at desc."""
    return db.query(ResumeModel).filter(
        ResumeModel.user_id == user_id
    ).order_by(ResumeModel.updated_at.desc()).all()


def create_resume(db: Session, data: Dict[str, Any]) -> ResumeModel:
    """Create and persist a new resume record."""
    from api.repositories.business_data import get_default_template_id
    now = datetime.now(timezone.utc).isoformat()
    title = data.get("title") or data.get("name") or "Untitled Resume"
    active_template = data.get("active_template") or data.get("template") or get_default_template_id(db)
    document = data.get("document") if "document" in data else data.get("document_tree", {})

    user_id = data.get("user_id")
    if not user_id:
        raise ValueError("user_id is required to create a resume record")

    record = ResumeModel(
        id=data["id"],
        user_id=user_id,
        title=title,
        version=data.get("version", 1),
        is_primary=data.get("is_primary", False),
        ats_score=data.get("ats_score", 70),
        active_template=active_template,
        template_meta=data.get("template_meta"),
        document=document,
        target_role=data.get("target_role"),
        target_company=data.get("target_company"),
        original_format=data.get("original_format", "docx"),
        original_file_hash=data.get("original_file_hash"),
        original_page_count=data.get("original_page_count", 1),
        created_at=data.get("created_at", now),
        updated_at=data.get("updated_at", now),
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def update_resume(db: Session, resume: ResumeModel, data: Dict[str, Any]) -> ResumeModel:
    """Update fields on an existing resume record."""
    now = datetime.now(timezone.utc).isoformat()
    if "title" in data or "name" in data:
        resume.title = data.get("title") or data.get("name")
    if "active_template" in data or "template" in data:
        resume.active_template = data.get("active_template") or data.get("template")
    if "document" in data:
        resume.document = data["document"]
    elif "document_tree" in data:
        resume.document = data["document_tree"]
    if "version" in data:
        resume.version = data["version"]
    if "is_primary" in data:
        resume.is_primary = data["is_primary"]
    if "ats_score" in data:
        resume.ats_score = data["ats_score"]
    if "template_meta" in data:
        resume.template_meta = data["template_meta"]
    if "target_role" in data:
        resume.target_role = data["target_role"]
    if "target_company" in data:
        resume.target_company = data["target_company"]
    if "original_format" in data:
        resume.original_format = data["original_format"]
    if "original_file_hash" in data:
        resume.original_file_hash = data["original_file_hash"]
    if "original_page_count" in data:
        resume.original_page_count = data["original_page_count"]

    resume.updated_at = data.get("updated_at", now)
    db.commit()
    db.refresh(resume)
    return resume


def set_primary_resume(db: Session, resume_id: str, user_id: str) -> Optional[ResumeModel]:
    """Set the given resume as primary for user, demoting others."""
    now = datetime.now(timezone.utc).isoformat()
    user_resumes = db.query(ResumeModel).filter(ResumeModel.user_id == user_id).all()
    target = None
    for r in user_resumes:
        if r.id == resume_id:
            r.is_primary = True
            r.updated_at = now
            target = r
        else:
            r.is_primary = False
    if target:
        db.commit()
        db.refresh(target)
    return target


def delete_resume(db: Session, resume_id: str) -> bool:
    """Delete a resume by ID."""
    r = get_resume_by_id(db, resume_id)
    if r:
        db.delete(r)
        db.commit()
        return True
    return False
