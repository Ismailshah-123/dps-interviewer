from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, func, select

from app.api.deps import get_current_user, get_tenant_session, require_roles
from app.db.tenant_session import TenantSession
from app.models.models import (
    Candidate,
    ConsentRecord,
    Interview,
    InterviewForm,
    InterviewReview,
    InterviewStatus,
    InterviewTemplateVersion,
    NotificationEvent,
    Role,
    User,
)
from app.schemas.common import (
    ConsentCreate,
    InterviewCreate,
    InterviewOut,
    InterviewPage,
    InterviewStats,
)
from app.services.audit import record_audit
from app.services.authorization import (
    REVIEW_ROLES,
    REVIEW_VISIBLE_STATUSES,
    assert_interview_access,
)
from app.services.notifications import notify, notify_many, reviewer_recipients
from app.services.workflow import transition

router = APIRouter(prefix="/interviews", tags=["interviews"])

async def get_owned_interview(interview_id: UUID, db: TenantSession, user: User):
    interview = await db.get(Interview, interview_id)
    return assert_interview_access(interview, user)


def _scoped(stmt, user: User, db: TenantSession):
    """Apply tenant scoping first, then the caller's role-based visibility.

    Tenant comes first and unconditionally: a role filter narrows WITHIN an organization
    and is never a substitute for the tenant boundary.
    """
    stmt = stmt.where(db.tenant_clause(Interview))
    if user.role == Role.INTERVIEWER.value:
        return stmt.where(Interview.interviewer_id == user.id)
    if user.role in REVIEW_ROLES:
        return stmt.where(Interview.status.in_(list(REVIEW_VISIBLE_STATUSES)))
    return stmt


async def _decorate(db: TenantSession, interviews: list[Interview]) -> list[InterviewOut]:
    """Attach the candidate reference and consent state the UI needs to label an interview."""
    candidate_ids = {i.candidate_id for i in interviews}
    candidates = {c.id: c for c in (await db.scalars(db.select(Candidate).where(Candidate.id.in_(candidate_ids)))).all()} if candidate_ids else {}
    ids = [i.id for i in interviews]
    consents = {c.interview_id: c.status for c in (await db.scalars(db.select(ConsentRecord).where(ConsentRecord.interview_id.in_(ids)))).all()} if ids else {}
    out = []
    for i in interviews:
        c = candidates.get(i.candidate_id)
        out.append(InterviewOut.model_validate(i).model_copy(update={
            "candidate_reference": c.reference_number if c else None,
            "candidate_name": c.name if c else None,
            "candidate_grade": c.grade if c else None,
            "consent_status": consents.get(i.id),
        }))
    return out


@router.post("", response_model=InterviewOut, status_code=201)
async def create_interview(body: InterviewCreate, db: TenantSession = Depends(get_tenant_session), user: User = Depends(require_roles(Role.ADMIN.value, Role.INTERVIEWER.value))):
    candidate = await db.get(Candidate, body.candidate_id)
    if not candidate: raise HTTPException(status_code=404, detail="Candidate not found")
    if user.role == Role.INTERVIEWER.value and candidate.assigned_interviewer_id not in {None, user.id}:
        raise HTTPException(status_code=403, detail="Candidate is assigned to another interviewer")
    interviewer_id = user.id if user.role == Role.INTERVIEWER.value else candidate.assigned_interviewer_id
    if interviewer_id is None:
        raise HTTPException(status_code=409, detail="An interviewer must be assigned before creating the interview")
    # User is global by design; authority comes from Membership.
    assigned = await db.unscoped().get(User, interviewer_id)
    if not assigned or assigned.role != Role.INTERVIEWER.value or not assigned.is_active:
        raise HTTPException(status_code=409, detail="Assigned interviewer is not active")
    template_id = body.template_version_id
    if not template_id:
        current = await db.scalar(db.select(InterviewTemplateVersion).where(InterviewTemplateVersion.is_current.is_(True)).order_by(InterviewTemplateVersion.created_at.desc()))
        template_id = current.id if current else None
    interview = Interview(candidate_id=candidate.id, interviewer_id=interviewer_id, template_version_id=template_id)
    db.add(interview); await db.flush()
    await record_audit(db, actor_user_id=user.id, action="interview.created", resource_type="interview", resource_id=interview.id)
    # Notified before the commit so that a rolled-back creation cannot leave a
    # notification about an interview that does not exist. notify() never raises, so a
    # notification problem cannot fail the creation either.
    if interviewer_id != user.id:
        await notify(
            db,
            user_id=interviewer_id,
            event=NotificationEvent.INTERVIEW_ASSIGNED.value,
            title="New interview assigned",
            body=f"You have been assigned an interview with {candidate.name}.",
            tenant_id=interview.tenant_id,
            resource_type="interview",
            resource_id=interview.id,
            dedupe_key=f"interview.assigned:{interview.id}",
        )
    await db.commit(); await db.refresh(interview); return (await _decorate(db, [interview]))[0]

@router.get("", response_model=InterviewPage)
async def list_interviews(skip: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                          status: list[str] | None = Query(default=None),
                          candidate_id: UUID | None = None,
                          db: TenantSession = Depends(get_tenant_session), user: User = Depends(get_current_user)):
    base = _scoped(select(Interview), user, db)
    count_base = _scoped(select(func.count(Interview.id)), user, db)
    if status:
        allowed = {x.value for x in InterviewStatus}
        if any(s not in allowed for s in status): raise HTTPException(status_code=400, detail="Invalid interview status")
        base = base.where(Interview.status.in_(status)); count_base = count_base.where(Interview.status.in_(status))
    if candidate_id:
        base = base.where(Interview.candidate_id == candidate_id); count_base = count_base.where(Interview.candidate_id == candidate_id)
    total = int(await db.scalar(count_base) or 0)
    rows = (await db.scalars(base.order_by(Interview.created_at.desc()).offset(skip).limit(limit))).all()
    return {"items": await _decorate(db, list(rows)), "meta": {"total": total, "skip": skip, "limit": limit, "has_more": skip + len(rows) < total}}

@router.get("/stats", response_model=InterviewStats)
async def interview_stats(db: TenantSession = Depends(get_tenant_session), user: User = Depends(get_current_user)):
    """System-wide counts by status, limited to the interviews the caller may see."""
    rows = (await db.execute(_scoped(select(Interview.status, func.count(Interview.id)), user, db).group_by(Interview.status))).all()
    by_status = {status: int(count) for status, count in rows}
    return {"total": sum(by_status.values()), "by_status": by_status}

@router.get("/analytics")
async def interview_analytics(db: TenantSession = Depends(get_tenant_session), user: User = Depends(get_current_user)):
    """Role-scoped dashboard analytics. Staff comparisons are administrator-only."""
    scoped_ids = _scoped(select(Interview.id), user, db).subquery()
    status_rows = (await db.execute(
        _scoped(select(Interview.status, func.count(Interview.id)), user, db)
        .group_by(Interview.status)
    )).all()
    by_status = {status: int(count) for status, count in status_rows}

    candidate_query = _scoped(
        select(func.count(func.distinct(Candidate.id)))
        .join(Interview, Interview.candidate_id == Candidate.id),
        user,
        db,
    )
    total_candidates = int(await db.scalar(candidate_query) or 0)

    grade_rows = (await db.execute(
        _scoped(
            select(Candidate.grade, func.count(func.distinct(Candidate.id)))
            .join(Interview, Interview.candidate_id == Candidate.id),
            user,
            db,
        ).group_by(Candidate.grade)
    )).all()
    by_grade = [{"grade": grade or "Unspecified", "count": int(count)} for grade, count in grade_rows]

    cutoff = datetime.now(UTC) - timedelta(days=29)
    daily_rows = (await db.execute(
        _scoped(
            select(func.date(Interview.created_at), func.count(Interview.id))
            .where(Interview.created_at >= cutoff),
            user,
            db,
        ).group_by(func.date(Interview.created_at)).order_by(func.date(Interview.created_at))
    )).all()
    daily_activity = [{"date": day.isoformat() if hasattr(day, "isoformat") else str(day), "interviews": int(count)} for day, count in daily_rows]

    review_rows = (await db.execute(
        select(InterviewReview.action, func.count(InterviewReview.id))
        .join(Interview, Interview.id == InterviewReview.interview_id)
        .where(Interview.id.in_(select(scoped_ids.c.id)))
        .group_by(InterviewReview.action)
    )).all()
    review_actions = {action: int(count) for action, count in review_rows}

    interviewer_performance = []
    if user.role == Role.ADMIN.value:
        staff_rows = (await db.execute(
            select(
                User.id,
                User.full_name,
                func.count(Interview.id),
                func.sum(case((Interview.status == InterviewStatus.SUBMITTED.value, 1), else_=0)),
                func.sum(case((Interview.status == InterviewStatus.CORRECTION_REQUESTED.value, 1), else_=0)),
                func.sum(case((Interview.status == InterviewStatus.FINALIZED.value, 1), else_=0)),
            )
            .join(Interview, Interview.interviewer_id == User.id)
            # Not routed through _scoped, so the tenant predicate is applied directly.
            .where(db.tenant_clause(Interview))
            .where(User.role == Role.INTERVIEWER.value)
            .group_by(User.id, User.full_name)
            .order_by(func.count(Interview.id).desc())
        )).all()
        interviewer_performance = [
            {
                "interviewer_id": str(staff_id),
                "name": name,
                "total_interviews": int(total or 0),
                "submitted": int(submitted or 0),
                "corrections_requested": int(corrections or 0),
                "finalized": int(finalized or 0),
            }
            for staff_id, name, total, submitted, corrections, finalized in staff_rows
        ]

    return {
        "total_interviews": sum(by_status.values()),
        "total_candidates": total_candidates,
        "by_status": by_status,
        "by_grade": by_grade,
        "daily_activity": daily_activity,
        "review_actions": review_actions,
        "interviewer_performance": interviewer_performance,
        "scope": "system" if user.role == Role.ADMIN.value else "review_queue" if user.role in REVIEW_ROLES else "assigned",
    }


@router.get("/{interview_id}", response_model=InterviewOut)
async def get_interview(interview_id: UUID, db: TenantSession = Depends(get_tenant_session), user: User = Depends(get_current_user)):
    return (await _decorate(db, [await get_owned_interview(interview_id, db, user)]))[0]

@router.post("/{interview_id}/consent")
async def consent(interview_id: UUID, body: ConsentCreate, db: TenantSession = Depends(get_tenant_session), user: User = Depends(require_roles(Role.ADMIN.value, Role.INTERVIEWER.value))):
    interview = await get_owned_interview(interview_id, db, user)
    if interview.interviewer_id != user.id and user.role != Role.ADMIN.value: raise HTTPException(status_code=403, detail="Only assigned interviewer can confirm consent")
    if not body.confirmed:
        raise HTTPException(status_code=400, detail="Required recording consent was not confirmed")
    existing = await db.scalar(db.select(ConsentRecord).where(ConsentRecord.interview_id == interview.id))
    if existing:
        existing.status="confirmed"
        existing.notice_version=body.notice_version
        existing.confirmed_by=user.id
        existing.confirmed_at=datetime.now(UTC)
        existing.withdrawn_at=None
    else: db.add(ConsentRecord(interview_id=interview.id, status="confirmed", notice_version=body.notice_version, confirmed_by=user.id))
    await record_audit(db, actor_user_id=user.id, action="consent.confirmed", resource_type="interview", resource_id=interview.id, metadata={"notice_version": body.notice_version})
    await db.commit(); return {"status":"confirmed"}

@router.post("/{interview_id}/consent/withdraw")
async def withdraw_consent(interview_id: UUID, db: TenantSession = Depends(get_tenant_session), user: User = Depends(require_roles(Role.ADMIN.value, Role.INTERVIEWER.value))):
    interview = await get_owned_interview(interview_id, db, user)
    consent = await db.scalar(db.select(ConsentRecord).where(ConsentRecord.interview_id == interview.id))
    if not consent or consent.status != "confirmed":
        raise HTTPException(status_code=404, detail="Confirmed consent not found")
    consent.status = "withdrawn"
    consent.withdrawn_at = datetime.now(UTC)
    if interview.status in {InterviewStatus.RECORDING.value, InterviewStatus.DRAFT.value}:
        interview.status = InterviewStatus.CANCELLED.value
    await record_audit(db, actor_user_id=user.id, action="consent.withdrawn", resource_type="interview", resource_id=interview.id)
    await db.commit()
    return {"status": "withdrawn", "interview_status": interview.status}


@router.post("/{interview_id}/recording-start")
async def recording_start(interview_id: UUID, db: TenantSession = Depends(get_tenant_session), user: User = Depends(require_roles(Role.ADMIN.value, Role.INTERVIEWER.value))):
    interview = await get_owned_interview(interview_id, db, user)
    consent = await db.scalar(db.select(ConsentRecord).where(ConsentRecord.interview_id == interview.id, ConsentRecord.status == "confirmed", ConsentRecord.withdrawn_at.is_(None)))
    if not consent: raise HTTPException(status_code=400, detail="Recording consent is required")
    if interview.status == InterviewStatus.RECORDING.value:
        return {"status": interview.status}  # idempotent: the browser may retry after a reload
    transition(interview, InterviewStatus.RECORDING.value)
    await record_audit(db, actor_user_id=user.id, action="recording.started", resource_type="interview", resource_id=interview.id)
    await db.commit(); return {"status": interview.status}


@router.post("/{interview_id}/submit", response_model=InterviewOut)
async def submit(interview_id: UUID, db: TenantSession = Depends(get_tenant_session), user: User = Depends(require_roles(Role.INTERVIEWER.value))):
    interview = await get_owned_interview(interview_id, db, user)
    if interview.status not in {InterviewStatus.NEEDS_REVIEW.value, InterviewStatus.CORRECTION_REQUESTED.value}:
        raise HTTPException(status_code=409, detail="Interview must be awaiting interviewer review or correction before submission")
    form = await db.scalar(db.select(InterviewForm).where(InterviewForm.interview_id == interview.id))
    if not form: raise HTTPException(status_code=409, detail="Interview form is not ready")
    # Submission is an interview-level confirmation. Individual AI draft fields may
    # remain unconfirmed; the interviewer reviews the form and conversation as a whole.
    resubmission = interview.status == InterviewStatus.CORRECTION_REQUESTED.value
    if resubmission:
        transition(interview, InterviewStatus.NEEDS_REVIEW.value)
        form.version_number += 1
    transition(interview, InterviewStatus.SUBMITTED.value)
    interview.submitted_at = datetime.now(UTC)
    await record_audit(
        db,
        actor_user_id=user.id,
        action='interview.resubmitted' if resubmission else 'interview.submitted',
        resource_type='interview',
        resource_id=interview.id,
        metadata={"approval_scope": "whole_interview", "form_revision": form.version_number},
    )
    candidate = await db.get(Candidate, interview.candidate_id)
    candidate_name = candidate.name if candidate else "a candidate"
    await notify_many(
        db,
        user_ids=await reviewer_recipients(db, interview.tenant_id),
        event=NotificationEvent.REVIEW_REQUESTED.value,
        title="Interview awaiting review",
        body=f"{user.full_name} submitted the interview with {candidate_name} for review.",
        tenant_id=interview.tenant_id,
        resource_type="interview",
        resource_id=interview.id,
        # The form revision is part of the key: a resubmission after a correction is a
        # genuinely new thing to review, and must notify again.
        dedupe_key=f"review.requested:{interview.id}:{form.version_number}",
    )
    await db.commit(); await db.refresh(interview); return (await _decorate(db, [interview]))[0]
