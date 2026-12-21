"""Notification delivery (spec section 14).

The governing rule is the last line of section 14: "Do not let notification failure block
core interview operations." Everything here is built so that a notification problem
degrades to a MISSING NOTIFICATION, never to a failed interview, a lost recording or a
rolled-back approval.

That rule shapes three decisions:

  notify() never raises. It catches everything, logs it, and returns None. A caller cannot
  accidentally make a notification mandatory, because there is no failure for them to
  propagate.

  notify() never commits. It adds to the caller's session and lets the caller's own
  transaction decide. A notification about an approval that was then rolled back would be
  worse than no notification.

  Deduplication is a database constraint, not a lookup. A retried background job will try
  to notify again; uq_notification_user_dedupe collapses it to one row rather than relying
  on the service remembering.

Content rule: a notification carries a title, a short body and a resource REFERENCE. It
never carries transcript text, summary text or candidate assessment detail. Section 14
forbids confidential transcripts in ordinary notifications, and the notification table is
the most widely-read table in the system -- every recipient reads their own rows, and an
email channel would copy them off the platform entirely. Opening the reference goes
through the normal permission and tenant checks, so a stale notification cannot become a
back door into a record the reader has since lost access to.
"""

import logging
from collections.abc import Iterable
from typing import TYPE_CHECKING, TypeAlias, Union
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import (
    Notification,
    NotificationChannel,
    NotificationEvent,
    NotificationPreference,
    NotificationStatus,
    now_utc,
)

if TYPE_CHECKING:
    from app.db.tenant_session import TenantSession

# Routers hold a TenantSession, workers hold a plain AsyncSession, and both are valid
# here: a notification is addressed to a user id that the caller has already authorised,
# so it needs no tenant scoping of its own. TenantSession is not a subclass of
# AsyncSession -- it wraps one -- so without this alias every tenant-scoped caller is a
# type error. (record_audit has the same gap and is still annotated AsyncSession; those
# errors are in the pre-existing mypy backlog. New code should not add to it.)
SessionLike: TypeAlias = Union[AsyncSession, "TenantSession"]


logger = logging.getLogger(__name__)

# Security notifications ignore preferences. Someone who has turned off notifications has
# not consented to being kept in the dark about a password reset or a new session on their
# account, and an attacker who gains access must not be able to silence the warning by
# flipping a preference.
ALWAYS_DELIVER = frozenset({NotificationEvent.ACCOUNT_SECURITY.value})


async def is_enabled(
    db: SessionLike, user_id: UUID, event: str, channel: str = NotificationChannel.IN_APP.value
) -> bool:
    """Whether this recipient wants this event on this channel.

    Absence means YES. A new event type then reaches people without every existing user
    having to opt in first, which is the behaviour an institution expects -- the surprising
    failure is a missing notification, not an extra one.
    """
    if event in ALWAYS_DELIVER:
        return True
    preference = await db.scalar(
        select(NotificationPreference).where(
            NotificationPreference.user_id == user_id,
            NotificationPreference.event == event,
            NotificationPreference.channel == channel,
        )
    )
    return True if preference is None else bool(preference.enabled)


async def notify(
    db: SessionLike,
    *,
    user_id: UUID,
    event: str,
    title: str,
    body: str,
    tenant_id: UUID | None = None,
    resource_type: str | None = None,
    resource_id: str | UUID | None = None,
    dedupe_key: str | None = None,
    channel: str = NotificationChannel.IN_APP.value,
) -> Notification | None:
    """Queue one in-app notification. Never raises, never commits.

    Returns the Notification, or None if it was suppressed by preference, deduplicated, or
    failed for any reason at all. The caller is not expected to check the return value.
    """
    try:
        if not await is_enabled(db, user_id, event, channel):
            logger.debug(
                "notification_suppressed_by_preference",
                extra={"event": "notification.suppressed", "notification_event": event},
            )
            return None

        if dedupe_key is not None:
            existing = await db.scalar(
                select(Notification).where(
                    Notification.user_id == user_id,
                    Notification.dedupe_key == dedupe_key,
                )
            )
            if existing is not None:
                # Expected, not exceptional: a retried job reaching the same point again.
                logger.debug(
                    "notification_deduplicated",
                    extra={"event": "notification.deduplicated", "dedupe_key": dedupe_key},
                )
                return existing

        notification = Notification(
            tenant_id=tenant_id,
            user_id=user_id,
            event=event,
            channel=channel,
            # In-app notifications are delivered the moment they are stored; there is no
            # separate send step that could fail later.
            status=NotificationStatus.DELIVERED.value
            if channel == NotificationChannel.IN_APP.value
            else NotificationStatus.PENDING.value,
            title=title[:200],
            body=body,
            resource_type=resource_type,
            resource_id=str(resource_id) if resource_id is not None else None,
            dedupe_key=dedupe_key,
            delivered_at=now_utc() if channel == NotificationChannel.IN_APP.value else None,
            attempts=1 if channel == NotificationChannel.IN_APP.value else 0,
        )
        db.add(notification)
        await db.flush()
        return notification

    except Exception:
        # Deliberately broad. A notification is never worth failing an interview for, and
        # a narrower except would let an unanticipated error reach the caller -- which is
        # exactly the outcome section 14 forbids.
        logger.exception(
            "notification_failed",
            extra={"event": "notification.failed", "notification_event": event, "user_id": str(user_id)},
        )
        return None


async def notify_many(
    db: SessionLike,
    *,
    user_ids: Iterable[UUID],
    event: str,
    title: str,
    body: str,
    tenant_id: UUID | None = None,
    resource_type: str | None = None,
    resource_id: str | UUID | None = None,
    dedupe_key: str | None = None,
) -> list[Notification]:
    """Notify several recipients. One recipient failing does not stop the rest.

    The dedupe key is per recipient, since the uniqueness constraint is
    (user_id, dedupe_key) -- the same logical event legitimately produces one row for each
    person it concerns.
    """
    created: list[Notification] = []
    for user_id in user_ids:
        notification = await notify(
            db,
            user_id=user_id,
            event=event,
            title=title,
            body=body,
            tenant_id=tenant_id,
            resource_type=resource_type,
            resource_id=resource_id,
            dedupe_key=dedupe_key,
        )
        if notification is not None:
            created.append(notification)
    return created


async def unread_count(db: SessionLike, user_id: UUID) -> int:
    from sqlalchemy import func

    return int(
        await db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.user_id == user_id, Notification.read_at.is_(None))
        )
        or 0
    )


async def reviewer_recipients(db: SessionLike, tenant_id: UUID | None) -> list[UUID]:
    """Everyone who can act on a review queue in this tenant.

    Resolved from Membership, not from User.role: role is the legacy global column that
    Phase 4 drops, and authority in the multi-tenant model comes from membership of an
    organization. A principal at one school must not be notified about another school's
    queue, which is exactly what reading the global column would do.
    """
    from app.models.models import Membership, OrgRole

    if tenant_id is None:
        return []
    rows = await db.scalars(
        select(Membership.user_id).where(
            Membership.organization_id == tenant_id,
            Membership.is_active.is_(True),
            Membership.role.in_(
                [OrgRole.PRINCIPAL.value, OrgRole.SCHOOL_ADMIN.value, OrgRole.REVIEWER.value]
            ),
        )
    )
    # A person holding two roles in one school appears twice; dict preserves order.
    return list(dict.fromkeys(rows.all()))
