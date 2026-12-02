"""MinIO / S3 through boto3, following video-agent's ``core/storage.py`` rules.

* The database stores **object keys, never URLs**; a key is presigned on read.
* Two endpoints: the internal one this process uploads through, and the public
  one presigned URLs carry (browser playback and the video provider's fetch).
* Clients are SigV4 + path-style (what MinIO wants); boto3 is synchronous, so
  every call runs on a worker thread.
"""

import logging
import re
from pathlib import Path
from typing import Any
from uuid import uuid4

import anyio
from botocore.exceptions import ClientError

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

_SEGMENT = re.compile(r"[^A-Za-z0-9._-]+")


class StorageNotConfigured(RuntimeError):
    pass


def _segment(value: str) -> str:
    return _SEGMENT.sub("-", value.strip()).strip(".-") or "x"


def photo_key(root: str, user_id: str, suffix: str) -> str:
    return f"{_segment(root)}/users/{_segment(user_id)}/photos/{uuid4().hex}{suffix}"



class ObjectStore:
    def __init__(self, settings: Settings | None = None) -> None:
        self.s = settings or get_settings()
        self._clients: dict[str, Any] = {}
        self._bucket_checked = False

    # --- config -------------------------------------------------------------------
    def missing(self, *, public: bool = False) -> list[str]:
        out = []
        if not self.s.s3_internal_endpoint:
            out.append("MINIO_INTERNAL_ENDPOINT_URL")
        if public and not self.s.s3_public_endpoint:
            out.append("MINIO_PUBLIC_ENDPOINT_URL")
        if not self.s.minio_bucket:
            out.append("MINIO_BUCKET")
        if not self.s.minio_access_key:
            out.append("MINIO_ACCESS_KEY")
        if not self.s.s3_secret:
            out.append("MINIO_SECRET")
        return out

    def _require(self, *, public: bool = False) -> None:
        missing = self.missing(public=public)
        if missing:
            raise StorageNotConfigured(f"Object storage is not configured; missing {missing}")

    def _client(self, endpoint: str) -> Any:
        cached = self._clients.get(endpoint)
        if cached is not None:
            return cached
        import boto3
        from botocore.config import Config

        client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=self.s.minio_access_key,
            aws_secret_access_key=self.s.s3_secret,
            region_name=self.s.minio_region,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=15,
                read_timeout=300,
                retries={"total_max_attempts": 3},
            ),
        )
        self._clients[endpoint] = client
        return client

    @property
    def _internal(self) -> Any:
        assert self.s.s3_internal_endpoint
        return self._client(self.s.s3_internal_endpoint)

    def _ensure_bucket(self) -> None:
        if self._bucket_checked or not self.s.minio_create_bucket:
            return
        try:
            self._internal.head_bucket(Bucket=self.s.minio_bucket)
        except ClientError:
            logger.info("storage: creating bucket %s", self.s.minio_bucket)
            self._internal.create_bucket(Bucket=self.s.minio_bucket)
        self._bucket_checked = True

    # --- writes -------------------------------------------------------------------
    async def put(self, content: bytes, *, key: str, content_type: str) -> str:
        self._require()

        def _put() -> None:
            self._ensure_bucket()
            logger.info("storage: put key=%s bytes=%d", key, len(content))
            self._internal.put_object(
                Bucket=self.s.minio_bucket, Key=key, Body=content, ContentType=content_type
            )

        await anyio.to_thread.run_sync(_put)
        return key

    async def put_file(self, path: str | Path, *, key: str, content_type: str) -> str:
        self._require()

        def _put() -> None:
            self._ensure_bucket()
            logger.info("storage: put_file key=%s bytes=%d", key, Path(path).stat().st_size)
            self._internal.upload_file(
                str(path), self.s.minio_bucket, key, ExtraArgs={"ContentType": content_type}
            )

        await anyio.to_thread.run_sync(_put)
        return key

    # --- reads --------------------------------------------------------------------
    def presign(self, key: str, *, expires: int | None = None) -> str:
        """A SigV4 GET URL on the *public* endpoint (signing is local, no network)."""

        self._require(public=True)
        assert self.s.s3_public_endpoint
        return self._client(self.s.s3_public_endpoint).generate_presigned_url(
            "get_object",
            Params={"Bucket": self.s.minio_bucket, "Key": key},
            ExpiresIn=expires or self.s.minio_presigned_get_expiry_seconds,
            HttpMethod="GET",
        )

    async def presign_async(self, key: str | None) -> str | None:
        if not key:
            return None
        return await anyio.to_thread.run_sync(self.presign, key)

    async def exists(self, key: str) -> bool:
        self._require()

        def _head() -> bool:
            try:
                self._internal.head_object(Bucket=self.s.minio_bucket, Key=key)
                return True
            except ClientError as exc:
                code = str(exc.response.get("Error", {}).get("Code", ""))
                if code in {"404", "NoSuchKey", "NotFound"}:
                    return False
                raise

        return await anyio.to_thread.run_sync(_head)

    def check(self) -> bool:
        if self.missing():
            return False
        try:
            self._internal.head_bucket(Bucket=self.s.minio_bucket)
            return True
        except Exception:
            logger.warning("storage: head_bucket failed", exc_info=True)
            return False


_store: ObjectStore | None = None


def get_store() -> ObjectStore:
    global _store
    if _store is None:
        _store = ObjectStore()
    return _store
