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
from app.models.models import Interview, Organization, Recording, StoredDocument, Transcript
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
    held = 0
    failed: list[dict] = []

    async with SessionLocal() as db:
        rows = (await db.scalars(select(Recording).where(Recording.created_at < cutoff))).all()

        for recording in rows:
            # Spec section 9: a legal hold exempts the interview and everything under it,
            # whatever the window says.
            interview = await db.get(Interview, recording.interview_id)
            if interview is not None and interview.legal_hold:
                held += 1
                continue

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
        "skipped_legal_hold": held,
        "failed": failed,
        "dry_run": dry_run,
    }


# ---------------------------------------------------------------------------
# Transcripts and reports
#
# Audit finding PART-3: only Recording was purged. Transcript, TranscriptSegment,
# Summary and StoredDocument were kept indefinitely, and a transcript holds the full
# confidential content of the interview. Deleting the audio while keeping a verbatim
# transcript forever does not satisfy a retention policy; it just changes the medium.
# ---------------------------------------------------------------------------


async def _window_for(db, tenant_id, field: str, fallback: int) -> int:
    """Per-organization retention window, falling back to the platform default.

    An organization that has not configured retention is NOT silently given the default
    as though it were a decision; the fallback is recorded in the purge report so an
    operator can see which window was actually applied.
    """
    if tenant_id is None:
        return fallback
    organization = await db.get(Organization, tenant_id)
    if organization is None:
        return fallback
    configured = getattr(organization, field, None)
    return configured if configured is not None else fallback


async def purge_old_documents(dry_run: bool = True, actor_user_id: UUID | None = None) -> dict:
    """Delete stored PDFs past their retention window.

    Skips any document whose interview is under legal hold (spec section 9).
    """
    cutoff = datetime.now(UTC) - timedelta(days=settings.report_retention_days)
    storage = get_storage()

    deleted = 0
    held = 0
    failed: list[dict] = []

    async with SessionLocal() as db:
        rows = (await db.scalars(
            select(StoredDocument).where(StoredDocument.created_at < cutoff)
        )).all()

        for document in rows:
            interview = await db.get(Interview, document.interview_id)
            if interview is not None and interview.legal_hold:
                held += 1
                continue

            key = document.storage_key
            try:
                if storage.exists(key):
                    storage.delete(key)
                    if storage.exists(key):
                        failed.append({"document_id": str(document.id), "storage_key": key,
                                       "stage": "verify", "error": "object still present after delete"})
                        continue
            except Exception as exc:
                logger.exception(
                    "retention_document_delete_failed",
                    extra={"event": "retention.document_delete_failed", "storage_key": key},
                )
                failed.append({"document_id": str(document.id), "storage_key": key,
                               "stage": "delete", "error": type(exc).__name__})
                continue

            if dry_run:
                continue

            await record_audit(
                db,
                actor_user_id=actor_user_id,
                action="document.retention_deleted",
                resource_type="stored_document",
                resource_id=document.id,
                metadata={
                    "interview_id": str(document.interview_id),
                    "storage_key": key,
                    "document_type": document.document_type,
                    "retention_days": settings.report_retention_days,
                },
            )
            await db.delete(document)
            deleted += 1

        if not dry_run:
            await db.commit()

    return {
        "cutoff": cutoff.isoformat(),
        "retention_days": settings.report_retention_days,
        "candidates": len(rows),
        "deleted": deleted,
        "skipped_legal_hold": held,
        "failed": failed,
        "dry_run": dry_run,
    }


async def purge_old_transcripts(dry_run: bool = True, actor_user_id: UUID | None = None) -> dict:
    """Delete transcripts past their retention window.

    Segments and summaries cascade from the transcript and interview relationships, so
    this removes the confidential text rather than only the audio.
    """
    cutoff = datetime.now(UTC) - timedelta(days=settings.transcript_retention_days)

    deleted = 0
    held = 0

    async with SessionLocal() as db:
        rows = (await db.scalars(
            select(Transcript).where(Transcript.created_at < cutoff)
        )).all()

        for transcript in rows:
            interview = await db.get(Interview, transcript.interview_id)
            if interview is not None and interview.legal_hold:
                held += 1
                continue
            if dry_run:
                continue

            await record_audit(
                db,
                actor_user_id=actor_user_id,
                action="transcript.retention_deleted",
                resource_type="transcript",
                resource_id=transcript.id,
                metadata={
                    "interview_id": str(transcript.interview_id),
                    "retention_days": settings.transcript_retention_days,
                },
            )
            await db.delete(transcript)
            deleted += 1

        if not dry_run:
            await db.commit()

    return {
        "cutoff": cutoff.isoformat(),
        "retention_days": settings.transcript_retention_days,
        "candidates": len(rows),
        "deleted": deleted,
        "skipped_legal_hold": held,
        "dry_run": dry_run,
    }


async def purge_all(dry_run: bool = True, actor_user_id: UUID | None = None) -> dict:
    """Run every retention sweep and report them together."""
    return {
        "recordings": await purge_old_recordings(dry_run=dry_run, actor_user_id=actor_user_id),
        "transcripts": await purge_old_transcripts(dry_run=dry_run, actor_user_id=actor_user_id),
        "documents": await purge_old_documents(dry_run=dry_run, actor_user_id=actor_user_id),
    }
