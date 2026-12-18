import time
from typing import Optional, Dict, Any, List
from sqlalchemy import (
    String,
    Integer,
    Float,
    Boolean,
    Text,
    JSON,
    ForeignKey,
    Index,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

class Base(DeclarativeBase):
    pass


class UserModel(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(32), default="user", nullable=False)
    avatar_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    created_at: Mapped[str] = mapped_column(String(64), nullable=False)
    entitlements: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(512), nullable=False)
    email_verified_at: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    ai_consent_at: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    ai_consent_version: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)

    # Relationships
    sessions = relationship("SessionModel", back_populates="user", cascade="all, delete-orphan")
    oauth_accounts = relationship("OAuthAccountModel", back_populates="user", cascade="all, delete-orphan")
    auth_tokens = relationship("AuthTokenModel", back_populates="user", cascade="all, delete-orphan")
    ai_usage_logs = relationship("AIUsageLogModel", back_populates="user", cascade="all, delete-orphan")
    resumes = relationship("ResumeModel", back_populates="user", cascade="all, delete-orphan")
    applications = relationship("JobApplicationModel", back_populates="user", cascade="all, delete-orphan")
    managed_files = relationship("ManagedFileModel", back_populates="user", cascade="all, delete-orphan")
    tailored_resumes = relationship("TailoredResumeModel", back_populates="user", cascade="all, delete-orphan")


class OAuthAccountModel(Base):
    __tablename__ = "oauth_accounts"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    provider: Mapped[str] = mapped_column(String(32), index=True, nullable=False)  # "google"
    provider_user_id: Mapped[str] = mapped_column(String(255), index=True, nullable=False)  # Google sub
    email: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    email_verified: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_profile: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)

    __table_args__ = (
        UniqueConstraint("provider", "provider_user_id", name="uq_oauth_provider_user_id"),
        Index("ix_oauth_user_provider", "user_id", "provider"),
    )

    user = relationship("UserModel", back_populates="oauth_accounts")


class SessionModel(Base):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # Raw unsigned session ID
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    created_at: Mapped[float] = mapped_column(Float, nullable=False, default=time.time)
    last_active: Mapped[float] = mapped_column(Float, nullable=False, default=time.time)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    revoked_at: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    ip_address: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    __table_args__ = (
        Index("ix_sessions_revoked_last_active", "revoked", "last_active"),
    )

    user = relationship("UserModel", back_populates="sessions")

    @property
    def user_data(self):
        if self.user:
            return {
                "id": self.user.id,
                "email": self.user.email,
                "name": self.user.name,
                "role": self.user.role,
                "entitlements": self.user.entitlements,
                "password_hash": self.user.password_hash,
                "email_verified_at": self.user.email_verified_at,
                "ai_consent_at": self.user.ai_consent_at,
                "ai_consent_version": self.user.ai_consent_version,
            }
        return {}


class AuthTokenModel(Base):
    __tablename__ = "auth_tokens"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    purpose: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    created_at: Mapped[float] = mapped_column(Float, nullable=False, default=time.time)
    expires_at: Mapped[float] = mapped_column(Float, index=True, nullable=False)
    consumed_at: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    __table_args__ = (
        Index("ix_auth_tokens_user_purpose", "user_id", "purpose"),
    )

    user = relationship("UserModel", back_populates="auth_tokens")


class OAuthStateModel(Base):
    __tablename__ = "oauth_states"

    state: Mapped[str] = mapped_column(String(128), primary_key=True)
    nonce: Mapped[str] = mapped_column(String(128), nullable=False)
    redirect_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    created_at: Mapped[float] = mapped_column(Float, index=True, nullable=False, default=time.time)
    expires_at: Mapped[float] = mapped_column(Float, index=True, nullable=False)


class AIUsageLogModel(Base):
    __tablename__ = "ai_usage_logs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    endpoint: Mapped[str] = mapped_column(String(128), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    consent_version: Mapped[str] = mapped_column(String(32), nullable=False)
    pii_minimized: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[str] = mapped_column(String(64), index=True, nullable=False)

    user = relationship("UserModel", back_populates="ai_usage_logs")


class JobSyncLockModel(Base):
    __tablename__ = "job_sync_locks"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(128), nullable=False)
    acquired_at: Mapped[float] = mapped_column(Float, nullable=False, default=time.time)
    expires_at: Mapped[float] = mapped_column(Float, nullable=False, index=True)


class ResumeModel(Base):
    __tablename__ = "resumes"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)  # Optimistic concurrency counter
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    ats_score: Mapped[int] = mapped_column(Integer, default=70, nullable=False)
    active_template: Mapped[str] = mapped_column(String(64), default="classic_spruce", nullable=False)
    template_meta: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    document: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False)  # Phase 6C Document Tree
    target_role: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    target_company: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    original_format: Mapped[Optional[str]] = mapped_column(String(32), default="docx", nullable=True)
    original_file_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    original_page_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(64), nullable=False)

    user = relationship("UserModel", back_populates="resumes")
    files = relationship("ManagedFileModel", back_populates="resume", cascade="all, delete-orphan")
    tailored_copies = relationship("TailoredResumeModel", back_populates="parent_resume", cascade="all, delete-orphan")

    @property
    def document_tree(self):
        return self.document

    @document_tree.setter
    def document_tree(self, value):
        self.document = value

    @property
    def name(self):
        return self.title

    @name.setter
    def name(self, value):
        self.title = value

    @property
    def template(self):
        return self.active_template

    @template.setter
    def template(self, value):
        self.active_template = value

    def __getitem__(self, key: str) -> Any:
        if key in ("title", "name"):
            return self.title
        elif key in ("active_template", "template"):
            return self.active_template or "classic_spruce"
        elif key in ("document", "document_tree"):
            return self.document
        elif key == "id":
            return self.id
        elif key == "user_id":
            return self.user_id
        elif key == "version":
            return self.version
        elif key == "is_primary":
            return self.is_primary
        elif key == "ats_score":
            return self.ats_score
        elif key == "template_meta":
            return self.template_meta
        elif key == "updated_at":
            return self.updated_at
        elif key == "created_at":
            return self.created_at
        elif key == "target_role":
            return self.target_role
        elif key == "target_company":
            return self.target_company
        elif key == "original_format":
            return self.original_format or "docx"
        elif key == "original_file_hash":
            return self.original_file_hash
        elif key == "original_page_count":
            return self.original_page_count or 1
        elif hasattr(self, key):
            return getattr(self, key)
        raise KeyError(key)

    def __setitem__(self, key: str, value: Any) -> None:
        if key in ("title", "name"):
            self.title = value
        elif key in ("active_template", "template"):
            self.active_template = value
        elif key in ("document", "document_tree"):
            self.document = value
        elif hasattr(self, key):
            setattr(self, key, value)
        else:
            raise KeyError(key)

    def get(self, key: str, default: Any = None) -> Any:
        try:
            return self[key]
        except KeyError:
            return default

    def __contains__(self, key: str) -> bool:
        try:
            self[key]
            return True
        except KeyError:
            return False

    def keys(self):
        return [
            "id", "user_id", "title", "version", "is_primary", "ats_score",
            "active_template", "template_meta", "document", "updated_at",
            "created_at", "target_role", "target_company", "original_format",
            "original_file_hash", "original_page_count"
        ]

    def to_dict(self) -> Dict[str, Any]:
        return {k: self[k] for k in self.keys()}


class ManagedFileModel(Base):
    __tablename__ = "managed_files"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    resume_id: Mapped[Optional[str]] = mapped_column(String(64), ForeignKey("resumes.id", ondelete="SET NULL"), index=True, nullable=True)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_path: Mapped[str] = mapped_column(String(512), nullable=False)
    file_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    is_immutable: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[str] = mapped_column(String(64), nullable=False)

    user = relationship("UserModel", back_populates="managed_files")
    resume = relationship("ResumeModel", back_populates="files")


class JobApplicationModel(Base):
    __tablename__ = "job_applications"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    job_id: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    company: Mapped[str] = mapped_column(String(255), nullable=False)
    location: Mapped[Optional[str]] = mapped_column(String(255), default="Remote", nullable=True)
    salary_range: Mapped[Optional[str]] = mapped_column(String(128), default="Competitive", nullable=True)
    stage: Mapped[str] = mapped_column(String(32), default="saved", nullable=False)
    match_percentage: Mapped[int] = mapped_column(Integer, default=85, nullable=False)
    applied_date: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, default="", nullable=True)
    next_step: Mapped[Optional[str]] = mapped_column(String(255), default="Initial prep", nullable=True)
    next_step_date: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    created_at: Mapped[str] = mapped_column(String(64), nullable=False)

    user = relationship("UserModel", back_populates="applications")


class SavedSearchModel(Base):
    __tablename__ = "saved_searches"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    query: Mapped[str] = mapped_column(String(255), nullable=False)
    is_remote: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[str] = mapped_column(String(64), nullable=False)


class TailorReviewModel(Base):
    __tablename__ = "tailor_reviews"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    resume_id: Mapped[str] = mapped_column(String(64), ForeignKey("resumes.id", ondelete="CASCADE"), index=True, nullable=False)
    job_title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    company_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="pending_review", nullable=False)
    total_suggestions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    suggestions: Mapped[List[Dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    events_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tailored_resume_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(String(64), nullable=False)


class TailorEventModel(Base):
    __tablename__ = "tailor_events"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    review_id: Mapped[str] = mapped_column(String(64), ForeignKey("tailor_reviews.id", ondelete="CASCADE"), index=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    line_id: Mapped[str] = mapped_column(String(64), nullable=False)
    original_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    new_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    timestamp: Mapped[str] = mapped_column(String(64), nullable=False)


class TailoredResumeModel(Base):
    __tablename__ = "tailored_resumes"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    parent_resume_id: Mapped[str] = mapped_column(String(64), ForeignKey("resumes.id", ondelete="CASCADE"), index=True, nullable=False)
    job_id: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    job_title: Mapped[str] = mapped_column(String(255), nullable=False)
    company_name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="Draft", nullable=False)  # Draft, Applied, Archived
    applied_at: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    tailored_file_path: Mapped[str] = mapped_column(String(512), nullable=False)
    tailored_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    tailored_format: Mapped[str] = mapped_column(String(32), default="docx", nullable=False)  # docx or pdf
    page_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    ats_score: Mapped[int] = mapped_column(Integer, default=92, nullable=False)
    changes_summary: Mapped[List[Dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(64), nullable=False)

    user = relationship("UserModel", back_populates="tailored_resumes")
    parent_resume = relationship("ResumeModel", back_populates="tailored_copies")


class AutoApplyPreferenceModel(Base):
    __tablename__ = "auto_apply_preferences"

    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    target_roles: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    min_salary: Mapped[int] = mapped_column(Integer, default=120000, nullable=False)
    remote_only: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    min_match_threshold: Mapped[int] = mapped_column(Integer, default=80, nullable=False)
    daily_submission_limit: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    auto_review_tailoring: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class CandidateFactsModel(Base):
    __tablename__ = "candidate_facts"

    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    facts: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class SubmissionHistoryModel(Base):
    __tablename__ = "submission_history"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    company: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(255), nullable=False)
    submitted_at: Mapped[str] = mapped_column(String(64), nullable=False)
    match_percentage: Mapped[int] = mapped_column(Integer, default=85, nullable=False)
    tailored_resume: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(64), default="submitted_successfully", nullable=False)
    form_provider: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


class UserProfileModel(Base):
    __tablename__ = "user_profiles"

    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[Optional[str]] = mapped_column(String(255), default="Software Professional", nullable=True)
    location: Mapped[Optional[str]] = mapped_column(String(255), default="Remote", nullable=True)
    bio: Mapped[Optional[str]] = mapped_column(Text, default="", nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String(64), default="", nullable=True)
    website: Mapped[Optional[str]] = mapped_column(String(255), default="", nullable=True)
    google_drive_connected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    google_account_email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)


class UserPreferenceModel(Base):
    __tablename__ = "user_preferences"

    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    email_job_alerts: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    email_weekly_digest: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    marketing_emails: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    theme: Mapped[str] = mapped_column(String(32), default="system", nullable=False)
    compact_view: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class UserSeasonModel(Base):
    __tablename__ = "user_seasons"

    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    season_data: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False)


class UserBillingModel(Base):
    __tablename__ = "user_billing"

    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    tier: Mapped[str] = mapped_column(String(32), default="free", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)
    renewal_date: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    payment_method: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    features: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    quotas: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    payment_history: Mapped[List[Dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)


class StripeEventModel(Base):
    __tablename__ = "stripe_events"

    event_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(128), nullable=False)
    received_at: Mapped[str] = mapped_column(String(64), nullable=False)
    processed_at: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


class PublicCheckModel(Base):
    __tablename__ = "public_checks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    data: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[str] = mapped_column(String(64), nullable=False)


class CoverLetterModel(Base):
    __tablename__ = "cover_letters"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    job_id: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    job_title: Mapped[str] = mapped_column(String(255), nullable=False)
    company_name: Mapped[str] = mapped_column(String(255), nullable=False)
    tone: Mapped[str] = mapped_column(String(32), default="professional", nullable=False)
    length: Mapped[str] = mapped_column(String(32), default="standard", nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    paragraphs: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    grounded_claims: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(64), nullable=False)

    user = relationship("UserModel")


class AIProviderSettingModel(Base):
    __tablename__ = "ai_provider_settings"

    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), default="freeflow", nullable=False)
    model: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    base_url: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    api_key_encrypted: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    api_key_redacted: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    api_key_backup_encrypted: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    api_key_backup_redacted: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    temperature: Mapped[float] = mapped_column(Float, default=0.2, nullable=False)
    timeout_seconds: Mapped[float] = mapped_column(Float, default=30.0, nullable=False)

    user = relationship("UserModel")


class ExtensionPairingCodeModel(Base):
    __tablename__ = "extension_pairing_codes"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    code_hash: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    expires_at: Mapped[float] = mapped_column(Float, nullable=False)
    consumed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    locked_until: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    user = relationship("UserModel")


class ExtensionTokenModel(Base):
    __tablename__ = "extension_tokens"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), default="Chrome Extension", nullable=False)
    device_label: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    expires_at: Mapped[float] = mapped_column(Float, nullable=False)
    last_used_at: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    revoked_at: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    scope: Mapped[str] = mapped_column(String(128), default="extension:full", nullable=False)

    user = relationship("UserModel")



class CompanyRegistryModel(Base):
    __tablename__ = "companies"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    career_page_url: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    ats_provider: Mapped[str] = mapped_column(String(64), index=True, nullable=False)  # greenhouse, lever, ashby, direct
    ats_board_token: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    website_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    country: Mapped[str] = mapped_column(String(64), index=True, default="India", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)
    sync_frequency_hours: Mapped[int] = mapped_column(Integer, default=24, nullable=False)
    last_successful_sync: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    last_failed_sync: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        UniqueConstraint("ats_provider", "ats_board_token", name="uq_company_ats_board"),
    )


class JobListingModel(Base):
    __tablename__ = "job_listings"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    external_job_id: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    company_id: Mapped[Optional[str]] = mapped_column(String(64), ForeignKey("companies.id", ondelete="SET NULL"), index=True, nullable=True)
    company_name: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    company_website: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    source_name: Mapped[str] = mapped_column(String(64), index=True, nullable=False)  # greenhouse, lever, ashby, adzuna, direct
    source_job_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    job_title: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    department: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    location: Mapped[str] = mapped_column(String(255), index=True, default="Remote", nullable=False)
    city: Mapped[Optional[str]] = mapped_column(String(128), index=True, nullable=True)
    state: Mapped[Optional[str]] = mapped_column(String(128), index=True, nullable=True)
    country: Mapped[str] = mapped_column(String(64), index=True, default="India", nullable=False)
    workplace_type: Mapped[str] = mapped_column(String(32), index=True, default="remote", nullable=False)  # remote, hybrid, on_site
    employment_type: Mapped[str] = mapped_column(String(64), index=True, default="full_time", nullable=False)  # full_time, part_time, contract, internship, co_op, apprenticeship
    experience_level: Mapped[str] = mapped_column(String(64), index=True, default="mid", nullable=False)  # internship, fresher, entry_level, associate, 0-2 yrs, mid, senior, lead, director
    salary_min: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    salary_max: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    salary_currency: Mapped[Optional[str]] = mapped_column(String(16), default="INR", nullable=True)
    salary_formatted: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    required_skills: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    preferred_skills: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    functions: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    industries: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    normalized_skills: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    internship_duration: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    is_paid: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    degree_requirements: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    graduation_batch: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    visa_sponsorship: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    posted_at: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    expires_at: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    application_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    canonical_url: Mapped[Optional[str]] = mapped_column(String(1024), index=True, nullable=True)
    canonical_job_id: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    dedup_fingerprint: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    source_provenance: Mapped[List[Dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True, nullable=False)
    verification_status: Mapped[str] = mapped_column(String(32), default="verified", nullable=False)  # verified, unverified, temporarily_unavailable, expired
    first_seen_at: Mapped[str] = mapped_column(String(64), nullable=False)
    last_seen_at: Mapped[str] = mapped_column(String(64), nullable=False)
    last_verified_at: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        UniqueConstraint("source_name", "external_job_id", name="uq_job_source_external_id"),
        Index("ix_job_active_posted", "is_active", "posted_at"),
        Index("ix_job_country_workplace", "country", "workplace_type"),
        Index("ix_job_active_facets", "is_active", "country", "experience_level", "workplace_type", "employment_type"),
        Index("ix_job_company_title", "company_name", "job_title"),
    )


class JobSyncLogModel(Base):
    __tablename__ = "job_sync_logs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_name: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    company_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    started_at: Mapped[str] = mapped_column(String(64), nullable=False)
    completed_at: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    jobs_fetched: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    jobs_inserted: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    jobs_updated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    jobs_deactivated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duplicates_detected: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rate_limit_responses: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="running", nullable=False)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class JobVerificationLogModel(Base):
    __tablename__ = "job_verifications"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    job_id: Mapped[str] = mapped_column(String(64), ForeignKey("job_listings.id", ondelete="CASCADE"), index=True, nullable=False)
    verified_at: Mapped[str] = mapped_column(String(64), nullable=False)
    http_status: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    verification_status: Mapped[str] = mapped_column(String(32), nullable=False)
    response_time_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class JobDedupAuditModel(Base):
    __tablename__ = "job_dedup_audit"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    merge_batch_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    winner_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    loser_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    reason: Mapped[str] = mapped_column(String(64), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    loser_prev_is_active: Mapped[bool] = mapped_column(Boolean, nullable=False)
    loser_prev_verification_status: Mapped[str] = mapped_column(String(32), nullable=False)
    loser_prev_canonical_job_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    loser_prev_updated_at: Mapped[str] = mapped_column(String(64), nullable=False)
    winner_prev_snapshot: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, server_default=text("'{}'"), nullable=False)
    winner_post_snapshot: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, server_default=text("'{}'"), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="applied", server_default=text("'applied'"), index=True, nullable=False)
    merged_at: Mapped[str] = mapped_column(String(64), nullable=False)
    reverted_at: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


# =============================================================================
# DB-BACKED BUSINESS DATA MODELS (Plans, Quotas, Season Rules, Badges, Templates)
# =============================================================================

class SeedVersionModel(Base):
    __tablename__ = "seed_versions"

    seed_name: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    applied_at: Mapped[str] = mapped_column(String(64), nullable=False)


class PlanModel(Base):
    __tablename__ = "plans"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # free, pro, unlimited
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    stripe_price_env_key: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    features: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    quotas = relationship("PlanQuotaModel", back_populates="plan", cascade="all, delete-orphan")


class PlanQuotaModel(Base):
    __tablename__ = "plan_quotas"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    plan_id: Mapped[str] = mapped_column(String(32), ForeignKey("plans.id", ondelete="CASCADE"), index=True, nullable=False)
    quota_key: Mapped[str] = mapped_column(String(64), nullable=False)
    int_value: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    is_unlimited: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    plan = relationship("PlanModel", back_populates="quotas")

    __table_args__ = (
        UniqueConstraint("plan_id", "quota_key", name="uq_plan_quota_key"),
    )


class SeasonRuleModel(Base):
    __tablename__ = "season_rules"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # active_season / season_3
    season_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    xp_per_application: Mapped[int] = mapped_column(Integer, nullable=False)
    xp_per_interview: Mapped[int] = mapped_column(Integer, nullable=False)
    xp_per_offer: Mapped[int] = mapped_column(Integer, nullable=False)
    xp_per_tailored_resume: Mapped[int] = mapped_column(Integer, nullable=False)
    xp_per_resume: Mapped[int] = mapped_column(Integer, nullable=False)
    level_xp_divisor: Mapped[int] = mapped_column(Integer, nullable=False)
    tier_names: Mapped[List[str]] = mapped_column(JSON, nullable=False)
    max_streak_days: Mapped[int] = mapped_column(Integer, nullable=False)
    default_target_applications: Mapped[int] = mapped_column(Integer, nullable=False)
    default_target_tailored_resumes: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class BadgeDefinitionModel(Base):
    __tablename__ = "badge_definitions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    icon: Mapped[str] = mapped_column(String(64), nullable=False)
    criteria_metric: Mapped[str] = mapped_column(String(64), nullable=False)
    criteria_threshold: Mapped[int] = mapped_column(Integer, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class TemplateCatalogModel(Base):
    __tablename__ = "template_catalog"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    thumbnail: Mapped[str] = mapped_column(String(255), nullable=False)
    accent_color: Mapped[str] = mapped_column(String(16), nullable=False)
    font_family: Mapped[str] = mapped_column(String(128), nullable=False)
    page_budget_margin_mm: Mapped[int] = mapped_column(Integer, nullable=False)
    is_ats_grade_a: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    pdf_accent_rgb: Mapped[List[float]] = mapped_column(JSON, nullable=False)
    pdf_font_reg: Mapped[str] = mapped_column(String(32), nullable=False)
    pdf_font_bold: Mapped[str] = mapped_column(String(32), nullable=False)
    pdf_font_italic: Mapped[str] = mapped_column(String(32), nullable=False)
    pdf_margin_mm: Mapped[float] = mapped_column(Float, nullable=False)
    docx_accent_rgb: Mapped[List[int]] = mapped_column(JSON, nullable=False)
    docx_margin_mm: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

