"""OpenRouter video endpoint: submit, poll, download.

Ported from video-agent's ``integrations/openrouter.py``:

* ``POST videos`` answers 202 with the provider job id (and maybe a ``polling_url``);
* ``GET videos/{id}`` (or the polling URL) answers the status;
* the finished clip comes two ways, both expiring at ``expires_at`` (~24 h):
  ``urls[0]`` is a pre-signed ``videos/media/<token>`` link that needs no key, so the
  browser plays it directly; ``unsigned_urls[0]`` (or ``videos/{id}/content``) needs
  the API key, so the API streams it -- the fallback when ``urls`` is omitted.

Failures are split like there: 429 / 5xx / timeouts are :class:`RetryableError`
(the worker backs off and tries again), a refused request is :class:`PermanentError`
(repeating it would only pay twice).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)

FINAL_FAILURES = frozenset({"failed", "cancelled", "expired"})


class RetryableError(Exception):
    pass


class PermanentError(Exception):
    pass


def build_payload(settings: Settings, image_url: str) -> dict[str, Any]:
    return {
        "model": settings.video_model_name,
        "prompt": settings.video_prompt,
        "duration": settings.video_duration_seconds,
        "resolution": settings.video_resolution,
        "aspect_ratio": settings.video_aspect_ratio,
        "generate_audio": settings.video_generate_audio,
        "frame_images": [
            {
                "type": "image_url",
                "image_url": {"url": image_url},
                "frame_type": "first_frame",
            }
        ],
    }


def completed_cost(body: dict[str, Any]) -> float | None:
    usage = body.get("usage")
    cost = usage.get("cost") if isinstance(usage, dict) else None
    return float(cost) if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None


class OpenRouterVideoClient:
    def __init__(self, settings: Settings) -> None:
        self.s = settings
        self._key = settings.openrouter_api_key.get_secret_value() if settings.openrouter_api_key else ""
        self._polling_urls: dict[str, str] = {}

    def _headers(self, json: bool = True) -> dict[str, str]:
        if not self._key:
            raise PermanentError("Video generation is not configured: OPENROUTER_API_KEY is missing.")
        headers = {"Authorization": f"Bearer {self._key}"}
        if json:
            headers["Content-Type"] = "application/json"
        return headers

    def _url(self, path: str) -> str:
        return urljoin(self.s.openrouter_base_url, path)

    def _timeout(self) -> httpx.Timeout:
        return httpx.Timeout(self.s.video_read_timeout_seconds, connect=self.s.video_connect_timeout_seconds)

    def _message(self, response: httpx.Response) -> str:
        try:
            body = response.json()
        except ValueError:
            body = None
        message = None
        if isinstance(body, dict):
            err = body.get("error")
            message = err.get("message") if isinstance(err, dict) else err
        if not isinstance(message, str) or not message.strip():
            message = f"OpenRouter returned HTTP {response.status_code}."
        message = " ".join(message.split())
        if self._key:
            message = message.replace(self._key, "[redacted]")
        return message[:1000]

    def _failure(self, response: httpx.Response, what: str) -> Exception:
        status = response.status_code
        msg = self._message(response)
        if status == 429 or status >= 500:
            return RetryableError(f"OpenRouter is busy ({status}): {msg}")
        if status in (401, 403):
            return PermanentError("OpenRouter rejected the credentials (OPENROUTER_API_KEY).")
        return PermanentError(f"OpenRouter refused the {what}: {msg}")

    async def _request(self, method: str, url: str, what: str, **kwargs: Any) -> httpx.Response:
        try:
            async with httpx.AsyncClient(timeout=self._timeout(), follow_redirects=True) as client:
                return await client.request(method, url, headers=self._headers(), **kwargs)
        except httpx.TimeoutException as exc:
            raise RetryableError(f"OpenRouter did not answer the {what} in time.") from exc
        except httpx.RequestError as exc:
            raise RetryableError(f"Could not reach OpenRouter ({type(exc).__name__}).") from exc

    async def submit(self, payload: dict[str, Any]) -> str:
        response = await self._request("POST", self._url("videos"), "submission", json=payload)
        logger.info("openrouter: submit -> %s", response.status_code)
        if response.status_code not in (200, 201, 202):
            raise self._failure(response, "submission")
        body = response.json()
        job_id = body.get("id") if isinstance(body, dict) else None
        if not isinstance(job_id, str) or not job_id.strip():
            raise PermanentError("OpenRouter accepted no video job ID.")
        polling = body.get("polling_url")
        if isinstance(polling, str) and polling.strip():
            self._polling_urls[job_id] = polling
        return job_id

    async def poll(self, job_id: str) -> dict[str, Any]:
        polling = self._polling_urls.get(job_id)
        url = urljoin(self.s.openrouter_base_url, polling) if polling else self._url(f"videos/{job_id}")
        response = await self._request("GET", url, "status check")
        if response.status_code != 200:
            raise self._failure(response, "status check")
        try:
            body = response.json()
        except ValueError as exc:
            raise RetryableError("OpenRouter returned an unreadable status.") from exc
        if not isinstance(body, dict):
            raise RetryableError("OpenRouter returned an unreadable status.")
        status = str(body.get("status") or "").lower()
        logger.info("openrouter: poll job=%s status=%s", job_id, status)
        if status in FINAL_FAILURES:
            err = body.get("error")
            detail = err.get("message") if isinstance(err, dict) else err
            raise PermanentError(f"OpenRouter could not render the video: {detail or status}")
        return body

    def video_url(self, job_id: str, completed: dict[str, Any]) -> str:
        """The finished clip's URL: ``unsigned_urls[0]`` or ``videos/{id}/content``.

        It answers 401 without the API key, so it is only ever fetched server-side.
        A URL on any other host is refused: the key must never leave for it.
        """

        urls = completed.get("unsigned_urls")
        url = (
            urls[0].strip()
            if isinstance(urls, list) and urls and isinstance(urls[0], str) and urls[0].strip()
            else self._url(f"videos/{job_id}/content")
        )
        if not self.is_provider_url(url):
            raise PermanentError("OpenRouter returned a video URL on an unexpected host.")
        return url

    def public_video_url(self, completed: dict[str, Any]) -> str | None:
        """The pre-signed ``urls[0]`` the browser can play without the API key.

        It may be a path (``/api/v1/videos/media/<token>``), resolved against the
        provider host. ``None`` when absent or on another host: the caller then falls
        back to streaming :meth:`video_url`. It is a bearer secret until it expires,
        so it is never logged.
        """

        urls = completed.get("urls")
        if not (isinstance(urls, list) and urls and isinstance(urls[0], str) and urls[0].strip()):
            return None
        url = urljoin(self.s.openrouter_base_url, urls[0].strip())
        return url if self.is_provider_url(url) else None

    def is_provider_url(self, url: str) -> bool:
        base, target = urlparse(self.s.openrouter_base_url), urlparse(url)
        return (target.scheme, target.netloc) == (base.scheme, base.netloc)

    @staticmethod
    def expires_at(completed: dict[str, Any]) -> datetime | None:
        value = completed.get("expires_at")
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return datetime.fromtimestamp(value, tz=UTC)
        return None

    async def open_stream(
        self, url: str, range_header: str | None
    ) -> tuple[httpx.AsyncClient, httpx.Response]:
        """Start streaming the clip (forwarding ``Range`` so the player can seek).

        The caller owns the returned client and response and must close both.
        """

        if not self.is_provider_url(url):
            raise PermanentError("Refusing to send the API key to a foreign host.")
        headers = self._headers(json=False)
        if range_header:
            headers["Range"] = range_header
        client = httpx.AsyncClient(timeout=self._timeout(), follow_redirects=True)
        try:
            response = await client.send(client.build_request("GET", url, headers=headers), stream=True)
        except httpx.HTTPError as exc:
            await client.aclose()
            raise RetryableError("Could not reach OpenRouter for the video.") from exc
        return client, response
