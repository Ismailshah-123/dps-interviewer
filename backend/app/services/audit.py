from uuid import UUID

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.request_context import correlation_id as request_correlation_id
from app.models.models import AuditEvent


async def record_audit(db: AsyncSession, *, actor_user_id: UUID | None, action: str, resource_type: str, resource_id: str | UUID | None = None, correlation_id: str | None = None, metadata: dict | None = None, commit: bool = False):
    event = AuditEvent(actor_user_id=actor_user_id, action=action, resource_type=resource_type, resource_id=str(resource_id) if resource_id else None, correlation_id=correlation_id or request_correlation_id.get(), metadata_json=metadata or {})
    db.add(event)
    if commit:
        await db.commit()
    return event


class AuditEventImmutable(RuntimeError):
    """Raised when code attempts to change or remove an audit record."""


@event.listens_for(Session, "before_flush")
def _block_audit_mutation(session, _flush_context, _instances):
    """Refuse to flush an update or delete of an audit record.

    Second layer behind the database triggers in migration c1d2e3f40004. The triggers are
    the real guarantee, because they hold for every path to the database; this exists so
    the failure is a clear Python error at the point of the mistake rather than an opaque
    constraint violation, and so the rule still applies on a schema built by
    metadata.create_all (which the test suite uses) where the triggers are absent.

    INSERT is untouched. Appending is the whole purpose of the table.
    """
    for instance in session.dirty:
        if isinstance(instance, AuditEvent) and session.is_modified(instance):
            raise AuditEventImmutable(
                "audit_events is append-only: an audit record cannot be modified"
            )
    for instance in session.deleted:
        if isinstance(instance, AuditEvent):
            raise AuditEventImmutable(
                "audit_events is append-only: an audit record cannot be deleted"
            )
