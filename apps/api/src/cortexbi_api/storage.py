"""Object storage behind a small protocol: S3-compatible in dev/prod, local FS in unit tests."""

from __future__ import annotations

import shutil
import uuid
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


def make_storage(settings: Settings) -> Storage:
    if settings.storage_backend == "local":
        return LocalStorage(Path(settings.local_storage_path))
    return S3Storage(settings)
