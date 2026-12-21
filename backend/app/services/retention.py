"""Recording retention purge.

Previously this module constructed LocalPrivateStorage() directly while ignoring the
STORAGE_PROVIDER setting and the get_storage() factory. With STORAGE_PROVIDER=r2 -- the
production configuration -- the purge deleted the database rows but asked LOCAL disk to
delete the objects, so every recording stayed in the R2 bucket with the only record of
its existence removed. Confidential audio outliving its retention window with nothing
left pointing at it is the opposite of what a retention policy is for, and the endpoint
reported those recordings as deleted.

The purge now routes through get_storage(), confirms each object is really gone before
dropping its row, records an audit event per deletion, and reports failures instead of
swallowing them.
"""

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.models import Recording
from app.services.audit import record_audit
from app.services.storage.factory import get_storage

logger = logging.getLogger(__name__)


async def purge_old_recordings(dry_run: bool = True, actor_user_id: UUID | None = None) -> dict:
    """Delete recordings past the retention window.

    A row is removed only once its stored object is confirmed absent, so a storage
    outage can never silently orphan audio. Returns a per-recording report.
    """
    cutoff = datetime.now(UTC) - timedelta(days=settings.retention_days)
    storage = get_storage()

    deleted = 0
    already_missing = 0
    failed: list[dict] = []

    async with SessionLocal() as db:
        rows = (await db.scalars(select(Recording).where(Recording.created_at < cutoff))).all()

        for recording in rows:
            key = recording.storage_key

            try:
                present = storage.exists(key)
            except Exception as exc:
                # Cannot establish the object's state, so leave the row alone.
                logger.exception(
                    "retention_existence_check_failed",
                    extra={"event": "retention.existence_check_failed", "storage_key": key},
                )
                failed.append({"recording_id": str(recording.id), "storage_key": key,
                               "stage": "exists", "error": type(exc).__name__})
                continue

            if not present:
                already_missing += 1

            if dry_run:
                continue

            if present:
                try:
                    storage.delete(key)
                except Exception as exc:
                    logger.exception(
                        "retention_object_delete_failed",
                        extra={"event": "retention.object_delete_failed", "storage_key": key},
                    )
                    failed.append({"recording_id": str(recording.id), "storage_key": key,
                                   "stage": "delete", "error": type(exc).__name__})
                    continue

                # Deletion must be verified, not assumed: dropping the row while the
                # object survives is exactly the failure this module used to cause.
                try:
                    if storage.exists(key):
                        failed.append({"recording_id": str(recording.id), "storage_key": key,
                                       "stage": "verify", "error": "object still present after delete"})
                        continue
                except Exception as exc:
                    failed.append({"recording_id": str(recording.id), "storage_key": key,
                                   "stage": "verify", "error": type(exc).__name__})
                    continue

            await record_audit(
                db,
                actor_user_id=actor_user_id,
                action="recording.retention_deleted",
                resource_type="recording",
                resource_id=recording.id,
                metadata={
                    "interview_id": str(recording.interview_id),
                    "storage_key": key,
                    "storage_provider": settings.storage_provider,
                    "retention_days": settings.retention_days,
                    "created_at": recording.created_at.isoformat(),
                    "object_was_present": present,
                },
            )
            await db.delete(recording)
            deleted += 1

        if not dry_run:
            await db.commit()

    return {
        "cutoff": cutoff.isoformat(),
        "storage_provider": settings.storage_provider,
        "retention_days": settings.retention_days,
        "candidates": len(rows),
        "deleted": deleted,
        "already_missing": already_missing,
        "failed": failed,
        "dry_run": dry_run,
    }
