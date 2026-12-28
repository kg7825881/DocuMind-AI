"""S3-compatible file storage."""

import asyncio
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from typing import IO, TYPE_CHECKING

import boto3
from boto3.exceptions import Boto3Error
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from documind.core.errors import ServiceUnavailableError
from documind.core.settings import Settings

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client


class StorageError(ServiceUnavailableError):
    """Storage is down, or a file that should be there is not."""

    title = "File storage is unavailable. Try again later"


class BlobStorage:
    """The boto3 client is blocking, so each call runs in a worker thread."""

    def __init__(self, settings: Settings) -> None:
        self._bucket = settings.s3_bucket
        self._client: S3Client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            region_name=settings.s3_region,
            aws_access_key_id=settings.s3_access_key_id.get_secret_value(),
            aws_secret_access_key=settings.s3_secret_access_key.get_secret_value(),
            config=Config(
                connect_timeout=3,
                read_timeout=30,
                retries={"max_attempts": 3, "mode": "standard"},
                s3={"addressing_style": "path"},
            ),
        )

    async def check(self) -> None:
        """Raise if the bucket is missing or not accessible."""
        await asyncio.to_thread(self._client.head_bucket, Bucket=self._bucket)

    async def ensure_bucket(self) -> bool:
        """Create the bucket if needed. Returns whether it was created."""
        try:
            await self.check()
        except ClientError as error:
            if error.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
                raise
            await asyncio.to_thread(self._client.create_bucket, Bucket=self._bucket)
            return True
        return False

    async def _call[**P, T](self, function: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return await asyncio.to_thread(function, *args, **kwargs)
        except (Boto3Error, BotoCoreError, ClientError) as error:
            raise StorageError from error

    async def save(self, key: str, file: IO[bytes]) -> None:
        # The library closes the file it is given, so the caller must be done with it.
        await self._call(self._client.upload_fileobj, file, self._bucket, key)

    async def copy(self, source: str, target: str) -> None:
        await self._call(
            self._client.copy_object,
            Bucket=self._bucket,
            Key=target,
            CopySource={"Bucket": self._bucket, "Key": source},
        )

    async def read(self, key: str) -> bytes:
        response = await self._call(self._client.get_object, Bucket=self._bucket, Key=key)
        return await self._call(response["Body"].read)

    async def open(self, key: str) -> AsyncIterator[bytes]:
        """Check that the file exists, then return its content in pieces."""
        response = await self._call(self._client.get_object, Bucket=self._bucket, Key=key)
        body = response["Body"]

        async def pieces() -> AsyncIterator[bytes]:
            try:
                while piece := await self._call(body.read, 256 * 1024):
                    yield piece
            finally:
                body.close()

        return pieces()

    async def delete(self, key: str) -> None:
        """Succeeds if the file is already gone."""
        await self._call(self._client.delete_object, Bucket=self._bucket, Key=key)

    async def keys_before(self, moment: datetime) -> AsyncIterator[list[str]]:
        """Pages of keys for files stored before this moment."""
        pages = iter(self._client.get_paginator("list_objects_v2").paginate(Bucket=self._bucket))
        while page := await self._call(next, pages, None):
            yield [o["Key"] for o in page.get("Contents", []) if o["LastModified"] < moment]
