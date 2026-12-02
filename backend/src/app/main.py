"""FastAPI app. Everything is under ``/api/v1``; the browser reaches it through the
Next.js rewrite, so app and API share one origin (needed for the iframe cookies)."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from starlette.middleware.base import BaseHTTPMiddleware

from app.api import health_router
from app.api import router as api_router
from app.auth import backchannel_router
from app.auth import router as auth_router
from app.config import get_settings
from app.db import init_db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    await init_db()
    yield


class FrameHeaders(BaseHTTPMiddleware):
    """Only the SSO portal may frame this app; never send X-Frame-Options."""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        sso = get_settings().sso_url
        response.headers["Content-Security-Policy"] = f"frame-ancestors 'self' {sso}".strip()
        if "x-frame-options" in response.headers:
            del response.headers["x-frame-options"]
        return response


app = FastAPI(title="Video Intro", lifespan=lifespan)
app.add_middleware(FrameHeaders)
app.include_router(health_router)
app.include_router(health_router, prefix="/api/v1")
app.include_router(auth_router, prefix="/api/v1")
app.include_router(backchannel_router, prefix="/api/v1")
app.include_router(backchannel_router)
app.include_router(api_router, prefix="/api/v1")
