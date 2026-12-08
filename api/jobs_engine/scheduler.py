import os
import time
import uuid
import asyncio
import logging
import threading
from typing import Optional
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from api.db import SessionLocal
from api.jobs_engine.service import job_discovery_service
from api.models import JobListingModel, JobSyncLockModel
from api.config import settings

logger = logging.getLogger("resii.jobs_scheduler")

_scheduler_task: Optional[asyncio.Task] = None
_shutdown_event: Optional[asyncio.Event] = None
_sync_lock = threading.Lock()


def acquire_job_sync_lease(db: Session, lock_name: str, owner_id: str, lease_duration: float = 600.0) -> bool:
    """
    Atomically acquire a distributed lease for background job synchronization.
    Works across multiple processes/workers using conditional database transactions.
    """
    now = time.time()
    # 1. Attempt to claim an existing expired lease or existing lease for the same owner
    updated = db.query(JobSyncLockModel).filter(
        JobSyncLockModel.name == lock_name,
        (JobSyncLockModel.expires_at < now) | (JobSyncLockModel.owner_id == owner_id)
    ).update({
        "owner_id": owner_id,
        "acquired_at": now,
        "expires_at": now + lease_duration
    }, synchronize_session=False)

    if updated:
        db.commit()
        return True

    # 2. If row does not exist, insert it atomically
    try:
        lock = JobSyncLockModel(
            name=lock_name,
            owner_id=owner_id,
            acquired_at=now,
            expires_at=now + lease_duration
        )
        db.add(lock)
        db.commit()
        return True
    except IntegrityError:
        db.rollback()
        return False


def renew_job_sync_lease(db: Session, lock_name: str, owner_id: str, extension: float = 600.0) -> bool:
    """
    Renew an existing lease held by owner_id.
    """
    now = time.time()
    updated = db.query(JobSyncLockModel).filter(
        JobSyncLockModel.name == lock_name,
        JobSyncLockModel.owner_id == owner_id,
        JobSyncLockModel.expires_at >= now
    ).update({
        "expires_at": now + extension
    }, synchronize_session=False)
    db.commit()
    return bool(updated)


def release_job_sync_lease(db: Session, lock_name: str, owner_id: str) -> bool:
    """
    Release lease held by owner_id.
    """
    deleted = db.query(JobSyncLockModel).filter(
        JobSyncLockModel.name == lock_name,
        JobSyncLockModel.owner_id == owner_id
    ).delete(synchronize_session=False)
    db.commit()
    return bool(deleted)


def _run_sync_cycle():
    """
    Executes a single synchronization cycle in a separate worker thread.
    Database sessions are created, used, and closed safely within this worker thread.
    """
    with SessionLocal() as db:
        try:
            count = db.query(JobListingModel).filter(JobListingModel.is_active == True).count()
            logger.info(f"[JobsScheduler] Active job count in database: {count}")
            logger.info("[JobsScheduler] Running scheduled company synchronization...")
            job_discovery_service.sync_all_registered_companies(db)

            # Ingest open feeds with error isolation
            try:
                logger.info("[JobsScheduler] Ingesting Remotive open tech feed...")
                job_discovery_service.sync_remotive_feed(db, limit=settings.jobs.REMOTIVE_SYNC_LIMIT)
            except Exception as e:
                logger.warning(f"[JobsScheduler] Remotive sync failed: {e}")

            try:
                logger.info("[JobsScheduler] Ingesting Arbeitnow open job feed...")
                job_discovery_service.sync_arbeitnow_feed(db, pages=settings.jobs.ARBEITNOW_SYNC_PAGES)
            except Exception as e:
                logger.warning(f"[JobsScheduler] Arbeitnow sync failed: {e}")

            try:
                logger.info("[JobsScheduler] Ingesting Jobicy open job feed...")
                job_discovery_service.sync_jobicy_feed(db, count=settings.jobs.JOBICY_SYNC_COUNT)
            except Exception as e:
                logger.warning(f"[JobsScheduler] Jobicy sync failed: {e}")

            if settings.ADZUNA_APP_ID and settings.ADZUNA_APP_KEY:
                try:
                    logger.info("[JobsScheduler] Ingesting Adzuna tech feed...")
                    job_discovery_service.sync_adzuna_feed(
                        db,
                        country=settings.ADZUNA_DEFAULT_COUNTRY,
                        query=settings.ADZUNA_DEFAULT_QUERY,
                    )
                except Exception as e:
                    logger.warning(f"[JobsScheduler] Adzuna sync failed: {e}")

            if settings.jobs.LINKEDIN_CONNECTOR_ENABLED:
                try:
                    logger.info("[JobsScheduler] Ingesting LinkedIn public job feed...")
                    job_discovery_service.sync_linkedin_feed(
                        db,
                        query=settings.jobs.LINKEDIN_DEFAULT_QUERY,
                        location=settings.jobs.LINKEDIN_DEFAULT_LOCATION,
                        pages=settings.jobs.LINKEDIN_SYNC_PAGES,
                    )
                except Exception as e:
                    logger.warning(f"[JobsScheduler] LinkedIn sync failed: {e}")
        except Exception as e:
            logger.error(f"[JobsScheduler] Error in background job synchronization: {e}", exc_info=True)


def _run_maintenance_cycle(worker_id: Optional[str] = None):
    """
    Executes scheduled daily maintenance (session & pairing code purge) in a worker thread.
    Uses safe live purge for sessions & pairing codes; reports orphan upload files without deleting them.
    Guarded by distributed lease to ensure single execution across workers.
    """
    owner = worker_id or f"maint_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    try:
        from api.maintenance import run_maintenance
        from api.constants import LOCK_DAILY_MAINTENANCE
        with SessionLocal() as db:
            acquired = acquire_job_sync_lease(
                db,
                LOCK_DAILY_MAINTENANCE,
                owner,
                lease_duration=settings.MAINTENANCE_LEASE_DURATION_SECONDS
            )
            if not acquired:
                return

            try:
                res = run_maintenance(db, dry_run=False, delete_orphans=settings.MAINTENANCE_AUTO_DELETE_ORPHANS)
                logger.info(
                    f"[MaintenanceScheduler] Daily maintenance complete: purged {res['sessions_purged']} sessions, "
                    f"{res['pairing_codes_purged']} pairing codes; {res['uploads']['orphan_count']} orphan files reported."
                )
            finally:
                release_job_sync_lease(db, LOCK_DAILY_MAINTENANCE, owner)
    except Exception as e:
        logger.error(f"[MaintenanceScheduler] Error during scheduled maintenance cycle: {e}")


async def _sync_worker():
    """
    Periodic background worker for ATS and aggregator sync.
    Offloads synchronous HTTP and database synchronization to a background thread
    via asyncio.to_thread, keeping the main asyncio event loop completely responsive.
    Uses distributed database lease to prevent multi-worker concurrency.
    """
    global _shutdown_event
    from api.constants import LOCK_JOB_DISCOVERY_SYNC
    owner_id = f"proc_{os.getpid()}_{uuid.uuid4().hex[:8]}"

    while _shutdown_event and not _shutdown_event.is_set():
        # Acquire distributed database lease
        lease_acquired = False
        with SessionLocal() as db:
            lease_acquired = acquire_job_sync_lease(
                db,
                LOCK_JOB_DISCOVERY_SYNC,
                owner_id,
                lease_duration=settings.JOB_SYNC_LEASE_DURATION_SECONDS
            )

        if lease_acquired:
            try:
                # Offload blocking HTTP I/O, DB sync, and daily maintenance to worker thread
                await asyncio.to_thread(_run_sync_cycle)
                await asyncio.to_thread(_run_maintenance_cycle, owner_id)
            except Exception as e:
                logger.error(f"[JobsScheduler] Error during background sync execution: {e}")
            finally:
                with SessionLocal() as db_rel:
                    release_job_sync_lease(db_rel, LOCK_JOB_DISCOVERY_SYNC, owner_id)
        else:
            logger.info("[JobsScheduler] Sync cycle already in progress across workers; skipping duplicate trigger.")

        interval_secs = max(60, settings.JOB_SYNC_INTERVAL_HOURS * 3600)
        try:
            # Wait for next interval or graceful shutdown notification
            if _shutdown_event:
                await asyncio.wait_for(_shutdown_event.wait(), timeout=interval_secs)
                break
            else:
                await asyncio.sleep(interval_secs)
        except asyncio.TimeoutError:
            continue
        except asyncio.CancelledError:
            break


def start_scheduler_task():
    """Initializes and schedules the asynchronous background worker on FastAPI startup."""
    import sys
    if "pytest" in sys.modules or os.getenv("PYTEST_CURRENT_TEST") or settings.ENVIRONMENT == "test":
        logger.info("[JobsScheduler] Skipping background sync during test execution.")
        return

    global _scheduler_task, _shutdown_event
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            if _shutdown_event is None:
                _shutdown_event = asyncio.Event()
            else:
                _shutdown_event.clear()

            if _scheduler_task is None or _scheduler_task.done():
                _scheduler_task = loop.create_task(_sync_worker())
                logger.info("[JobsScheduler] Background sync worker successfully scheduled.")
    except Exception as e:
        logger.warning(f"[JobsScheduler] Could not attach to asyncio event loop: {e}")


async def stop_scheduler_task():
    """Cancels and gracefully shuts down the background sync worker."""
    global _scheduler_task, _shutdown_event
    if _shutdown_event:
        _shutdown_event.set()
    if _scheduler_task and not _scheduler_task.done():
        _scheduler_task.cancel()
        try:
            await _scheduler_task
        except asyncio.CancelledError:
            pass
    logger.info("[JobsScheduler] Background sync worker stopped cleanly.")
