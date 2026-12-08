"""Postgres tables and the async engine.

Tables are created at startup (``create_all``): the schema is small and has no
history to migrate yet. Swap in Alembic once it does.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.config import get_settings


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class User(Base):
    """The app's own user, keyed on the SSO ``sub`` (never on email)."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    sso_sub: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    email: Mapped[str | None] = mapped_column(String(320))
    name: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class AuthState(Base):
    """A pending sign-in: ``state`` -> PKCE verifier + where to go afterwards."""

    __tablename__ = "auth_states"

    state: Mapped[str] = mapped_column(String(128), primary_key=True)
    verifier: Mapped[str] = mapped_column(String(256), nullable=False)
    return_to: Mapped[str] = mapped_column(String(2048), nullable=False, default="/")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Session(Base):
    """A server-side app session. The cookie carries only ``id``."""

    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    sub: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    sid: Mapped[str | None] = mapped_column(String(255), index=True)
    entitlements: Mapped[list[Any]] = mapped_column(JSON, default=list)
    access_token: Mapped[str] = mapped_column(Text, nullable=False)
    refresh_token: Mapped[str | None] = mapped_column(Text)
    token_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# Generation states. ``pending`` -> submitted to the provider -> ``processing``
# -> ``completed`` | ``failed``.
STATUS_PENDING = "pending"
STATUS_PROCESSING = "processing"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
ACTIVE_STATUSES = (STATUS_PENDING, STATUS_PROCESSING)


class IntroVideo(Base):
    """One personalised-video request: the uploaded photo and what became of it.

    It doubles as the worker's job row (claimed with ``FOR UPDATE SKIP LOCKED``,
    leased through ``locked_until``), so the API and the worker can never disagree
    about a job's shape. The DB stores object keys, never URLs: URLs are presigned
    on every read.
    """

    __tablename__ = "intro_videos"
    __table_args__ = (
        Index("ix_intro_videos_user_created", "user_id", "created_at"),
        Index("ix_intro_videos_status_locked", "status", "locked_until"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    photo_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default=STATUS_PENDING)
    provider_job_id: Mapped[str | None] = mapped_column(String(255))
    # Legacy: rows completed before videos were served straight from the provider.
    video_key: Mapped[str | None] = mapped_column(String(1024))
    # The provider's own download URL. It needs the OpenRouter key, so the browser
    # never gets it: the API streams it (see api.stream_video). Fallback only.
    provider_video_url: Mapped[str | None] = mapped_column(String(2048))
    # The provider's pre-signed playback URL (``urls[0]``): no key needed, so the
    # browser plays it directly. A bearer secret until it expires: only ever
    # returned to the row's owner.
    provider_public_url: Mapped[str | None] = mapped_column(String(2048))
    provider_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost: Mapped[float | None] = mapped_column()
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


_settings = get_settings()
engine = create_async_engine(_settings.database_url, pool_pre_ping=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


# Columns added after the first release; create_all does not alter existing tables.
_ADDED_COLUMNS = (
    "ALTER TABLE intro_videos ADD COLUMN IF NOT EXISTS provider_video_url VARCHAR(2048)",
    "ALTER TABLE intro_videos ADD COLUMN IF NOT EXISTS provider_expires_at TIMESTAMPTZ",
    "ALTER TABLE intro_videos ADD COLUMN IF NOT EXISTS provider_public_url VARCHAR(2048)",
)


async def init_db() -> None:
    from sqlalchemy import text

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        for statement in _ADDED_COLUMNS:
            await conn.execute(text(statement))


async def get_db():  # FastAPI dependency
    async with SessionLocal() as session:
        yield session
