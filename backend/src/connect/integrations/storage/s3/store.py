"""S3-compatible object storage, including MinIO in local development."""

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from mypy_boto3_s3.client import S3Client

from connect.platform.common.errors import IntegrationNotConfigured
from connect.platform.config.settings import Settings


def _client(settings: Settings) -> S3Client:
    if not settings.s3_bucket:
        raise IntegrationNotConfigured("object storage bucket is not configured")
    return boto3.client(
        "s3",
        region_name=settings.s3_region,
        endpoint_url=settings.s3_endpoint_url or None,
        aws_access_key_id=settings.s3_access_key_id or None,
        aws_secret_access_key=settings.s3_secret_access_key or None,
    )


class S3ObjectStore:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def put(self, *, key: str, data: bytes, content_type: str) -> str:
        client = _client(self._settings)
        try:
            client.put_object(
                Bucket=self._settings.s3_bucket,
                Key=key,
                Body=data,
                ContentType=content_type,
            )
        except (BotoCoreError, ClientError) as exc:
            raise IntegrationNotConfigured("object storage put failed") from exc
        return key

    def get(self, *, key: str) -> bytes:
        client = _client(self._settings)
        try:
            response = client.get_object(Bucket=self._settings.s3_bucket, Key=key)
            body = response["Body"].read()
        except (BotoCoreError, ClientError, KeyError) as exc:
            raise IntegrationNotConfigured("object storage get failed") from exc
        return body
