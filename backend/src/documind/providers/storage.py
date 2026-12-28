"""S3-compatible file storage."""

import asyncio
from typing import TYPE_CHECKING

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from documind.core.settings import Settings

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client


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
