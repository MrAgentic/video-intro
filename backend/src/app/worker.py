"""The generation worker: a Postgres-backed job loop (``backend worker``).

Modelled on video-agent's jobs worker, reduced to one job type:

* **Claim with a lease.** A row is claimed with ``FOR UPDATE SKIP LOCKED`` and
  leased through ``locked_until``, so several workers (or a restarted one) never
  process the same row at once, and a crashed worker's row comes back on its own.
* **Resume, never re-submit.** The provider job id is stored as soon as it exists;
  after a restart the row is polled, not submitted again, so a clip is paid once.
* **No copy of the result.** A finished render is not downloaded: the row keeps
  the provider's URLs and expiry; the browser plays the pre-signed one directly
  (the API streams the keyed one only when the provider gave no pre-signed URL).
* **One step per claim.** Each claim does one thing (submit, or one poll) and
  re-schedules the row ``VIDEO_POLL_INTERVAL_SECONDS`` later via ``locked_until``,
  so one worker loop serves many users' renders concurrently.
"""

from __future__ import annotations

import asyncio
import logging
import signal
import uuid
from datetime import timedelta

from sqlalchemy import or_, select

from app.config import get_settings
from app.db import (
    ACTIVE_STATUSES,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_PROCESSING,
    IntroVideo,
    SessionLocal,
    init_db,
    utcnow,
)
from app.storage import get_store
from app.video_client import (
    OpenRouterVideoClient,
    PermanentError,
    RetryableError,
    build_payload,
    completed_cost,
)

logger = logging.getLogger("app.worker")

# How long one step may hold a row before another worker may take it over. A
# download + upload of a short clip fits well inside it.
LEASE_SECONDS = 600


async def claim() -> uuid.UUID | None:
    async with SessionLocal() as db, db.begin():
        now = utcnow()
        row = (
            await db.execute(
                select(IntroVideo)
                .where(IntroVideo.status.in_(ACTIVE_STATUSES))
                .where(or_(IntroVideo.locked_until.is_(None), IntroVideo.locked_until < now))
                .order_by(IntroVideo.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        row.locked_until = now + timedelta(seconds=LEASE_SECONDS)
        return row.id


async def _update(job_id: uuid.UUID, **values) -> None:
    """Write back only while the row is still active (a newer upload may have
    superseded it meanwhile)."""

    async with SessionLocal() as db, db.begin():
        row = (
            await db.execute(select(IntroVideo).where(IntroVideo.id == job_id).with_for_update())
        ).scalar_one_or_none()
        if row is None or row.status not in ACTIVE_STATUSES:
            return
        for key, value in values.items():
            setattr(row, key, value)


async def _load(job_id: uuid.UUID) -> IntroVideo | None:
    async with SessionLocal() as db:
        return await db.get(IntroVideo, job_id)


async def process(job_id: uuid.UUID, client: OpenRouterVideoClient) -> None:
    settings = get_settings()
    store = get_store()
    job = await _load(job_id)
    if job is None or job.status not in ACTIVE_STATUSES:
        return

    def poll_later():
        # From when the step *ends*: a slow provider answer must not make the
        # next poll due immediately.
        return utcnow() + timedelta(seconds=settings.video_poll_interval_seconds)

    try:
        if job.status == STATUS_PENDING or not job.provider_job_id:
            # The provider fetches the photo itself, from the public endpoint.
            image_url = await store.presign_async(job.photo_key)
            assert image_url
            provider_id = await client.submit(build_payload(settings, image_url))
            logger.info("job %s: submitted provider_job_id=%s", job_id, provider_id)
            await _update(
                job_id,
                provider_job_id=provider_id,
                status=STATUS_PROCESSING,
                submitted_at=utcnow(),
                attempts=0,
                error=None,
                locked_until=poll_later(),
            )
            return

        # processing: one poll
        if job.submitted_at and utcnow() - job.submitted_at > timedelta(
            seconds=settings.video_max_wait_seconds
        ):
            raise PermanentError("The video took too long to generate.")
        body = await client.poll(job.provider_job_id)
        status = str(body.get("status") or "").lower()
        if status != "completed":
            await _update(job_id, locked_until=poll_later())
            return

        # No copy in our storage: the browser plays the provider's pre-signed URL,
        # or, when there is none, the API streams the keyed one.
        url = client.video_url(job.provider_job_id, body)
        public_url = client.public_video_url(body)
        logger.info(
            "job %s: completed, provider video ready (direct playback: %s)",
            job_id,
            "yes" if public_url else "no, via API stream",
        )
        await _update(
            job_id,
            status=STATUS_COMPLETED,
            provider_video_url=url,
            provider_public_url=public_url,
            provider_expires_at=client.expires_at(body),
            cost=completed_cost(body),
            completed_at=utcnow(),
            locked_until=None,
            error=None,
        )
    except PermanentError as exc:
        logger.warning("job %s: failed permanently: %s", job_id, exc)
        await _update(job_id, status=STATUS_FAILED, error=str(exc), locked_until=None)
    except Exception as exc:  # RetryableError and anything unexpected
        attempts = job.attempts + 1
        retryable = isinstance(exc, RetryableError)
        if not retryable:
            logger.exception("job %s: unexpected error", job_id)
        if attempts >= settings.video_max_attempts:
            await _update(
                job_id, status=STATUS_FAILED, attempts=attempts, error=str(exc), locked_until=None
            )
            return
        backoff = min(settings.video_poll_interval_seconds * (2**attempts), 300)
        logger.warning("job %s: retry %d in %ss: %s", job_id, attempts, backoff, exc)
        await _update(
            job_id,
            attempts=attempts,
            error=str(exc),
            locked_until=utcnow() + timedelta(seconds=backoff),
        )


async def run_worker(stop: asyncio.Event | None = None) -> None:
    settings = get_settings()
    stop = stop or asyncio.Event()
    await init_db()
    client = OpenRouterVideoClient(settings)
    logger.info("worker: started (model=%s)", settings.video_model_name)
    while not stop.is_set():
        try:
            job_id = await claim()
        except Exception:
            logger.exception("worker: claim failed")
            job_id = None
        if job_id is None:
            try:
                await asyncio.wait_for(stop.wait(), timeout=settings.worker_idle_sleep_seconds)
            except TimeoutError:
                pass
            continue
        await process(job_id, client)
    logger.info("worker: stopped")


def main() -> None:
    async def _run() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
        await run_worker(stop)

    asyncio.run(_run())


__all__ = ["STATUS_COMPLETED", "claim", "main", "process", "run_worker"]
