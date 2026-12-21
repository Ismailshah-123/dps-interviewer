from datetime import UTC
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_

from app.api.deps import get_current_user, get_tenant_session
from app.db.tenant_session import TenantSession
from app.models.models import Candidate, Role, User
from app.schemas.common import CandidateCreate, CandidateOut, CandidatePage, CandidateUpdate
from app.services.authorization import REVIEW_ROLES

router = APIRouter(prefix="/candidates", tags=["candidates"])

def can_access(candidate: Candidate, user: User):
    return user.role == Role.ADMIN.value or candidate.assigned_interviewer_id == user.id or user.role in REVIEW_ROLES

def datetime_now():
    from datetime import datetime
    return datetime.now(UTC)

@router.post("", response_model=CandidateOut, status_code=201)
async def create(body: CandidateCreate, db: TenantSession = Depends(get_tenant_session), user: User = Depends(get_current_user)):
    if user.role not in {Role.ADMIN.value, Role.INTERVIEWER.value}:
        raise HTTPException(status_code=403, detail="Only administrators and interviewers can create candidates")
    if body.assigned_interviewer_id:
        # User is global by design; authority comes from Membership.
        assigned = await db.unscoped().get(User, body.assigned_interviewer_id)
        if not assigned or assigned.role != Role.INTERVIEWER.value or not assigned.is_active:
            raise HTTPException(status_code=400, detail="Assigned user must be an active interviewer")
    ref = f"DPS-{datetime_now().strftime('%Y%m%d')}-{str(__import__('uuid').uuid4()).replace('-', '')[:8].upper()}"
    candidate = Candidate(reference_number=ref, name=body.name, application_reference=body.application_reference,
                          grade=body.grade, interview_datetime=body.interview_datetime,
                          assigned_interviewer_id=body.assigned_interviewer_id or user.id,
                          metadata_json=body.metadata, created_by=user.id)
    db.add(candidate)
    await db.commit(); await db.refresh(candidate)
    return candidate

@router.get("", response_model=CandidatePage)
async def list_candidates(q: str | None = Query(default=None, max_length=100),
                          skip: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                          db: TenantSession = Depends(get_tenant_session), user: User = Depends(get_current_user)):
    # db.select() and db.count() both apply the tenant filter, so this endpoint never
    # hand-writes one and cannot forget it.
    base = db.select(Candidate)
    filters = []
    if user.role == Role.INTERVIEWER.value:
        filters.append(Candidate.assigned_interviewer_id == user.id)
    if q:
        pattern = f"%{q}%"
        filters.append(or_(Candidate.name.ilike(pattern), Candidate.reference_number.ilike(pattern), Candidate.application_reference.ilike(pattern)))
    if filters:
        base = base.where(*filters)
    total = await db.count(Candidate, *filters)
    rows = (await db.scalars(base.order_by(Candidate.created_at.desc()).offset(skip).limit(limit))).all()
    return {"items": list(rows), "meta": {"total": total, "skip": skip, "limit": limit, "has_more": skip + len(rows) < total}}

@router.get("/{candidate_id}", response_model=CandidateOut)
async def get_candidate(candidate_id: UUID, db: TenantSession = Depends(get_tenant_session), user: User = Depends(get_current_user)):
    candidate = await db.get(Candidate, candidate_id)
    if not candidate or not can_access(candidate, user): raise HTTPException(status_code=404, detail="Candidate not found")
    return candidate

@router.patch("/{candidate_id}", response_model=CandidateOut)
async def update_candidate(candidate_id: UUID, body: CandidateUpdate, db: TenantSession = Depends(get_tenant_session), user: User = Depends(get_current_user)):
    candidate = await db.get(Candidate, candidate_id)
    if not candidate or not can_access(candidate, user): raise HTTPException(status_code=404, detail="Candidate not found")
    if user.role in REVIEW_ROLES: raise HTTPException(status_code=403, detail="Reviewers and principals cannot edit candidates")
    if body.assigned_interviewer_id:
        # User is global by design; authority comes from Membership.
        assigned = await db.unscoped().get(User, body.assigned_interviewer_id)
        if not assigned or assigned.role != Role.INTERVIEWER.value or not assigned.is_active:
            raise HTTPException(status_code=400, detail="Assigned user must be an active interviewer")
    if user.role == Role.INTERVIEWER.value and body.assigned_interviewer_id not in {None, user.id}:
        raise HTTPException(status_code=403, detail="Interviewers may only assign candidates to themselves")
    values = body.model_dump(exclude_unset=True)
    for field in ("name", "application_reference", "grade", "interview_datetime", "assigned_interviewer_id"):
        if field in values:
            setattr(candidate, field, values[field])
    if "metadata" in values:
        candidate.metadata_json = values["metadata"] or {}
    await db.commit(); await db.refresh(candidate)
    return candidate
