from typing import Optional, Any
from fastapi import HTTPException, status, Depends
from sqlalchemy.orm import Session
from api.schemas import UserSession
from api.auth import get_current_user_required
from api.models import ResumeModel
from api.db import get_db
from api.repositories.resumes import get_owned_resume


def get_owned_resume_or_404(
    resume_id: str,
    user: Optional[UserSession],
    db: Session
) -> ResumeModel:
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

    resume = get_owned_resume(db, resume_id, user.id, is_admin=(user.role == "admin"))
    if not resume:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Resume not found."
        )
    return resume


def require_owned_resume(
    resume_id: str = "primary",
    user: UserSession = Depends(get_current_user_required),
    db: Session = Depends(get_db)
) -> ResumeModel:
    """FastAPI path/query parameter dependency for routes requiring an owned resume."""
    return get_owned_resume_or_404(resume_id, user, db)
