"""Wise SSO: sign-in (state + PKCE), callback, token verification, session guard
with on-demand refresh, sign-out and back-channel logout.

Role model **A** (SSO decides): any user the SSO lets into this application may
use it; there are no in-app roles. ``entitlements`` are kept on the session for
later use.

The app runs inside the portal's iframe. Users arrive already signed in to the
SSO, so ``/auth/login`` completes silently inside the frame (no login page).

With ``SSO_ENABLED=false`` (the default) there is no sign-in at all:
``/auth/login`` gives the browser an anonymous user and session instead, so the
guard below works unchanged and each browser still sees only its own videos.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Annotated, Any
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db import AuthState, Session, SessionLocal, User, get_db, utcnow

logger = logging.getLogger(__name__)
router = APIRouter()

LOGOUT_EVENT = "http://schemas.openid.net/event/backchannel-logout"
REFRESH_MARGIN = timedelta(seconds=60)
STATE_COOKIE = "vi_sso_state"

_jwks: jwt.PyJWKClient | None = None


def _keys(settings: Settings) -> jwt.PyJWKClient:
    global _jwks
    if _jwks is None:
        _jwks = jwt.PyJWKClient(settings.jwks_url, cache_keys=True, lifespan=3600)
    return _jwks


def safe_path(value: str | None) -> str:
    """Only a local path may be a post-login destination."""

    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    return value


def _require_sso(settings: Settings) -> None:
    missing = settings.missing_sso()
    if missing:
        raise HTTPException(503, f"SSO is not configured; missing: {', '.join(missing)}")


def verify_access_token(token: str, settings: Settings) -> dict[str, Any]:
    header = jwt.get_unverified_header(token)
    if header.get("typ") == "logout+jwt" or header.get("alg") != "RS256":
        raise jwt.InvalidTokenError("not an RS256 access token")
    return jwt.decode(
        token,
        _keys(settings).get_signing_key_from_jwt(token).key,
        algorithms=["RS256"],
        issuer=settings.issuer,
        audience=settings.sso_client_id,
        leeway=5,
        options={"require": ["exp", "iss", "aud", "sub"]},
    )


def verify_logout_token(token: str, settings: Settings) -> dict[str, Any]:
    if jwt.get_unverified_header(token).get("typ") != "logout+jwt":
        raise jwt.InvalidTokenError("not a logout token")
    claims = jwt.decode(
        token,
        _keys(settings).get_signing_key_from_jwt(token).key,
        algorithms=["RS256"],
        issuer=settings.issuer,
        audience=settings.sso_client_id,
        options={"require": ["iss", "aud", "iat", "exp", "jti", "sub"]},
    )
    if LOGOUT_EVENT not in (claims.get("events") or {}) or "nonce" in claims:
        raise jwt.InvalidTokenError("not a logout token")
    return claims


async def token_request(settings: Settings, fields: dict[str, str]) -> httpx.Response:
    async with httpx.AsyncClient(timeout=10) as http:
        return await http.post(
            f"{settings.sso_url}/api/oauth/token",
            data=fields,
            auth=(settings.sso_client_id, settings.sso_client_secret.get_secret_value()),
        )


def _expiry(tokens: dict[str, Any]) -> datetime:
    return utcnow() + timedelta(seconds=int(tokens.get("expires_in") or 300))


# --- sign in -------------------------------------------------------------------------


async def _anonymous_login(settings: Settings, return_to: str, db: AsyncSession) -> Response:
    """SSO off: a fresh anonymous user and session for this browser, then straight back.

    The user is keyed ``anon:<random>`` in ``sso_sub`` so it can never collide
    with an SSO subject. The session never needs a refresh (no tokens).
    """

    user = User(id=uuid.uuid4(), sso_sub=f"anon:{secrets.token_urlsafe(24)}")
    db.add(user)
    await db.flush()  # the session row references it
    expires = utcnow() + timedelta(seconds=settings.anonymous_session_max_age_seconds)
    session_id = secrets.token_urlsafe(32)
    db.add(
        Session(
            id=session_id,
            user_id=user.id,
            sub=user.sso_sub,
            entitlements=[],
            access_token="",
            token_expires_at=expires,
            expires_at=expires,
        )
    )
    await db.commit()
    logger.info("anonymous user %s created", user.id)
    response = RedirectResponse(safe_path(return_to), 302)
    response.set_cookie(
        settings.session_cookie_name, session_id,
        max_age=settings.anonymous_session_max_age_seconds, httponly=True,
        secure=settings.cookie_secure, samesite="lax", path="/",
    )
    return response


@router.get("/auth/login")
async def login(
    request: Request, return_to: str = "/", db: AsyncSession = Depends(get_db)
) -> Response:
    settings = get_settings()
    if not settings.sso_enabled:
        # Keep a live session (e.g. parallel 401s): only mint one when there is none.
        existing = request.cookies.get(settings.session_cookie_name)
        if existing:
            session = await db.get(Session, existing)
            if session is not None and session.expires_at > utcnow():
                return RedirectResponse(safe_path(return_to), 302)
        return await _anonymous_login(settings, return_to, db)
    _require_sso(settings)
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    await db.execute(delete(AuthState).where(AuthState.expires_at < utcnow()))
    db.add(
        AuthState(
            state=state,
            verifier=verifier,
            return_to=safe_path(return_to),
            expires_at=utcnow() + timedelta(minutes=10),
        )
    )
    await db.commit()
    query = urlencode(
        {
            "client_id": settings.sso_client_id,
            "redirect_uri": settings.sso_redirect_uri,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    response = RedirectResponse(f"{settings.sso_url}/api/oauth/authorize?{query}", 302)
    response.set_cookie(
        STATE_COOKIE, state, max_age=600, httponly=True, secure=settings.cookie_secure,
        samesite="lax", path="/",
    )
    return response


def _error(reason: str) -> RedirectResponse:
    return RedirectResponse(f"/auth/error?reason={reason}", 302)


@router.get("/auth/callback")
async def callback(
    request: Request,
    state: str = "",
    code: str | None = None,
    error: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> Response:
    settings = get_settings()
    if not settings.sso_enabled:
        return RedirectResponse("/", 302)
    _require_sso(settings)

    # Reload / back button on the callback: a live session means just go on.
    existing = request.cookies.get(settings.session_cookie_name)
    if existing and await db.get(Session, existing) is not None:
        return RedirectResponse("/", 302)
    if error:
        logger.info("sso callback error=%s", error)
        return _error("sso_error")

    cookie_state = request.cookies.get(STATE_COOKIE) or ""
    if not state or not cookie_state or not secrets.compare_digest(state, cookie_state):
        return _error("state_mismatch")
    pending = await db.get(AuthState, state)
    if pending is not None:
        await db.delete(pending)  # single use
        await db.commit()
    if pending is None or pending.expires_at < utcnow() or not code:
        return _error("expired")

    try:
        answer = await token_request(
            settings,
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": settings.sso_redirect_uri,
                "code_verifier": pending.verifier,
            },
        )
    except httpx.HTTPError:
        logger.warning("sso: token endpoint unreachable", exc_info=True)
        return _error("sso_unavailable")
    if answer.status_code != 200:
        logger.warning("sso: code exchange -> %s", answer.status_code)
        return _error("code_rejected")
    tokens = answer.json()
    try:
        claims = verify_access_token(tokens["access_token"], settings)
    except (jwt.PyJWTError, KeyError):
        logger.warning("sso: access token rejected", exc_info=True)
        return _error("invalid_token")

    stmt = insert(User).values(
        sso_sub=claims["sub"],
        email=claims.get("email"),
        name=claims.get("name") or claims.get("preferred_username"),
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[User.sso_sub],
        set_={"email": stmt.excluded.email, "name": stmt.excluded.name, "updated_at": utcnow()},
    )
    user_id = (await db.execute(stmt.returning(User.id))).scalar_one()

    session_id = secrets.token_urlsafe(32)
    db.add(
        Session(
            id=session_id,
            user_id=user_id,
            sub=claims["sub"],
            sid=tokens.get("sid") or claims.get("sid"),
            entitlements=list(claims.get("entitlements") or []),
            access_token=tokens["access_token"],
            refresh_token=tokens.get("refresh_token"),
            token_expires_at=_expiry(tokens),
            expires_at=utcnow() + timedelta(seconds=settings.session_max_age_seconds),
        )
    )
    await db.commit()

    response = RedirectResponse(pending.return_to, 302)
    response.set_cookie(
        settings.session_cookie_name, session_id, max_age=settings.session_max_age_seconds,
        httponly=True, secure=settings.cookie_secure, samesite="lax", path="/",
    )
    response.delete_cookie(STATE_COOKIE, path="/")
    return response


# --- the guard -------------------------------------------------------------------------


class CurrentUser:
    def __init__(self, user: User, entitlements: list[Any]) -> None:
        self.id = user.id
        self.sub = user.sso_sub
        self.email = user.email
        self.name = user.name
        self.entitlements = entitlements


async def current_user(request: Request) -> CurrentUser:
    """401 when there is no live session; refreshes the SSO token on demand.

    The refresh runs under ``SELECT ... FOR UPDATE`` on the session row, so
    parallel requests near expiry cause exactly one refresh, across processes.
    """

    settings = get_settings()
    session_id = request.cookies.get(settings.session_cookie_name)
    if not session_id:
        raise HTTPException(401, "not signed in")

    async with SessionLocal() as db:
        session = await db.get(Session, session_id)
        if session is None or session.expires_at < utcnow():
            raise HTTPException(401, "session ended")
        needs_refresh = session.token_expires_at - REFRESH_MARGIN < utcnow()

    if needs_refresh:
        async with SessionLocal() as db, db.begin():
            session = (
                await db.execute(select(Session).where(Session.id == session_id).with_for_update())
            ).scalar_one_or_none()
            alive = session is not None
            if session is not None and session.token_expires_at - REFRESH_MARGIN < utcnow():
                alive = await _refresh(db, session, settings)
        if not alive:
            raise HTTPException(401, "session ended")

    async with SessionLocal() as db:
        session = await db.get(Session, session_id)
        user = await db.get(User, session.user_id) if session else None
        if session is None or user is None:
            raise HTTPException(401, "session ended")
        return CurrentUser(user, list(session.entitlements or []))


async def _refresh(db: AsyncSession, session: Session, settings: Settings) -> bool:
    """Refresh under the row lock. Returns False when the session was ended."""

    if not session.refresh_token:
        await db.delete(session)
        return False
    try:
        answer = await token_request(
            settings, {"grant_type": "refresh_token", "refresh_token": session.refresh_token}
        )
    except httpx.HTTPError:
        answer = None
    if answer is not None and answer.status_code == 400:  # invalid_grant: access ended
        await db.delete(session)
        return False
    if answer is None or answer.status_code != 200:
        # SSO unavailable: keep the session (its refresh token is still good).
        if session.token_expires_at < utcnow():
            raise HTTPException(503, "Sign-in service unavailable, please retry.")
        return True
    tokens = answer.json()
    try:
        claims = verify_access_token(tokens["access_token"], settings)
    except (jwt.PyJWTError, KeyError):
        await db.delete(session)
        return False
    session.access_token = tokens["access_token"]
    session.refresh_token = tokens.get("refresh_token") or session.refresh_token
    session.sid = tokens.get("sid") or session.sid
    session.token_expires_at = _expiry(tokens)
    session.entitlements = list(claims.get("entitlements") or [])
    return True


CurrentUserDep = Annotated[CurrentUser, Depends(current_user)]


# --- sign out ---------------------------------------------------------------------------


@router.post("/auth/logout")
async def logout(request: Request, db: AsyncSession = Depends(get_db)) -> Response:
    settings = get_settings()
    session_id = request.cookies.get(settings.session_cookie_name)
    if session_id:
        await db.execute(delete(Session).where(Session.id == session_id))
        await db.commit()
    if not settings.sso_enabled:
        response = RedirectResponse("/signed-out", 303)
        response.delete_cookie(settings.session_cookie_name, path="/")
        return response
    params = {"client_id": settings.sso_client_id}
    if settings.sso_post_logout_redirect_uri:
        params["post_logout_redirect_uri"] = settings.sso_post_logout_redirect_uri
    response = RedirectResponse(f"{settings.sso_url}/api/oauth/logout?{urlencode(params)}", 303)
    response.delete_cookie(settings.session_cookie_name, path="/")
    return response


backchannel_router = APIRouter()


@backchannel_router.post("/backchannel-logout")
async def backchannel_logout(logout_token: Annotated[str, Form()] = "") -> Response:
    settings = get_settings()
    try:
        claims = verify_logout_token(logout_token, settings)
    except Exception:
        return Response(status_code=400, headers={"Cache-Control": "no-store"})
    async with SessionLocal() as db:
        sid = claims.get("sid")
        condition = Session.sid == sid if sid else Session.sub == claims["sub"]
        await db.execute(delete(Session).where(or_(condition)))
        await db.commit()
    return Response(status_code=200, headers={"Cache-Control": "no-store"})
