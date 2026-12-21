"""In-app notification inbox (spec section 14)."""

from typing import Any, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.models import (
    Notification,
    NotificationChannel,
    NotificationEvent,
    NotificationPreference,
    User,
    now_utc,
)
from app.services.notifications import unread_count

router = APIRouter(prefix="/notifications", tags=["notifications"])


class PreferenceUpdate(BaseModel):
    event: str
    channel: str = NotificationChannel.IN_APP.value
    enabled: bool


class MarkRead(BaseModel):
    ids: list[UUID] = Field(default_factory=list, max_length=200)


def _out(notification: Notification) -> dict:
    return {
        "id": str(notification.id),
        "event": notification.event,
        "title": notification.title,
        "body": notification.body,
        "resource_type": notification.resource_type,
        "resource_id": notification.resource_id,
        "status": notification.status,
        "read_at": notification.read_at,
        "created_at": notification.created_at,
    }


@router.get("")
async def list_notifications(
    unread_only: bool = Query(False),
    skip: int = Query(0, ge=0),
    limit: int = Query(30, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The caller's own notifications.

    Scoped to the authenticated user rather than a tenant: a notification belongs to a
    person, and nobody -- administrator included -- reads someone else's inbox. There is
    deliberately no endpoint that takes a user id.
    """
    where = [Notification.user_id == user.id]
    if unread_only:
        where.append(Notification.read_at.is_(None))

    total = int(await db.scalar(select(func.count()).select_from(Notification).where(*where)) or 0)
    rows = (
        await db.scalars(
            select(Notification)
            .where(*where)
            .order_by(Notification.created_at.desc())
            .offset(skip)
            .limit(limit)
        )
    ).all()

    return {
        "items": [_out(n) for n in rows],
        "meta": {"total": total, "skip": skip, "limit": limit, "has_more": skip + len(rows) < total},
        "unread": await unread_count(db, user.id),
    }


@router.get("/unread-count")
async def get_unread_count(
    db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    """Cheap enough for the navigation badge to poll."""
    return {"unread": await unread_count(db, user.id)}


@router.post("/read")
async def mark_read(
    body: MarkRead,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Mark notifications read. An empty list marks all of them.

    The user_id predicate is what makes an id from someone else's inbox a no-op rather
    than an error: reporting "not found" would confirm the notification exists.
    """
    stmt = update(Notification).where(
        Notification.user_id == user.id, Notification.read_at.is_(None)
    )
    if body.ids:
        stmt = stmt.where(Notification.id.in_(body.ids))
    result = cast("CursorResult[Any]", await db.execute(stmt.values(read_at=now_utc())))
    await db.commit()
    return {"marked": result.rowcount or 0, "unread": await unread_count(db, user.id)}


@router.get("/preferences")
async def list_preferences(
    db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    """Every event with the caller's choice.

    An event with no stored row is reported as enabled, which is what the service does:
    absence means send it, so a new event type reaches people without an opt-in.
    """
    rows = (
        await db.scalars(
            select(NotificationPreference).where(NotificationPreference.user_id == user.id)
        )
    ).all()
    stored = {(p.event, p.channel): p.enabled for p in rows}
    return {
        "items": [
            {
                "event": event.value,
                "channel": NotificationChannel.IN_APP.value,
                "enabled": stored.get((event.value, NotificationChannel.IN_APP.value), True),
                # Security notifications cannot be switched off; the interface should show
                # the control as locked rather than letting it be set and ignored.
                "locked": event.value == NotificationEvent.ACCOUNT_SECURITY.value,
            }
            for event in NotificationEvent
        ]
    }


@router.put("/preferences")
async def update_preference(
    body: PreferenceUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if body.event not in {e.value for e in NotificationEvent}:
        raise HTTPException(status_code=400, detail="Unknown notification event")
    if body.channel not in {c.value for c in NotificationChannel}:
        raise HTTPException(status_code=400, detail="Unknown notification channel")
    if body.event == NotificationEvent.ACCOUNT_SECURITY.value and not body.enabled:
        # An attacker with a session must not be able to silence the warning about it.
        raise HTTPException(
            status_code=400, detail="Account security notifications cannot be switched off"
        )

    existing = await db.scalar(
        select(NotificationPreference).where(
            NotificationPreference.user_id == user.id,
            NotificationPreference.event == body.event,
            NotificationPreference.channel == body.channel,
        )
    )
    if existing is None:
        existing = NotificationPreference(
            user_id=user.id, event=body.event, channel=body.channel, enabled=body.enabled
        )
        db.add(existing)
    else:
        existing.enabled = body.enabled
    await db.commit()
    return {"event": body.event, "channel": body.channel, "enabled": body.enabled}
