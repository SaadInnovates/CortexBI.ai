"""Object storage behind a small protocol: S3-compatible in dev, Vercel Blob or S3 in production,
local FS in unit tests."""

from __future__ import annotations

import shutil
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Protocol

import anyio
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from .settings import Settings


def dataset_prefix(workspace_id: uuid.UUID, dataset_id: uuid.UUID) -> str:
    """Where a dataset's files live: one folder per version under it."""
    return f"workspaces/{workspace_id}/datasets/{dataset_id}"


class Storage(Protocol):
    async def ensure_ready(self) -> None: ...
    async def upload_file(self, source: Path, key: str) -> None: ...
    async def download_file(self, key: str, destination: Path) -> None: ...
    async def delete_prefix(self, prefix: str) -> None: ...


def _safe_key(key: str) -> str:
    if key.startswith("/") or ".." in key.split("/"):
        raise ValueError(f"Unsafe storage key: {key!r}")
    return key


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, key: str) -> Path:
        return self.root / _safe_key(key)

    async def ensure_ready(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)

    async def upload_file(self, source: Path, key: str) -> None:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        await anyio.to_thread.run_sync(shutil.copyfile, source, target)

    async def download_file(self, key: str, destination: Path) -> None:
        await anyio.to_thread.run_sync(shutil.copyfile, self._path(key), destination)

    async def delete_prefix(self, prefix: str) -> None:
        target = self._path(prefix)
        if target.exists():
            await anyio.to_thread.run_sync(shutil.rmtree, target)


class S3Storage:
    """boto3 is synchronous; calls run in a worker thread to keep the event loop free."""

    def __init__(self, settings: Settings) -> None:
        self.bucket = settings.s3_bucket
        self._client: Any = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            aws_access_key_id=settings.s3_access_key_id,
            aws_secret_access_key=settings.s3_secret_access_key.get_secret_value(),
            region_name=settings.s3_region,
            config=Config(
                signature_version="s3v4", s3={"addressing_style": "path"}, retries={"max_attempts": 3}
            ),
        )

    async def ensure_ready(self) -> None:
        def _ensure() -> None:
            try:
                self._client.head_bucket(Bucket=self.bucket)
            except ClientError:
                self._client.create_bucket(Bucket=self.bucket)

        await anyio.to_thread.run_sync(_ensure)

    async def upload_file(self, source: Path, key: str) -> None:
        await anyio.to_thread.run_sync(self._client.upload_file, str(source), self.bucket, _safe_key(key))

    async def download_file(self, key: str, destination: Path) -> None:
        await anyio.to_thread.run_sync(
            self._client.download_file, self.bucket, _safe_key(key), str(destination)
        )

    async def delete_prefix(self, prefix: str) -> None:
        def _delete() -> None:
            paginator = self._client.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=self.bucket, Prefix=_safe_key(prefix)):
                keys = [{"Key": item["Key"]} for item in page.get("Contents", [])]
                if keys:
                    self._client.delete_objects(Bucket=self.bucket, Delete={"Objects": keys})

        await anyio.to_thread.run_sync(_delete)


CHUNK = 1024 * 1024
DELETE_BATCH = 100


class VercelBlobStorage:
    """A private Vercel Blob store. Files stream in and out, so large ones never sit in memory.

    Credentials come from the environment Vercel sets when the store is connected to the project
    (BLOB_STORE_ID with the function's OIDC token, or BLOB_READ_WRITE_TOKEN).
    """

    def __init__(self, blob: Any = None) -> None:
        if blob is None:
            from vercel import blob as vercel_blob  # noqa: PLC0415 - only when this backend is chosen

            blob = vercel_blob
        self._blob = blob

    async def ensure_ready(self) -> None:
        return None  # the store exists once it is connected to the project

    async def upload_file(self, source: Path, key: str) -> None:
        async def chunks() -> AsyncIterator[bytes]:
            async with await anyio.open_file(source, "rb") as file:
                while chunk := await file.read(CHUNK):
                    yield chunk

        await self._blob.put_blob(
            _safe_key(key),
            chunks(),
            access="private",
            content_length=source.stat().st_size,
            content_type="application/octet-stream",
            allow_overwrite=True,
        )

    async def download_file(self, key: str, destination: Path) -> None:
        async with (
            self._blob.stream_blob(_safe_key(key), access="private") as download,
            await anyio.open_file(destination, "wb") as file,
        ):
            async for chunk in download:
                await file.write(chunk)

    async def delete_prefix(self, prefix: str) -> None:
        names = [item.pathname async for item in self._blob.query_blobs(prefix=_safe_key(prefix))]
        for start in range(0, len(names), DELETE_BATCH):
            await self._blob.delete_blob(names[start : start + DELETE_BATCH])


def make_storage(settings: Settings) -> Storage:
    if settings.storage_backend == "local":
        return LocalStorage(Path(settings.local_storage_path))
    if settings.storage_backend == "vercel_blob":
        return VercelBlobStorage()
    return S3Storage(settings)
