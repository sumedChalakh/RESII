"""
AI Privacy, Consent Enforcement, Usage Auditing, and PII Minimization helpers.
"""

import re
import uuid
from copy import deepcopy
from typing import Any, Dict, List, Optional, Sequence
from fastapi import Depends, HTTPException, status
from sqlalchemy.orm import Session

from api.auth import get_current_user_required, get_extension_bearer_user
from api.config import settings
from api.constants import (
    CODE_AI_CONSENT_REQUIRED,
    PII_PLACEHOLDER_ADDRESS,
    PII_PLACEHOLDER_EMAIL,
    PII_PLACEHOLDER_LINK,
    PII_PLACEHOLDER_NAME,
    PII_PLACEHOLDER_PHONE,
    TASKS_REQUIRING_CANDIDATE_NAME,
)
from api.db import SessionLocal
from api.models import AIUsageLogModel, UserModel
from api.schemas import UserSession
from api.ai.schemas import CandidateEvidenceLedger
from api.timeutil import utc_now_iso

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_URL_RE = re.compile(
    r"(?:https?://|www\.)[^\s,;<>\"')\]]+|(?:linkedin\.com|github\.com)/[A-Za-z0-9_.\-/]+",
    re.IGNORECASE,
)
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)|\d{2,4})[\s.-]?\d{3,4}[\s.-]?\d{3,4}(?!\w)"
)
_ADDRESS_RE = re.compile(
    r"\b\d{1,5}\s+[A-Za-z0-9.\- ]+\s+(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Drive|Dr|Lane|Ln|Way|Court|Ct|Sector|Block)\b(?:[,\s]+[A-Za-z0-9.\- ]+){0,2}",
    re.IGNORECASE,
)
_LABELED_PII_RE = re.compile(
    r"(?i)^(\s*(?:email|e-mail|phone|mobile|tel|address|street|location|linkedin|github|website|portfolio)\s*:\s*)(.+)$",
    re.MULTILINE,
)

_PII_FACT_KEYS = frozenset({
    "email",
    "phone",
    "phone_number",
    "mobile",
    "address",
    "street_address",
    "home_address",
    "postal_code",
    "zip_code",
    "website",
    "linkedin",
    "github",
    "portfolio",
    "links",
    "location",
})


def get_ai_provider_disclosure() -> Dict[str, Any]:
    """Structured provider & data-flow disclosure derived from active settings."""
    return {
        "required_version": settings.privacy.AI_CONSENT_VERSION,
        "pii_minimization": {
            "enabled": True,
            "always_stripped": ["email", "phone", "address", "links"],
            "name_stripped_unless_required": True,
            "tasks_permitting_name": sorted(TASKS_REQUIRING_CANDIDATE_NAME),
        },
        "providers": [
            {
                "id": "openrouter",
                "scope": "third_party_cloud",
                "data_sent": "Minimized resume evidence claims, target role, and anonymized job text",
            },
            {
                "id": "huggingface",
                "scope": "third_party_cloud",
                "data_sent": "Minimized resume evidence claims, target role, and anonymized job text",
            },
            {
                "id": "gemini",
                "scope": "third_party_cloud",
                "data_sent": "Minimized resume evidence claims, target role, and anonymized job text",
            },
            {
                "id": "openai",
                "scope": "third_party_cloud",
                "data_sent": "Minimized resume evidence claims, target role, and anonymized job text",
            },
            {
                "id": "freeflow",
                "scope": "local_or_self_hosted",
                "data_sent": "Minimized resume evidence claims processed via configured gateway",
            },
            {
                "id": "ollama",
                "scope": "local_private",
                "data_sent": "Minimized resume evidence claims processed locally without cloud egress",
            },
        ],
    }


def strip_pii_from_text(
    text: str,
    candidate_name: Optional[str] = None,
    extra_terms: Optional[Sequence[str]] = None,
    strip_name: bool = True,
) -> str:
    """Strips email, phone, links, street addresses, and optionally candidate name from text."""
    if not text:
        return ""

    out = _EMAIL_RE.sub(PII_PLACEHOLDER_EMAIL, text)
    out = _URL_RE.sub(PII_PLACEHOLDER_LINK, out)
    out = _ADDRESS_RE.sub(PII_PLACEHOLDER_ADDRESS, out)
    out = _PHONE_RE.sub(PII_PLACEHOLDER_PHONE, out)

    def _redact_labeled(match: re.Match) -> str:
        prefix = match.group(1)
        low = prefix.lower()
        if "email" in low:
            return f"{prefix}{PII_PLACEHOLDER_EMAIL}"
        if "phone" in low or "mobile" in low or "tel" in low:
            return f"{prefix}{PII_PLACEHOLDER_PHONE}"
        if "linkedin" in low or "github" in low or "website" in low or "portfolio" in low:
            return f"{prefix}{PII_PLACEHOLDER_LINK}"
        return f"{prefix}{PII_PLACEHOLDER_ADDRESS}"

    out = _LABELED_PII_RE.sub(_redact_labeled, out)

    if extra_terms:
        for term in extra_terms:
            clean_term = (term or "").strip()
            if len(clean_term) >= 3:
                out = re.sub(re.escape(clean_term), PII_PLACEHOLDER_ADDRESS, out, flags=re.IGNORECASE)

    if strip_name and candidate_name:
        clean_full = candidate_name.strip()
        if clean_full and clean_full.lower() not in ("candidate", "user", "unknown"):
            out = re.sub(r"\b" + re.escape(clean_full) + r"\b", PII_PLACEHOLDER_NAME, out, flags=re.IGNORECASE)
            for token in re.split(r"\s+", clean_full):
                if len(token) >= 3:
                    out = re.sub(r"\b" + re.escape(token) + r"\b", PII_PLACEHOLDER_NAME, out, flags=re.IGNORECASE)

    return out


def minimize_ledger_for_llm(
    ledger: CandidateEvidenceLedger,
    task_name: str,
    extra_pii_terms: Optional[Sequence[str]] = None,
) -> CandidateEvidenceLedger:
    """
    Returns a PII-minimized copy of CandidateEvidenceLedger safe for LLM prompts.
    Email, phone, address, and links are always stripped; candidate_name is stripped
    unless task_name is explicitly listed in TASKS_REQUIRING_CANDIDATE_NAME.
    """
    keep_name = task_name in TASKS_REQUIRING_CANDIDATE_NAME
    strip_name = not keep_name
    minimized = deepcopy(ledger)
    orig_name = ledger.candidate_name

    if strip_name:
        minimized.candidate_name = PII_PLACEHOLDER_NAME

    if minimized.candidate_title:
        minimized.candidate_title = strip_pii_from_text(
            minimized.candidate_title,
            candidate_name=orig_name,
            extra_terms=extra_pii_terms,
            strip_name=strip_name,
        )

    clean_claims = []
    for claim in minimized.claims:
        c = deepcopy(claim)
        c.text = strip_pii_from_text(
            c.text,
            candidate_name=orig_name,
            extra_terms=extra_pii_terms,
            strip_name=strip_name,
        )
        if c.context:
            c.context = strip_pii_from_text(
                c.context,
                candidate_name=orig_name,
                extra_terms=extra_pii_terms,
                strip_name=strip_name,
            )
        clean_claims.append(c)
    minimized.claims = clean_claims

    clean_facts: Dict[str, Any] = {}
    for k, v in (minimized.confirmed_facts or {}).items():
        if k.strip().lower() in _PII_FACT_KEYS:
            continue
        if isinstance(v, str):
            clean_facts[k] = strip_pii_from_text(
                v,
                candidate_name=orig_name,
                extra_terms=extra_pii_terms,
                strip_name=strip_name,
            )
        else:
            clean_facts[k] = v
    minimized.confirmed_facts = clean_facts
    return minimized


def check_user_ai_consent(user: UserSession) -> UserSession:
    """Rejects AI processing requests until the user consents to the active AI_CONSENT_VERSION."""
    required_ver = settings.privacy.AI_CONSENT_VERSION
    with SessionLocal() as db:
        db_user = db.query(UserModel).filter(UserModel.id == user.id).first()
        consent_at = db_user.ai_consent_at if db_user else None
        consent_ver = db_user.ai_consent_version if db_user else None

    if not consent_at or consent_ver != required_ver:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": CODE_AI_CONSENT_REQUIRED,
                "required_version": required_ver,
                "current_version": consent_ver,
                "detail": "AI processing consent is required before sending resume data to AI providers.",
            },
        )
    return user


def require_ai_consent(user: UserSession = Depends(get_current_user_required)) -> UserSession:
    """Cookie-authenticated AI consent dependency."""
    return check_user_ai_consent(user)


def require_extension_ai_consent(user: UserSession = Depends(get_extension_bearer_user)) -> UserSession:
    """Extension Bearer-authenticated AI consent dependency."""
    return check_user_ai_consent(user)


def record_ai_usage(
    db: Session,
    user_id: str,
    endpoint: str,
    provider: str,
    model: Optional[str] = None,
    pii_minimized: bool = True,
) -> AIUsageLogModel:
    """Records provider metadata for consent transparency without storing prompts or PII."""
    row = AIUsageLogModel(
        id=f"aiu_{uuid.uuid4().hex[:14]}",
        user_id=user_id,
        endpoint=endpoint,
        provider=provider or "unknown",
        model=model,
        consent_version=settings.privacy.AI_CONSENT_VERSION,
        pii_minimized=pii_minimized,
        created_at=utc_now_iso(),
    )
    db.add(row)
    db.commit()
    return row
