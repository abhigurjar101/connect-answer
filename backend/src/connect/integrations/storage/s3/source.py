"""An outside Amazon S3 bucket staff load documents from. Read only: list and fetch.

Uses boto3 against the published S3 API (ListObjectsV2, GetObject). Needs the owner's AWS
account (a bucket and a key allowed only `s3:ListBucket` and `s3:GetObject`); never called
in tests. `MemoryDocumentSource` stands in locally and in tests.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from connect.integrations.ports import NotConnected, OutsideSystemError, SourceFile

MAX_FILE = 50 * 1024 * 1024


class S3DocumentSource:
    def __init__(
        self,
        *,
        bucket: str,
        region: str,
        access_key_id: str,
        secret_access_key: str,
        endpoint_url: str = "",
    ) -> None:
        self._bucket = bucket
        self._region = region
        self._key_id = access_key_id
        self._secret = secret_access_key
        self._endpoint = endpoint_url

    @property
    def configured(self) -> bool:
        return bool(self._bucket and self._key_id and self._secret)

    def _client(self) -> Any:
        if not self.configured:
            raise NotConnected("the S3 document source is not set up")
        import boto3

        return boto3.client(
            "s3",
            region_name=self._region,
            endpoint_url=self._endpoint or None,
            aws_access_key_id=self._key_id,
            aws_secret_access_key=self._secret,
        )

    def list(self, prefix: str, *, limit: int = 1000) -> list[SourceFile]:
        from botocore.exceptions import BotoCoreError, ClientError

        client = self._client()
        found: list[SourceFile] = []
        token: str | None = None
        try:
            while len(found) < limit:
                asked: dict[str, Any] = {"Bucket": self._bucket, "Prefix": prefix, "MaxKeys": 1000}
                if token:
                    asked["ContinuationToken"] = token
                page = client.list_objects_v2(**asked)
                for row in page.get("Contents", []):
                    if str(row["Key"]).endswith("/"):
                        continue
                    found.append(
                        SourceFile(
                            key=str(row["Key"]),
                            size=int(row.get("Size", 0)),
                            modified_at=row.get("LastModified"),
                        )
                    )
                token = page.get("NextContinuationToken")
                if not page.get("IsTruncated") or not token:
                    break
        except (BotoCoreError, ClientError) as error:
            raise OutsideSystemError("the S3 bucket could not be listed") from error
        return found[:limit]

    def fetch(self, key: str) -> bytes:
        from botocore.exceptions import BotoCoreError, ClientError

        client = self._client()
        try:
            head = client.head_object(Bucket=self._bucket, Key=key)
            if int(head.get("ContentLength", 0)) > MAX_FILE:
                raise OutsideSystemError("the file is larger than 50 MB")
            return bytes(client.get_object(Bucket=self._bucket, Key=key)["Body"].read())
        except (BotoCoreError, ClientError) as error:
            raise OutsideSystemError("the file could not be read from S3") from error


class MemoryDocumentSource:
    """Made-up files for local use and tests."""

    def __init__(self, files: Mapping[str, bytes] | None = None) -> None:
        self._files = dict(files or {})

    def list(self, prefix: str, *, limit: int = 1000) -> list[SourceFile]:
        return [
            SourceFile(key=key, size=len(data), modified_at=datetime(2026, 12, 1, tzinfo=UTC))
            for key, data in sorted(self._files.items())
            if key.startswith(prefix)
        ][:limit]

    def fetch(self, key: str) -> bytes:
        if key not in self._files:
            raise OutsideSystemError("no such file")
        return self._files[key]
