from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_current_user, get_tenant_session, require_roles
from app.db.tenant_session import TenantSession
from app.models.models import (
    Interview,
    InterviewReview,
    InterviewStatus,
    NotificationEvent,
    User,
)
from app.schemas.common import ReviewCreate, ReviewOut
from app.services.audit import record_audit
from app.services.authorization import REVIEW_ROLES, assert_interview_access
from app.services.notifications import notify
from app.services.pdf.archive import create_final_interview_pdf
from app.services.workflow import transition

router = APIRouter(prefix="/reviews", tags=["reviews"])

REVIEWABLE = {
    InterviewStatus.SUBMITTED.value,
    InterviewStatus.PRINCIPAL_REVIEW.value,
    InterviewStatus.CORRECTION_REQUESTED.value,
    InterviewStatus.REVIEWED.value,
}

@router.get("/{interview_id}", response_model=list[ReviewOut])
async def review_history(interview_id: UUID, db: TenantSession = Depends(get_tenant_session), user: User = Depends(get_current_user)):
    assert_interview_access(await db.get(Interview, interview_id), user)
    rows = (await db.execute(
        db.select(InterviewReview)
        .add_columns(User.full_name)
        .join(User, User.id == InterviewReview.reviewer_id)
        .where(InterviewReview.interview_id == interview_id)
        .order_by(InterviewReview.created_at.asc())
    )).all()
    return [
        {
            "id": review.id,
            "interview_id": review.interview_id,
            "reviewer_id": review.reviewer_id,
            "reviewer_name": reviewer_name,
            "action": review.action,
            "remarks": review.remarks,
            "recommendation": review.recommendation,
            "status_from": review.status_from,
            "status_to": review.status_to,
            "created_at": review.created_at,
        }
        for review, reviewer_name in rows
    ]


@router.post("/{interview_id}")
async def review(
    interview_id: UUID,
    body: ReviewCreate,
    db: TenantSession = Depends(get_tenant_session),
    user: User = Depends(require_roles(*REVIEW_ROLES)),
):
    interview = await db.get(Interview, interview_id)
    if not interview:
        raise HTTPException(status_code=404, detail="Interview not found")
    # Apply the same queue visibility rules to mutations as to review-history reads.
    interview = assert_interview_access(interview, user)
    if interview.status not in REVIEWABLE:
        raise HTTPException(status_code=409, detail=f"Interview is not reviewable in status {interview.status}")

    # 'review' is intentionally a two-step lifecycle operation:
    # submitted -> principal_review -> reviewed.
    if body.action == "review":
        if interview.status == InterviewStatus.SUBMITTED.value:
            target = InterviewStatus.PRINCIPAL_REVIEW.value
        elif interview.status == InterviewStatus.PRINCIPAL_REVIEW.value:
            # Principal approval applies to the complete interview record, not each field.
            target = InterviewStatus.REVIEWED.value
        else:
            raise HTTPException(status_code=409, detail="Interview must be submitted or in principal review")
    elif body.action == "request_correction":
        if interview.status != InterviewStatus.PRINCIPAL_REVIEW.value:
            raise HTTPException(status_code=409, detail="Corrections can only be requested during principal review")
        if not body.remarks:
            raise HTTPException(status_code=422, detail="Correction remarks are required")
        target = InterviewStatus.CORRECTION_REQUESTED.value
    elif body.action == "finalize":
        if interview.status != InterviewStatus.REVIEWED.value:
            raise HTTPException(status_code=409, detail="Interview must be reviewed before finalization")
        target = InterviewStatus.FINALIZED.value
    else:
        raise HTTPException(status_code=422, detail="Unsupported review action")

    previous_status = interview.status
    transition(interview, target)
    db.add(InterviewReview(
        interview_id=interview.id,
        reviewer_id=user.id,
        action=body.action,
        remarks=body.remarks,
        recommendation=body.recommendation,
        status_from=previous_status,
        status_to=target,
    ))
    if body.action == "finalize":
        try:
            await create_final_interview_pdf(db, interview, user)
        except ValueError as exc:
            await db.rollback()
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except Exception as exc:
            await db.rollback()
            await record_audit(
                db,
                actor_user_id=user.id,
                action="document.archive_failed",
                resource_type="interview",
                resource_id=interview.id,
                metadata={"reason": type(exc).__name__},
            )
            await db.commit()
            raise HTTPException(status_code=502, detail="Interview finalization could not archive its PDF. The operation was rolled back; an administrator can retry archival from Storage Library.") from exc
    await record_audit(
        db,
        actor_user_id=user.id,
        action=f"review.{body.action}",
        resource_type="interview",
        resource_id=interview.id,
        metadata={"from_status": previous_status, "to_status": target, "recommendation": body.recommendation},
    )

    # Tell the interviewer what the review decided. Only the outcome and, for a
    # correction, the remarks the reviewer wrote FOR them -- never the AI summary or
    # assessment content, which section 14 keeps out of notifications.
    #
    # The event is chosen from the status actually reached, not from body.action: the
    # same "review" action means "passed to the principal" from submitted and "approved"
    # from principal_review, and only the target distinguishes them.
    outcome: tuple[str, str, str] | None = None
    if target == InterviewStatus.REVIEWED.value:
        outcome = (
            NotificationEvent.PRINCIPAL_APPROVED.value,
            "Interview approved",
            f"{user.full_name} approved your interview record.",
        )
    elif target == InterviewStatus.CORRECTION_REQUESTED.value:
        outcome = (
            NotificationEvent.CORRECTION_REQUESTED.value,
            "Corrections requested",
            f"{user.full_name} asked for corrections: {body.remarks}",
        )
    elif target == InterviewStatus.FINALIZED.value:
        outcome = (
            NotificationEvent.REPORT_READY.value,
            "Interview report ready",
            "The interview has been finalized and its report is available.",
        )

    if outcome is not None and interview.interviewer_id != user.id:
        event, title, body_text = outcome
        await notify(
            db,
            user_id=interview.interviewer_id,
            event=event,
            title=title,
            body=body_text,
            tenant_id=interview.tenant_id,
            resource_type="interview",
            resource_id=interview.id,
            # Keyed on the transition, so a retried request cannot notify twice while a
            # genuine later transition still gets through.
            dedupe_key=f"{event}:{interview.id}:{previous_status}->{target}",
        )

    await db.commit()
    return {"status": interview.status, "action": body.action}
