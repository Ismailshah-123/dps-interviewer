"""Scheduled retention sweep.

Audit finding MISS-4: purge_old_recordings had exactly one caller, an admin POST, so in
practice retention was never enforced -- recordings accumulated indefinitely while the
policy said one week.

Two deliberate safety properties:

Disabled by default. Switching this on starts deleting institutional records, which must
be an explicit operational decision rather than something a deploy does quietly.

Single-runner. With more than one worker, or with the inline worker also running, two
sweeps could delete concurrently and race on the same object. On PostgreSQL this takes a
transaction-scoped advisory lock; a worker that does not get the lock skips this round
rather than queueing, because a retention sweep is idempotent and the next round will
catch anything missed.
"""

import asyncio
import logging

from sqlalchemy import text

from app.core.config import settings
from app.db.session import SessionLocal
from app.services.retention import purge_all

logger = logging.getLogger(__name__)


async def _try_acquire_lock(db) -> bool:
    """Take the retention lock, or report that another runner holds it.

    Returns True on a backend without advisory locks (SQLite in tests), where there is
    only ever one runner anyway.
    """
    dialect = db.bind.dialect.name if db.bind is not None else ""
    if dialect != "postgresql":
        return True
    result = await db.execute(
        text("SELECT pg_try_advisory_lock(:key)"), {"key": settings.retention_lock_key}
    )
    return bool(result.scalar())


async def _release_lock(db) -> None:
    dialect = db.bind.dialect.name if db.bind is not None else ""
    if dialect != "postgresql":
        return
    await db.execute(
        text("SELECT pg_advisory_unlock(:key)"), {"key": settings.retention_lock_key}
    )


async def run_retention_once(dry_run: bool | None = None) -> dict | None:
    """One sweep. Returns None when another runner holds the lock."""
    effective_dry_run = not settings.retention_scheduler_enabled if dry_run is None else dry_run

    async with SessionLocal() as db:
        if not await _try_acquire_lock(db):
            logger.info(
                "retention_sweep_skipped_locked",
                extra={"event": "retention.sweep_skipped_locked"},
            )
            return None
        try:
            report = await purge_all(dry_run=effective_dry_run)
        finally:
            await _release_lock(db)

    logger.info(
        "retention_sweep_completed",
        extra={
            "event": "retention.sweep_completed",
            "dry_run": effective_dry_run,
            "recordings_deleted": report["recordings"]["deleted"],
            "transcripts_deleted": report["transcripts"]["deleted"],
            "documents_deleted": report["documents"]["deleted"],
        },
    )
    return report


async def retention_loop(stop: asyncio.Event) -> None:
    """Sweep on an interval until asked to stop.

    A failed sweep is logged and the loop continues: retention must not be able to take
    the worker down, and the next round retries whatever failed.
    """
    if not settings.retention_scheduler_enabled:
        logger.info(
            "retention_scheduler_disabled",
            extra={"event": "retention.scheduler_disabled"},
        )
        return

    logger.info(
        "retention_scheduler_started",
        extra={
            "event": "retention.scheduler_started",
            "interval_seconds": settings.retention_scheduler_interval_seconds,
        },
    )

    while not stop.is_set():
        try:
            await run_retention_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception(
                "retention_sweep_failed",
                extra={"event": "retention.sweep_failed"},
            )
        try:
            await asyncio.wait_for(
                stop.wait(), timeout=settings.retention_scheduler_interval_seconds
            )
        except TimeoutError:
            pass
