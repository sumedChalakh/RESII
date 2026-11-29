from typing import Optional, Any
from fastapi import HTTPException, status, Depends
from sqlalchemy.orm import Session
from api.schemas import UserSession
from api.auth import get_current_user_required
from api.models import ResumeModel
from api.db import get_db


def get_owned_resume_or_404(
    resume_id: str,
    user: Optional[UserSession],
    db: Session
) -> Any:
    """
    Unified Resume Ownership Resolution & Verification.

    Rules:
    - No authenticated user -> 401 Unauthorized.
    - resume_id == "primary" -> resolve ONLY to the CURRENT user's own primary resume (filter by user_id),
      never from a global lookup.
    - Resume not found OR owned by someone else -> 404 "Resume not found." (use 404, not 403, so IDs cannot be enumerated).
    - Admin role may access any resume by its explicit ID.
    - NO special-casing of "usr_demo_101". The demo user is a normal user and only sees its own data.
    """
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required."
        )

    if not resume_id or resume_id == "primary":
        pri = db.query(ResumeModel).filter(
            ResumeModel.user_id == user.id,
            ResumeModel.is_primary == True
        ).order_by(ResumeModel.updated_at.desc()).first()
        if not pri:
            pri = db.query(ResumeModel).filter(
                ResumeModel.user_id == user.id
            ).order_by(ResumeModel.updated_at.desc()).first()
        if not pri:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Resume not found."
            )
        resolved_id = pri.id
    else:
        resolved_id = resume_id
        if user.role == "admin":
            exists = db.query(ResumeModel).filter(ResumeModel.id == resolved_id).first()
        else:
            exists = db.query(ResumeModel).filter(
                ResumeModel.id == resolved_id,
                ResumeModel.user_id == user.id
            ).first()

        if not exists:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Resume not found."
            )

    from api.resumes import ResumeEntryProxy
    return ResumeEntryProxy(resolved_id)


def require_owned_resume(
    resume_id: str = "primary",
    user: UserSession = Depends(get_current_user_required),
    db: Session = Depends(get_db)
) -> Any:
    """FastAPI path/query parameter dependency for routes requiring an owned resume."""
    return get_owned_resume_or_404(resume_id, user, db)
