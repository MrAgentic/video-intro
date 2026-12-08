"""The onboarding API: me, photo upload, the static intro, the personalised video."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

import httpx
from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUserDep
from app.config import get_settings
from app.db import (
    ACTIVE_STATUSES,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_PENDING,
    IntroVideo,
    get_db,
    utcnow,
)
from app.storage import StorageNotConfigured, get_store, photo_key
from app.video_cache import MAX_CLIP_BYTES, TTL_SECONDS, ClipTooLarge, clip_cache, parse_range
from app.video_client import OpenRouterVideoClient, PermanentError, RetryableError

logger = logging.getLogger(__name__)
router = APIRouter()

# Magic bytes -> (content type, suffix). The declared type is never trusted.
_IMAGE_SIGNATURES: list[tuple[bytes, int, str, str]] = [
    (b"\xff\xd8\xff", 0, "image/jpeg", ".jpg"),
    (b"\x89PNG\r\n\x1a\n", 0, "image/png", ".png"),
    (b"WEBP", 8, "image/webp", ".webp"),
]


def sniff_image(data: bytes) -> tuple[str, str] | None:
    for magic, offset, ctype, suffix in _IMAGE_SIGNATURES:
        if data[offset : offset + len(magic)] == magic:
            if ctype == "image/webp" and data[:4] != b"RIFF":
                continue
            return ctype, suffix
    return None


class Me(BaseModel):
    id: str
    name: str | None
    email: str | None
    portal_origin: str


class MyVideo(BaseModel):
    status: str  # none | pending | processing | completed | failed | expired
    video_url: str | None = None
    photo_url: str | None = None
    message: str
    created_at: datetime | None = None
    completed_at: datetime | None = None


_MESSAGES = {
    "none": "You have not uploaded a photo yet. Upload one to get your personal intro video.",
    "pending": "Your video is queued for generation. Please check back in a few minutes.",
    "processing": "Your personal video is being generated. This usually takes a few minutes, "
    "please try again shortly.",
    "completed": "Your personal intro video is ready!",
    "failed": "We could not generate your video. Please upload another photo and try again.",
    "expired": "Your personal video has expired. Upload your photo again to get a new one.",
}



def _storage_error(exc: StorageNotConfigured) -> HTTPException:
    logger.error("%s", exc)
    return HTTPException(503, "Storage is not configured.")


@router.get("/me", response_model=Me)
async def me(user: CurrentUserDep) -> Me:
    return Me(
        id=str(user.id), name=user.name, email=user.email, portal_origin=get_settings().sso_url
    )


@router.post("/intro/photo", response_model=MyVideo, status_code=201)
async def upload_photo(
    user: CurrentUserDep,
    photo: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
) -> MyVideo:
    settings = get_settings()
    data = await photo.read(settings.max_photo_bytes + 1)
    if not data:
        raise HTTPException(400, "The photo is empty.")
    if len(data) > settings.max_photo_bytes:
        raise HTTPException(413, f"The photo is larger than {settings.max_photo_bytes // 2**20} MB.")
    kind = sniff_image(data)
    if kind is None:
        raise HTTPException(415, "Please upload a JPEG, PNG or WebP photo.")
    ctype, suffix = kind

    store = get_store()
    key = photo_key(settings.minio_root_prefix, str(user.id), suffix)
    try:
        await store.put(data, key=key, content_type=ctype)
    except StorageNotConfigured as exc:
        raise _storage_error(exc) from exc
    except Exception as exc:
        logger.exception("photo upload to storage failed")
        raise HTTPException(502, "Could not store the photo, please retry.") from exc

    # A new photo supersedes any render still running for this user.
    await db.execute(
        update(IntroVideo)
        .where(IntroVideo.user_id == user.id, IntroVideo.status.in_(ACTIVE_STATUSES))
        .values(status=STATUS_FAILED, error="Superseded by a newer photo.", locked_until=None)
    )
    row = IntroVideo(user_id=user.id, photo_key=key, status=STATUS_PENDING)
    db.add(row)
    await db.commit()
    logger.info("user %s: queued intro video %s", user.id, row.id)
    return MyVideo(status=STATUS_PENDING, message=_MESSAGES["pending"], created_at=row.created_at)


@router.get("/intro/static")
async def static_intro(user: CurrentUserDep) -> dict[str, Any]:
    settings = get_settings()
    if not settings.intro_video_key:
        raise HTTPException(503, "The intro video is not configured (INTRO_VIDEO_KEY).")
    try:
        url = await get_store().presign_async(settings.intro_video_key)
    except StorageNotConfigured as exc:
        raise _storage_error(exc) from exc
    return {"url": url}


@router.get("/intro/my-video", response_model=MyVideo)
async def my_video(user: CurrentUserDep, db: AsyncSession = Depends(get_db)) -> MyVideo:
    latest = (
        await db.execute(
            select(IntroVideo)
            .where(IntroVideo.user_id == user.id)
            .order_by(IntroVideo.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if latest is None:
        return MyVideo(status="none", message=_MESSAGES["none"])

    status = latest.status
    video_url: str | None = None
    if status == STATUS_COMPLETED:
        if latest.provider_video_url:
            if latest.provider_expires_at and latest.provider_expires_at <= utcnow():
                status = "expired"
            else:
                # The provider's pre-signed URL plays straight from OpenRouter; without
                # one, a same-origin stream (the keyed URL must stay on the server).
                video_url = (
                    latest.provider_public_url or f"/api/v1/intro/videos/{latest.id}/stream"
                )
        elif latest.video_key:  # legacy row, copied to our storage
            try:
                video_url = await get_store().presign_async(latest.video_key)
            except StorageNotConfigured as exc:
                raise _storage_error(exc) from exc
    return MyVideo(
        status=status,
        video_url=video_url,
        message=_MESSAGES.get(status, _MESSAGES["processing"]),
        created_at=latest.created_at,
        completed_at=latest.completed_at,
    )


@router.get("/intro/videos/{video_id}/stream")
async def stream_video(
    video_id: uuid.UUID,
    request: Request,
    user: CurrentUserDep,
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Serve the provider's finished clip to the browser, with byte ranges.

    Nothing is stored: the clip is fetched from OpenRouter with the API key (which
    stays on the server) and kept briefly in memory so Range requests -- which the
    provider ignores and Safari/iOS require -- can be answered. Only the owner may
    play their own video.
    """

    row = await db.get(IntroVideo, video_id)
    if row is None or row.user_id != user.id or not row.provider_video_url:
        raise HTTPException(404, "Video not found.")
    now = utcnow()
    if row.provider_expires_at and row.provider_expires_at <= now:
        raise HTTPException(410, _MESSAGES["expired"])
    ttl = TTL_SECONDS
    if row.provider_expires_at:
        ttl = min(ttl, (row.provider_expires_at - now).total_seconds())

    url = row.provider_video_url
    try:
        data = await clip_cache.get_or_fetch(str(row.id), lambda: _fetch_clip(url), ttl=ttl)
    except ClipTooLarge as exc:
        raise HTTPException(502, "The video is too large to serve.") from exc

    size = len(data)
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Type": "video/mp4",
        "Cache-Control": "private, max-age=600",
    }
    byte_range = parse_range(request.headers.get("range"), size)
    if byte_range is False:
        return Response(status_code=416, headers={**headers, "Content-Range": f"bytes */{size}"})
    if byte_range is None:
        return Response(data, status_code=200, headers=headers)
    start, end = byte_range
    headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    return Response(data[start : end + 1], status_code=206, headers=headers)


async def _fetch_clip(url: str) -> bytes:
    """The whole clip from the provider, bounded; provider errors become HTTP errors."""

    client = OpenRouterVideoClient(get_settings())
    try:
        http, upstream = await client.open_stream(url, None)
    except (RetryableError, PermanentError) as exc:
        raise HTTPException(502, str(exc)) from exc
    try:
        if upstream.status_code in (401, 403, 404, 410):
            raise HTTPException(410, _MESSAGES["expired"])
        if upstream.status_code != 200:
            logger.warning("stream: provider answered %s", upstream.status_code)
            raise HTTPException(502, "The video provider could not deliver the video.")
        chunks: list[bytes] = []
        total = 0
        async for chunk in upstream.aiter_bytes():
            total += len(chunk)
            if total > MAX_CLIP_BYTES:
                raise ClipTooLarge
            chunks.append(chunk)
        return b"".join(chunks)
    except httpx.HTTPError as exc:
        raise HTTPException(502, "The video provider connection failed.") from exc
    finally:
        await upstream.aclose()
        await http.aclose()


health_router = APIRouter()


@health_router.get("/health")
async def health() -> dict[str, Any]:
    import anyio
    from sqlalchemy import text

    from app.db import engine

    db_ok = True
    try:
        async with engine.connect() as conn:
            await conn.execute(text("select 1"))
    except Exception:
        db_ok = False
    settings = get_settings()
    storage_ok = await anyio.to_thread.run_sync(get_store().check)
    return {
        "status": "ok" if db_ok and storage_ok else "degraded",
        "database": db_ok,
        "storage": storage_ok,
        "sso_enabled": settings.sso_enabled,
        "sso_configured": not settings.missing_sso(),
        "openrouter_configured": bool(settings.openrouter_api_key),
        "intro_video_configured": bool(settings.intro_video_key),
        "time": utcnow().isoformat(),
    }
