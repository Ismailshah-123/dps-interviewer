import asyncio
import logging
import signal

from app.core.config import settings
from app.workers.processor import run_pending_jobs_once
from app.workers.retention_scheduler import retention_loop

logger = logging.getLogger(__name__)

async def main():
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    logger.info("worker_started", extra={"event": "worker.started"})
    # Retention runs beside the job loop rather than inside it: a long sweep must not
    # delay job processing, and a failing sweep must not stop it.
    retention_task = asyncio.create_task(retention_loop(stop))
    while not stop.is_set():
        try:
            await run_pending_jobs_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("worker_iteration_failed", extra={"event": "worker.iteration_failed"})
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.worker_poll_seconds)
        except TimeoutError:
            pass
    logger.info("worker_stopping", extra={"event": "worker.stopping"})
    retention_task.cancel()
    try:
        await retention_task
    except (asyncio.CancelledError, Exception):
        pass
    await asyncio.sleep(min(settings.worker_shutdown_seconds, 2))
    logger.info("worker_stopped", extra={"event": "worker.stopped"})

if __name__ == '__main__':
    asyncio.run(main())
