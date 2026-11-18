"""Local disk and Azure Blob object stores, against fakes (no network, no Azurite)."""

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError, ServiceRequestError
from azure.storage.blob import ContentSettings

from connect.integrations.storage.azure_blob import AzureBlobObjectStore
from connect.integrations.storage.errors import (
    ObjectNotFound,
    ObjectStoreUnavailable,
    validate_key,
)
from connect.integrations.storage.local_fs import LocalFsObjectStore

# Azurite's published development key. It is public by design and opens nothing real.
_AZURITE_KEY = (
    "Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw=="
)


@pytest.mark.parametrize(
    "key",
    ["", "/abs", "trailing/", "a//b", "a/../b", "./a", "a/./b", "spa ce", "a\\b", "x" * 1025],
)
def test_unsafe_keys_are_refused(key: str) -> None:
    with pytest.raises(ValueError):
        validate_key(key)


def test_a_normal_key_is_accepted() -> None:
    assert validate_key("acme/documents/01J9Z.pdf") == "acme/documents/01J9Z.pdf"


# Local disk


def test_local_store_round_trips_lists_and_deletes(tmp_path: Path) -> None:
    store = LocalFsObjectStore(tmp_path)

    async def scenario() -> None:
        assert await store.put(key="acme/a.txt", data=b"one", content_type="text/plain") == (
            "acme/a.txt"
        )
        await store.put(key="acme/sub/b.txt", data=b"two", content_type="text/plain")
        await store.put(key="beta/c.txt", data=b"three", content_type="text/plain")
        assert await store.get(key="acme/a.txt") == b"one"
        assert await store.exists(key="acme/sub/b.txt")
        assert await store.list_prefix(prefix="acme/") == ["acme/a.txt", "acme/sub/b.txt"]
        await store.put(key="acme/a.txt", data=b"replaced", content_type="text/plain")
        assert await store.get(key="acme/a.txt") == b"replaced"
        await store.delete(key="acme/a.txt")
        await store.delete(key="acme/a.txt")  # Deleting twice is not an error.
        assert not await store.exists(key="acme/a.txt")
        with pytest.raises(ObjectNotFound):
            await store.get(key="acme/a.txt")

    asyncio.run(scenario())


def test_local_store_never_leaves_the_root(tmp_path: Path) -> None:
    store = LocalFsObjectStore(tmp_path / "root")

    async def scenario() -> None:
        with pytest.raises(ValueError):
            await store.put(key="../escape.txt", data=b"x", content_type="text/plain")

    asyncio.run(scenario())
    assert not (tmp_path / "escape.txt").exists()


def test_local_store_lists_nothing_before_the_first_write(tmp_path: Path) -> None:
    store = LocalFsObjectStore(tmp_path / "missing")
    assert asyncio.run(store.list_prefix(prefix="")) == []


# Azure Blob


class _FakeDownloader:
    def __init__(self, data: bytes) -> None:
        self._data = data

    async def readall(self) -> bytes:
        return self._data


class _FakeContainer:
    def __init__(self) -> None:
        self.blobs: dict[str, tuple[bytes, str]] = {}
        self.created = False
        self.fail_with: Exception | None = None
        self.hang = False
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def _maybe_fail(self) -> None:
        if self.hang:
            await asyncio.sleep(10)
        if self.fail_with is not None:
            raise self.fail_with

    async def upload_blob(self, name: str, data: bytes, **kwargs: Any) -> object:
        self.calls.append(("upload_blob", kwargs))
        await self._maybe_fail()
        settings: ContentSettings = kwargs["content_settings"]
        if not kwargs.get("overwrite") and name in self.blobs:
            raise ResourceExistsError("exists")
        self.blobs[name] = (data, str(settings.content_type))
        return object()

    async def download_blob(self, blob: str, **kwargs: Any) -> _FakeDownloader:
        self.calls.append(("download_blob", kwargs))
        await self._maybe_fail()
        if blob not in self.blobs:
            raise ResourceNotFoundError("missing")
        return _FakeDownloader(self.blobs[blob][0])

    async def delete_blob(self, blob: str, **kwargs: Any) -> None:
        self.calls.append(("delete_blob", kwargs))
        await self._maybe_fail()
        if blob not in self.blobs:
            raise ResourceNotFoundError("missing")
        del self.blobs[blob]

    async def _names(self, prefix: str | None) -> AsyncIterator[str]:
        for name in list(self.blobs):
            if prefix is None or name.startswith(prefix):
                yield name

    def list_blob_names(self, **kwargs: Any) -> AsyncIterator[str]:
        self.calls.append(("list_blob_names", kwargs))
        if self.fail_with is not None:
            raise self.fail_with
        return self._names(kwargs.get("name_starts_with"))

    async def create_container(self, **kwargs: Any) -> object:
        if self.created:
            raise ResourceExistsError("exists")
        self.created = True
        return object()

    async def exists(self, **kwargs: Any) -> bool:
        return self.created


class _FakeDelegationKey:
    signed_oid = "00000000-0000-0000-0000-000000000001"
    signed_tid = "00000000-0000-0000-0000-000000000002"
    signed_start = "2026-11-18T00:00:00Z"
    signed_expiry = "2026-11-18T01:00:00Z"
    signed_service = "b"
    signed_version = "2025-01-05"
    signed_delegated_user_tid = None
    value = _AZURITE_KEY


class _FakeService:
    def __init__(self, *, url: str, account_name: str) -> None:
        self._url = url
        self._account_name = account_name
        self.container = _FakeContainer()
        self.closed = False
        self.delegation_requests: list[tuple[datetime, datetime]] = []

    @property
    def url(self) -> str:
        return self._url

    @property
    def account_name(self) -> str | None:
        return self._account_name

    def get_container_client(self, container: str) -> _FakeContainer:
        return self.container

    async def get_user_delegation_key(
        self, key_start_time: datetime, key_expiry_time: datetime, **kwargs: Any
    ) -> Any:
        self.delegation_requests.append((key_start_time, key_expiry_time))
        return _FakeDelegationKey()

    async def close(self) -> None:
        self.closed = True


class _FakeCredential:
    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        self.closed = True


def _store(
    *, account_key: str | None = None, timeout: float = 5.0
) -> tuple[AzureBlobObjectStore, _FakeService]:
    service = _FakeService(
        url="https://connectdev.blob.core.windows.net/", account_name="connectdev"
    )
    store = AzureBlobObjectStore(
        service, container="tenant-files", account_key=account_key, timeout_seconds=timeout
    )
    return store, service


def test_blob_store_round_trips_with_content_type_and_overwrite() -> None:
    store, service = _store()

    async def scenario() -> None:
        await store.ensure_container()
        await store.ensure_container()  # Already there is fine.
        await store.put(key="acme/a.pdf", data=b"%PDF", content_type="application/pdf")
        await store.put(key="acme/a.pdf", data=b"%PDF-2", content_type="application/pdf")
        assert await store.get(key="acme/a.pdf") == b"%PDF-2"
        assert service.container.blobs["acme/a.pdf"][1] == "application/pdf"

    asyncio.run(scenario())
    upload = next(kwargs for name, kwargs in service.container.calls if name == "upload_blob")
    assert upload["overwrite"] is True
    assert upload["timeout"] == 5


def test_blob_store_lists_by_prefix_and_deletes_quietly() -> None:
    store, service = _store()

    async def scenario() -> None:
        for key in ("acme/2.txt", "acme/1.txt", "beta/1.txt"):
            await store.put(key=key, data=b"x", content_type="text/plain")
        assert await store.list_prefix(prefix="acme/") == ["acme/1.txt", "acme/2.txt"]
        assert len(await store.list_prefix(prefix="")) == 3
        await store.delete(key="acme/1.txt")
        await store.delete(key="acme/1.txt")
        assert await store.list_prefix(prefix="acme/") == ["acme/2.txt"]

    asyncio.run(scenario())
    delete = next(kwargs for name, kwargs in service.container.calls if name == "delete_blob")
    assert delete["delete_snapshots"] == "include"


def test_blob_store_maps_missing_and_failing_calls() -> None:
    store, service = _store()

    async def scenario() -> None:
        with pytest.raises(ObjectNotFound):
            await store.get(key="acme/none.txt")
        service.container.fail_with = ServiceRequestError("connection refused")
        with pytest.raises(ObjectStoreUnavailable):
            await store.put(key="acme/a.txt", data=b"x", content_type="text/plain")
        with pytest.raises(ObjectStoreUnavailable):
            await store.get(key="acme/a.txt")
        with pytest.raises(ObjectStoreUnavailable):
            await store.delete(key="acme/a.txt")
        with pytest.raises(ObjectStoreUnavailable):
            await store.list_prefix(prefix="acme/")

    asyncio.run(scenario())


def test_blob_store_gives_up_at_its_deadline() -> None:
    store, service = _store(timeout=0.05)
    service.container.hang = True

    async def scenario() -> None:
        with pytest.raises(ObjectStoreUnavailable):
            await store.get(key="acme/slow.txt")

    asyncio.run(scenario())


def test_blob_store_refuses_unsafe_keys_before_calling_azure() -> None:
    store, service = _store()

    async def scenario() -> None:
        with pytest.raises(ValueError):
            await store.put(key="../other-tenant/x", data=b"x", content_type="text/plain")

    asyncio.run(scenario())
    assert service.container.calls == []


def test_presigned_url_uses_a_user_delegation_key_without_an_account_key() -> None:
    store, service = _store()
    url = asyncio.run(store.presigned_get_url(key="acme/a=1.pdf", expires_in=timedelta(minutes=5)))
    parts = urlsplit(url)
    assert parts.path == "/tenant-files/acme/a%3D1.pdf"
    query = parse_qs(parts.query)
    assert query["sp"] == ["r"]
    assert "skoid" in query  # Signed with the delegation key, not an account key.
    assert len(service.delegation_requests) == 1


def test_presigned_url_with_the_azurite_key_needs_no_delegation() -> None:
    store, service = _store(account_key=_AZURITE_KEY)
    url = asyncio.run(store.presigned_get_url(key="acme/a.pdf", expires_in=timedelta(minutes=5)))
    query = parse_qs(urlsplit(url).query)
    assert query["sp"] == ["r"]
    assert "skoid" not in query
    assert service.delegation_requests == []


@pytest.mark.parametrize("expires_in", [timedelta(0), timedelta(hours=2)])
def test_presigned_url_lifetime_is_bounded(expires_in: timedelta) -> None:
    store, _ = _store()
    with pytest.raises(ValueError):
        asyncio.run(store.presigned_get_url(key="acme/a.pdf", expires_in=expires_in))


def test_closing_the_store_closes_the_client_and_the_credential() -> None:
    service = _FakeService(url="https://x.blob.core.windows.net", account_name="x")
    credential = _FakeCredential()
    store = AzureBlobObjectStore(service, container="c", credential=credential)

    async def scenario() -> None:
        async with store:
            pass

    asyncio.run(scenario())
    assert service.closed
    assert credential.closed


def test_azurite_connection_string_builds_a_keyed_store() -> None:
    connection_string = (
        "DefaultEndpointsProtocol=http;AccountName=devstoreaccount1;"
        f"AccountKey={_AZURITE_KEY};BlobEndpoint=http://127.0.0.1:10000/devstoreaccount1;"
    )

    async def scenario() -> str:
        store = AzureBlobObjectStore.from_connection_string(connection_string, container="local")
        async with store:
            return await store.presigned_get_url(key="acme/a.txt", expires_in=timedelta(minutes=1))

    url = asyncio.run(scenario())
    assert url.startswith("http://127.0.0.1:10000/devstoreaccount1/local/acme/a.txt?")
    assert "skoid" not in parse_qs(urlsplit(url).query)
