"""Azure Blob Storage behind the object store port (ADR-011).

In Azure the store signs in with workload identity through `DefaultAzureCredential`;
no account key or connection string is configured. Locally it talks to Azurite through
its well-known connection string.

The adapter keeps the vendor out of callers: it raises `ObjectNotFound` and
`ObjectStoreUnavailable` only, and every call has a client-side deadline as well as the
service-side `timeout`. Tenant prefixes, type and size allow-lists and scan-before-download
stay with the caller (ADR-011).
"""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import TracebackType
from typing import Any, Protocol, Self, cast
from urllib.parse import quote

from azure.core.exceptions import AzureError, ResourceExistsError, ResourceNotFoundError
from azure.storage.blob import BlobSasPermissions, ContentSettings, generate_blob_sas

from connect.integrations.storage.errors import (
    ObjectNotFound,
    ObjectStoreUnavailable,
    validate_key,
    validate_prefix,
)

_DEFAULT_TIMEOUT_SECONDS = 30.0
_MAX_PRESIGN = timedelta(hours=1)
_CLOCK_SKEW = timedelta(minutes=5)


class _Downloader(Protocol):
    async def readall(self) -> bytes: ...


class _Container(Protocol):
    async def upload_blob(self, name: str, data: bytes, **kwargs: Any) -> object: ...

    async def download_blob(self, blob: str, **kwargs: Any) -> _Downloader: ...

    async def delete_blob(self, blob: str, **kwargs: Any) -> None: ...

    def list_blob_names(self, **kwargs: Any) -> AsyncIterator[str]: ...

    async def create_container(self, **kwargs: Any) -> object: ...

    async def exists(self, **kwargs: Any) -> bool: ...


class _BlobService(Protocol):
    @property
    def url(self) -> str: ...

    @property
    def account_name(self) -> str | None: ...

    def get_container_client(self, container: str) -> _Container: ...

    async def get_user_delegation_key(
        self, key_start_time: datetime, key_expiry_time: datetime, **kwargs: Any
    ) -> Any: ...

    async def close(self) -> None: ...


class _Closeable(Protocol):
    async def close(self) -> None: ...


class AzureBlobObjectStore:
    """One container in one storage account.

    Build it with `from_account_url` (Azure, workload identity) or
    `from_connection_string` (Azurite). Close it with `aclose()` or `async with`.
    """

    def __init__(
        self,
        service: _BlobService,
        *,
        container: str,
        account_key: str | None = None,
        credential: _Closeable | None = None,
        timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        if not container:
            raise ValueError("container name is required")
        self._service = service
        self._container_name = container
        self._container = service.get_container_client(container)
        self._account_key = account_key
        self._credential = credential
        self._timeout = timeout_seconds

    @classmethod
    def from_account_url(
        cls,
        account_url: str,
        *,
        container: str,
        timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
    ) -> Self:
        """Azure: `account_url` is `CONNECT_AZURE_BLOB_ACCOUNT_URL`; the pod's federated
        workload identity supplies the token."""
        from azure.identity.aio import DefaultAzureCredential
        from azure.storage.blob.aio import BlobServiceClient

        credential = DefaultAzureCredential()
        service = BlobServiceClient(account_url, credential=credential)
        return cls(
            cast(_BlobService, service),
            container=container,
            credential=credential,
            timeout_seconds=timeout_seconds,
        )

    @classmethod
    def from_connection_string(
        cls,
        connection_string: str,
        *,
        container: str,
        timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
    ) -> Self:
        """Local Azurite. Never used with a real account: production has no keys."""
        from azure.storage.blob.aio import BlobServiceClient

        service = BlobServiceClient.from_connection_string(connection_string)
        shared_key: object = getattr(service, "credential", None)
        account_key = getattr(shared_key, "account_key", None)
        return cls(
            cast(_BlobService, service),
            container=container,
            account_key=account_key if isinstance(account_key, str) else None,
            timeout_seconds=timeout_seconds,
        )

    @property
    def container(self) -> str:
        return self._container_name

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._service.close()
        if self._credential is not None:
            await self._credential.close()

    async def ensure_container(self) -> None:
        """Create the container if missing. For Azurite and tests; Azure containers come
        from OpenTofu."""
        try:
            async with asyncio.timeout(self._timeout):
                await self._container.create_container(timeout=self._service_timeout)
        except ResourceExistsError:
            return
        except (AzureError, TimeoutError) as exc:
            raise ObjectStoreUnavailable("object store could not create the container") from exc

    async def put(self, *, key: str, data: bytes, content_type: str) -> str:
        validate_key(key)
        try:
            async with asyncio.timeout(self._timeout):
                await self._container.upload_blob(
                    key,
                    data,
                    overwrite=True,
                    content_settings=ContentSettings(content_type=content_type),
                    timeout=self._service_timeout,
                )
        except (AzureError, TimeoutError) as exc:
            raise ObjectStoreUnavailable("object store put failed") from exc
        return key

    async def get(self, *, key: str) -> bytes:
        validate_key(key)
        try:
            async with asyncio.timeout(self._timeout):
                downloader = await self._container.download_blob(key, timeout=self._service_timeout)
                return await downloader.readall()
        except ResourceNotFoundError as exc:
            raise ObjectNotFound("object not found") from exc
        except (AzureError, TimeoutError) as exc:
            raise ObjectStoreUnavailable("object store get failed") from exc

    async def delete(self, *, key: str) -> None:
        """Delete the object and its snapshots. Missing objects are not an error. Soft
        delete and versioning on the account keep a recoverable copy."""
        validate_key(key)
        try:
            async with asyncio.timeout(self._timeout):
                await self._container.delete_blob(
                    key, delete_snapshots="include", timeout=self._service_timeout
                )
        except ResourceNotFoundError:
            return
        except (AzureError, TimeoutError) as exc:
            raise ObjectStoreUnavailable("object store delete failed") from exc

    async def list_prefix(self, *, prefix: str) -> list[str]:
        """Keys that start with `prefix`, sorted."""
        validate_prefix(prefix)
        names: list[str] = []
        try:
            async with asyncio.timeout(self._timeout):
                async for name in self._container.list_blob_names(
                    name_starts_with=prefix or None, timeout=self._service_timeout
                ):
                    names.append(name)
        except (AzureError, TimeoutError) as exc:
            raise ObjectStoreUnavailable("object store list failed") from exc
        return sorted(names)

    async def presigned_get_url(self, *, key: str, expires_in: timedelta) -> str:
        """A read-only URL for one object, valid for at most one hour.

        In Azure this is a user delegation SAS signed with the workload identity, so no
        account key exists anywhere. With Azurite it is signed with the emulator key.
        """
        validate_key(key)
        if expires_in <= timedelta(0) or expires_in > _MAX_PRESIGN:
            raise ValueError("a presigned URL lasts more than 0 and at most 60 minutes")
        account_name = self._service.account_name
        if not account_name:
            raise ObjectStoreUnavailable("object store account name is unknown")
        now = datetime.now(UTC)
        start = now - _CLOCK_SKEW
        expiry = now + expires_in
        permission = BlobSasPermissions(read=True)
        try:
            async with asyncio.timeout(self._timeout):
                if self._account_key:
                    sas = generate_blob_sas(
                        account_name,
                        self._container_name,
                        key,
                        account_key=self._account_key,
                        permission=permission,
                        start=start,
                        expiry=expiry,
                    )
                else:
                    delegation_key = await self._service.get_user_delegation_key(
                        start, expiry, timeout=self._service_timeout
                    )
                    sas = generate_blob_sas(
                        account_name,
                        self._container_name,
                        key,
                        user_delegation_key=delegation_key,
                        permission=permission,
                        start=start,
                        expiry=expiry,
                    )
        except (AzureError, TimeoutError) as exc:
            raise ObjectStoreUnavailable("object store could not sign a URL") from exc
        base = self._service.url.rstrip("/")
        return f"{base}/{quote(self._container_name)}/{quote(key)}?{sas}"

    @property
    def _service_timeout(self) -> int:
        return max(1, int(self._timeout))
