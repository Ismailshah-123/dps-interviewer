from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from app.db.base import Base


def now_utc(): return datetime.now(UTC)


class UTCDateTime(TypeDecorator):
    """Timezone-aware UTC datetimes on every backend.

    SQLite drops tzinfo on read, which made comparisons such as refresh-token expiry raise
    TypeError. Values are normalised to UTC on write and re-tagged as UTC on read.
    """
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC) if value is not None else None

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value

class Role(StrEnum):
    ADMIN = "administrator"
    INTERVIEWER = "interviewer"
    REVIEWER = "reviewer"  # Legacy role retained for existing accounts.
    PRINCIPAL = "principal"

class User(Base):
    __tablename__ = "users"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(512))
    role: Mapped[str] = mapped_column(String(32), default=Role.INTERVIEWER.value, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    failed_login_count: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc, onupdate=now_utc)

class PasswordResetToken(Base):
    __tablename__ = "password_reset_tokens"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)

class RefreshSession(Base):
    __tablename__ = "refresh_sessions"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_jti: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)

class Candidate(Base):
    __tablename__ = "candidates"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Phase 1: nullable so existing rows and existing code keep working.
    # Phase 4 makes it NOT NULL, once the cross-tenant tests pass.
    tenant_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=True, index=True)
    reference_number: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), index=True)
    application_reference: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    grade: Mapped[str | None] = mapped_column(String(100), nullable=True)
    interview_datetime: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    assigned_interviewer_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc, onupdate=now_utc)
    __table_args__ = (Index("ix_candidates_name_ref", "name", "reference_number"),)

class InterviewStatus(StrEnum):
    DRAFT = "draft"
    RECORDING = "recording"
    UPLOADING = "uploading"
    UPLOADED = "uploaded"
    QUEUED = "queued"
    TRANSCRIBING = "transcribing"
    TRANSCRIPT_READY = "transcript_ready"
    SUMMARIZING = "summarizing"
    FORM_DRAFT_READY = "form_draft_ready"
    NEEDS_REVIEW = "needs_review"
    SUBMITTED = "submitted"
    PRINCIPAL_REVIEW = "principal_review"
    CORRECTION_REQUESTED = "correction_requested"
    REVIEWED = "reviewed"
    FINALIZED = "finalized"
    FAILED = "failed"
    CANCELLED = "cancelled"

class Interview(Base):
    __tablename__ = "interviews"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Phase 1: nullable so existing rows and existing code keep working.
    # Phase 4 makes it NOT NULL, once the cross-tenant tests pass.
    tenant_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=True, index=True)
    candidate_id: Mapped[UUID] = mapped_column(ForeignKey("candidates.id", ondelete="RESTRICT"), index=True)
    interviewer_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    status: Mapped[str] = mapped_column(String(40), default=InterviewStatus.DRAFT.value, index=True)
    template_version_id: Mapped[UUID | None] = mapped_column(ForeignKey("interview_template_versions.id", ondelete="SET NULL"), nullable=True)
    branch_id: Mapped[UUID | None] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"), nullable=True, index=True)
    # Spec section 9: a legal hold exempts an interview and everything under it from
    # retention deletion, whatever the window says. Checked BEFORE any purge, so a
    # shortened retention policy can never destroy records under dispute.
    legal_hold: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    legal_hold_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    finalized_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc, onupdate=now_utc)
    __table_args__ = (Index("ix_interviews_reviewer_queue", "status", "created_at"),)

class ConsentRecord(Base):
    __tablename__ = "consent_records"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Phase 1: nullable so existing rows and existing code keep working.
    # Phase 4 makes it NOT NULL, once the cross-tenant tests pass.
    tenant_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=True, index=True)
    interview_id: Mapped[UUID] = mapped_column(ForeignKey("interviews.id", ondelete="CASCADE"), unique=True)
    status: Mapped[str] = mapped_column(String(32))
    notice_version: Mapped[str] = mapped_column(String(64))
    confirmed_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    confirmed_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)
    withdrawn_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

class Recording(Base):
    __tablename__ = "recordings"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Phase 1: nullable so existing rows and existing code keep working.
    # Phase 4 makes it NOT NULL, once the cross-tenant tests pass.
    tenant_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=True, index=True)
    interview_id: Mapped[UUID] = mapped_column(ForeignKey("interviews.id", ondelete="CASCADE"), index=True)
    storage_key: Mapped[str] = mapped_column(String(500), unique=True)
    original_filename: Mapped[str] = mapped_column(String(255))
    mime_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)

class StoredDocument(Base):
    __tablename__ = "stored_documents"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Phase 1: nullable so existing rows and existing code keep working.
    # Phase 4 makes it NOT NULL, once the cross-tenant tests pass.
    tenant_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=True, index=True)
    interview_id: Mapped[UUID] = mapped_column(ForeignKey("interviews.id", ondelete="CASCADE"), index=True)
    document_type: Mapped[str] = mapped_column(String(40), default="final_interview_pdf")
    storage_key: Mapped[str] = mapped_column(String(500), unique=True)
    original_filename: Mapped[str] = mapped_column(String(255))
    mime_type: Mapped[str] = mapped_column(String(100), default="application/pdf")
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    version_number: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)
    __table_args__ = (UniqueConstraint("interview_id", "document_type", "version_number", name="uq_stored_document_interview_version"),)


class ProcessingJob(Base):
    __tablename__ = "processing_jobs"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Phase 1: nullable so existing rows and existing code keep working.
    # Phase 4 makes it NOT NULL, once the cross-tenant tests pass.
    tenant_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=True, index=True)
    interview_id: Mapped[UUID] = mapped_column(ForeignKey("interviews.id", ondelete="CASCADE"), index=True)
    job_type: Mapped[str] = mapped_column(String(40), index=True)
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    idempotency_key: Mapped[str | None] = mapped_column(String(255), nullable=True, unique=True, index=True)
    error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True, index=True)
    locked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True, index=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    __table_args__ = (Index("ix_processing_job_work", "status", "job_type", "created_at"), Index("ix_processing_job_due", "status", "next_attempt_at", "created_at"))

class Transcript(Base):
    __tablename__ = "transcripts"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Phase 1: nullable so existing rows and existing code keep working.
    # Phase 4 makes it NOT NULL, once the cross-tenant tests pass.
    tenant_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=True, index=True)
    interview_id: Mapped[UUID] = mapped_column(ForeignKey("interviews.id", ondelete="CASCADE"), unique=True)
    original_text: Mapped[str] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String(32), nullable=True)
    provider: Mapped[str] = mapped_column(String(100))
    model_name: Mapped[str] = mapped_column(String(150))
    model_version: Mapped[str | None] = mapped_column(String(100), nullable=True)
    processing_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Set when an automatic check suggests the transcript may be unreliable -- today, the
    # Whisper repetition failure. Null means no concern was detected, NOT that the
    # transcript is correct. Shown to the reviewer, because a warning the reviewer never
    # sees is the same as no warning at all.
    quality_warning: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc, onupdate=now_utc)

class TranscriptSegment(Base):
    __tablename__ = "transcript_segments"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Phase 1: nullable so existing rows and existing code keep working.
    # Phase 4 makes it NOT NULL, once the cross-tenant tests pass.
    tenant_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=True, index=True)
    transcript_id: Mapped[UUID] = mapped_column(ForeignKey("transcripts.id", ondelete="CASCADE"), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    start_seconds: Mapped[float] = mapped_column()
    end_seconds: Mapped[float] = mapped_column()
    text: Mapped[str] = mapped_column(Text)
    speaker_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    confidence: Mapped[float | None] = mapped_column(nullable=True)
    is_human_edited: Mapped[bool] = mapped_column(Boolean, default=False)
    original_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    __table_args__ = (UniqueConstraint("transcript_id", "sequence", name="uq_transcript_segment_sequence"),)

class Summary(Base):
    __tablename__ = "summaries"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Phase 1: nullable so existing rows and existing code keep working.
    # Phase 4 makes it NOT NULL, once the cross-tenant tests pass.
    tenant_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=True, index=True)
    interview_id: Mapped[UUID] = mapped_column(ForeignKey("interviews.id", ondelete="CASCADE"), unique=True)
    data: Mapped[dict] = mapped_column(JSON)
    provider: Mapped[str] = mapped_column(String(100))
    model_name: Mapped[str] = mapped_column(String(150))
    prompt_version: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc, onupdate=now_utc)

class InterviewTemplate(Base):
    __tablename__ = "interview_templates"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # NULL = platform-provided default, visible to every tenant.
    tenant_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)

class InterviewTemplateVersion(Base):
    __tablename__ = "interview_template_versions"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # NULL = platform-provided default, visible to every tenant.
    tenant_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=True, index=True)
    template_id: Mapped[UUID] = mapped_column(ForeignKey("interview_templates.id", ondelete="CASCADE"), index=True)
    version: Mapped[str] = mapped_column(String(64))
    fields: Mapped[list] = mapped_column(JSON, default=list)
    is_current: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)
    __table_args__ = (UniqueConstraint("template_id", "version", name="uq_template_version"),)

class InterviewForm(Base):
    __tablename__ = "interview_forms"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Phase 1: nullable so existing rows and existing code keep working.
    # Phase 4 makes it NOT NULL, once the cross-tenant tests pass.
    tenant_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=True, index=True)
    interview_id: Mapped[UUID] = mapped_column(ForeignKey("interviews.id", ondelete="CASCADE"), unique=True)
    template_version_id: Mapped[UUID] = mapped_column(ForeignKey("interview_template_versions.id"))
    status: Mapped[str] = mapped_column(String(40), default="draft")
    version_number: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc, onupdate=now_utc)

class InterviewFormFieldValue(Base):
    __tablename__ = "interview_form_field_values"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Phase 1: nullable so existing rows and existing code keep working.
    # Phase 4 makes it NOT NULL, once the cross-tenant tests pass.
    tenant_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=True, index=True)
    form_id: Mapped[UUID] = mapped_column(ForeignKey("interview_forms.id", ondelete="CASCADE"), index=True)
    field_id: Mapped[str] = mapped_column(String(100), index=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    generated_value: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    evidence: Mapped[list] = mapped_column(JSON, default=list)
    review_status: Mapped[str] = mapped_column(String(32), default="needs_review")
    human_edited: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc, onupdate=now_utc)
    __table_args__ = (UniqueConstraint("form_id", "field_id", name="uq_form_field"),)

class InterviewReview(Base):
    __tablename__ = "interview_reviews"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Phase 1: nullable so existing rows and existing code keep working.
    # Phase 4 makes it NOT NULL, once the cross-tenant tests pass.
    tenant_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=True, index=True)
    interview_id: Mapped[UUID] = mapped_column(ForeignKey("interviews.id", ondelete="CASCADE"), index=True)
    reviewer_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(64))
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    recommendation: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status_from: Mapped[str | None] = mapped_column(String(40), nullable=True)
    status_to: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)

class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Phase 1: nullable so existing rows and existing code keep working.
    # Phase 4 makes it NOT NULL, once the cross-tenant tests pass.
    tenant_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=True, index=True)
    actor_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(100), index=True)
    resource_type: Mapped[str] = mapped_column(String(100))
    resource_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    correlation_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc, index=True)

class LoginAttempt(Base):
    __tablename__ = "login_attempts"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(String(320), index=True)
    success: Mapped[bool] = mapped_column(Boolean)
    ip_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc, index=True)


# ---------------------------------------------------------------------------
# Tenancy
#
# Organization is the ownership and billing boundary; `tenant_id` on every
# tenant-owned table references it. Authority lives in Membership rather than on
# User, so one person can hold roles in several organizations without duplicate
# accounts and duplicate passwords.
# ---------------------------------------------------------------------------


class OrganizationStatus(StrEnum):
    ACTIVE = "active"
    TRIAL = "trial"
    SUSPENDED = "suspended"


class Organization(Base):
    __tablename__ = "organizations"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default=OrganizationStatus.TRIAL.value, index=True)
    # Per-tenant retention, in days. NULL falls back to the platform default, so an
    # institution that has not configured retention is never silently given 365 days.
    recording_retention_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    report_retention_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Branding (spec 17). One school's logo must never appear on another's reports.
    logo_storage_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    primary_color: Mapped[str | None] = mapped_column(String(32), nullable=True)
    secondary_color: Mapped[str | None] = mapped_column(String(32), nullable=True)
    contact_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    contact_phone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    suspended_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc, onupdate=now_utc)


class School(Base):
    __tablename__ = "schools"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc, onupdate=now_utc)
    __table_args__ = (UniqueConstraint("organization_id", "name", name="uq_school_org_name"),)


class Branch(Base):
    __tablename__ = "branches"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    school_id: Mapped[UUID] = mapped_column(ForeignKey("schools.id", ondelete="CASCADE"), index=True)
    # Denormalised so a branch can be tenant-filtered without joining through school.
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc, onupdate=now_utc)
    __table_args__ = (UniqueConstraint("school_id", "name", name="uq_branch_school_name"),)


class OrgRole(StrEnum):
    """The six roles required by spec section 4.

    SUPER_ADMIN is platform-level and is the only role not scoped to one organization.
    The legacy global User.role values map onto these during the phase 2 backfill.
    """

    SUPER_ADMIN = "super_admin"
    SCHOOL_ADMIN = "school_admin"
    PRINCIPAL = "principal"
    HR_MANAGER = "hr_manager"
    INTERVIEWER = "interviewer"
    REVIEWER = "reviewer"


class Membership(Base):
    """Grants a user a role within one organization.

    branch_id NULL means organization-wide access; set means the member only reaches
    that branch's data (spec 3.3).
    """

    __tablename__ = "memberships"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(32), index=True)
    branch_id: Mapped[UUID | None] = mapped_column(ForeignKey("branches.id", ondelete="SET NULL"), nullable=True, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    invited_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc, onupdate=now_utc)
    __table_args__ = (
        # One role per user per organization. A second role is a role change, not a
        # second row, so authorization never has to resolve conflicting grants.
        UniqueConstraint("user_id", "organization_id", name="uq_membership_user_org"),
        Index("ix_membership_lookup", "user_id", "is_active"),
        Index("ix_membership_org_role", "organization_id", "role", "is_active"),
    )


class InvitationStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REVOKED = "revoked"
    EXPIRED = "expired"


class Invitation(Base):
    """A pending membership. Only the token HASH is stored, like password resets."""

    __tablename__ = "invitations"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(320), index=True)
    role: Mapped[str] = mapped_column(String(32))
    branch_id: Mapped[UUID | None] = mapped_column(ForeignKey("branches.id", ondelete="SET NULL"), nullable=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default=InvitationStatus.PENDING.value, index=True)
    invited_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    accepted_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)
    __table_args__ = (Index("ix_invitation_pending", "organization_id", "email", "status"),)


class SubscriptionStatus(StrEnum):
    TRIALING = "trialing"
    ACTIVE = "active"
    PAST_DUE = "past_due"
    CANCELLED = "cancelled"


class Subscription(Base):
    """Plan and limits. Schema only in phase 1 -- nothing enforces these yet, and no
    payment provider is integrated (spec 18: do not add payment complexity before the
    core platform is reliable). Limits are checked at enqueue, never mid-interview.
    """

    __tablename__ = "subscriptions"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), unique=True, index=True)
    plan: Mapped[str] = mapped_column(String(64), default="trial")
    status: Mapped[str] = mapped_column(String(32), default=SubscriptionStatus.TRIALING.value, index=True)
    seat_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    interview_limit_per_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    storage_limit_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    trial_ends_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    current_period_end: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    # Honoured after current_period_end before access is restricted (spec 18).
    grace_period_days: Mapped[int] = mapped_column(Integer, default=14)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc, onupdate=now_utc)


# ---------------------------------------------------------------------------
# Notifications (spec section 14)
#
# In-app first. Email is a later channel behind a configurable provider, which is why
# delivery state is tracked per notification rather than assumed.
#
# The hard rule from the spec: "Do not let notification failure block core interview
# operations." Everything here is written so a notification problem degrades to a missing
# notification, never to a failed interview.
# ---------------------------------------------------------------------------


class NotificationEvent(StrEnum):
    """The thirteen events spec section 14 requires."""

    USER_INVITATION = "user.invitation"
    INTERVIEW_ASSIGNED = "interview.assigned"
    INTERVIEW_SCHEDULED = "interview.scheduled"
    INTERVIEW_RESCHEDULED = "interview.rescheduled"
    INTERVIEW_COMPLETED = "interview.completed"
    TRANSCRIPTION_COMPLETED = "transcription.completed"
    AI_PROCESSING_FAILED = "ai.processing_failed"
    REVIEW_REQUESTED = "review.requested"
    CORRECTION_REQUESTED = "review.correction_requested"
    PRINCIPAL_APPROVED = "review.approved"
    PRINCIPAL_REJECTED = "review.rejected"
    REPORT_READY = "report.ready"
    ACCOUNT_SECURITY = "account.security"


class NotificationChannel(StrEnum):
    IN_APP = "in_app"
    EMAIL = "email"


class NotificationStatus(StrEnum):
    PENDING = "pending"      # queued for a channel that sends asynchronously
    DELIVERED = "delivered"  # in-app notifications are delivered on creation
    FAILED = "failed"
    SUPPRESSED = "suppressed"  # the recipient's preferences turned this event off


class Notification(Base):
    """One notification for one recipient.

    Carries a title and body only. A transcript, a summary or any interview content is
    deliberately NOT stored here: spec section 14 forbids confidential transcripts in
    ordinary notifications, and a notification row is the most widely-read row in the
    system. The resource reference lets an authorised reader open the real record, where
    the normal permission and tenant checks apply.
    """

    __tablename__ = "notifications"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True, index=True
    )
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    event: Mapped[str] = mapped_column(String(64), index=True)
    channel: Mapped[str] = mapped_column(String(32), default=NotificationChannel.IN_APP.value)
    status: Mapped[str] = mapped_column(String(32), default=NotificationStatus.DELIVERED.value, index=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    # Where the notification points. Opening it goes through the normal authorization, so
    # a stale notification cannot become a back door into a record the reader lost access to.
    resource_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resource_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    # Deduplication. The same event for the same recipient and resource collapses to one
    # row, so a retried job cannot notify a principal five times about one submission.
    dedupe_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc, index=True)
    __table_args__ = (
        UniqueConstraint("user_id", "dedupe_key", name="uq_notification_user_dedupe"),
        Index("ix_notification_inbox", "user_id", "read_at", "created_at"),
        Index("ix_notification_retry", "status", "attempts"),
    )


class NotificationPreference(Base):
    """A recipient's choice per event and channel.

    Absence means "send it": a new event type reaches people without every user having to
    opt in first. Security notifications ignore preferences entirely -- see
    services/notifications.py.
    """

    __tablename__ = "notification_preferences"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    event: Mapped[str] = mapped_column(String(64))
    channel: Mapped[str] = mapped_column(String(32))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now_utc, onupdate=now_utc)
    __table_args__ = (
        UniqueConstraint("user_id", "event", "channel", name="uq_notification_pref"),
    )
