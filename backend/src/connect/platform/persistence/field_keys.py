"""An organization's field-encryption data keys (D38, `connect.platform.security.field_crypto`).

`field_cipher(session)` gives the cipher for the organization whose database the session is
on. Data keys live in that database (`tenant_data_key`), wrapped; this unwraps them with the
process's key wrapper and keeps the unwrapped keys in a small in-process cache. The first
time an organization needs a key, one is made, in the caller's transaction.

`Databases.tenant` puts the process's wrapper in `session.info`; tests set a default.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import threading
from collections import OrderedDict
from collections.abc import Callable
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.platform.common.ids import new_id
from connect.platform.config.settings import Settings
from connect.platform.secrets.store import SecretNotFound, SecretStore
from connect.platform.security.field_crypto import (
    FieldCipher,
    KeyWrapper,
    LocalKeyWrapper,
    new_data_key,
)

SESSION_KEY = "field_keys"
_KEYS = text("SELECT id, kek_ref, wrapped_key, retired_at FROM tenant_data_key")
_CREATE = text(
    "INSERT INTO tenant_data_key (id, kek_ref, wrapped_key) VALUES (:id, :ref, :wrapped)"
    " ON CONFLICT ((true)) WHERE retired_at IS NULL DO NOTHING"
)
_CACHE_SIZE = 1024

_keyvault_factory: Callable[[str], KeyWrapper] | None = None


def register_keyvault_wrapper(factory: Callable[[str], KeyWrapper]) -> None:
    """Hosts register the Key Vault key adapter (integrations), which the platform cannot
    import. The factory takes the key's URL."""
    global _keyvault_factory
    _keyvault_factory = factory


def build_key_wrapper(settings: Settings, secrets: SecretStore) -> KeyWrapper:
    """The wrapper `CONNECT_FIELD_KEK` names. Blocking (it may read Key Vault): call it off
    the event loop."""
    kind, _, target = settings.field_kek.partition(":")
    if kind == "keyvault":
        if _keyvault_factory is None:
            raise RuntimeError("no Key Vault key wrapper is registered; import connect.hosts")
        return _keyvault_factory(target)
    try:
        encoded = secrets.get(target)
    except SecretNotFound:
        if settings.env != "local":
            raise RuntimeError(f"the field KEK secret {target!r} is missing") from None
        # Local development makes its own on first use.
        encoded = base64.b64encode(os.urandom(32)).decode("ascii")
        secrets.put(target, encoded)
    return LocalKeyWrapper(base64.b64decode(encoded), reference=f"secret:{target}")


class KeyWrapperSource:
    """Builds the wrapper once, on first use, off the event loop."""

    def __init__(self, build: Callable[[], KeyWrapper]) -> None:
        self._build = build
        self._wrapper: KeyWrapper | None = None
        self._lock = threading.Lock()

    def _get_blocking(self) -> KeyWrapper:
        with self._lock:
            if self._wrapper is None:
                self._wrapper = self._build()
            return self._wrapper

    async def get(self) -> KeyWrapper:
        if self._wrapper is not None:
            return self._wrapper
        return await asyncio.to_thread(self._get_blocking)


_default: KeyWrapperSource | None = None


def set_default_key_wrapper(wrapper: KeyWrapper | None) -> None:
    """For tests and scripts whose sessions do not come from `Databases.tenant`."""
    global _default
    _default = None if wrapper is None else KeyWrapperSource(lambda: wrapper)


_unwrapped: OrderedDict[tuple[UUID, bytes], bytes] = OrderedDict()
_unwrapped_lock = threading.Lock()


def _unwrap_blocking(wrapper: KeyWrapper, key_id: UUID, reference: str, wrapped: bytes) -> bytes:
    marker = (key_id, hashlib.sha256(reference.encode("utf-8") + wrapped).digest())
    with _unwrapped_lock:
        found = _unwrapped.get(marker)
        if found is not None:
            _unwrapped.move_to_end(marker)
            return found
    key = wrapper.unwrap(reference, wrapped)
    with _unwrapped_lock:
        _unwrapped[marker] = key
        while len(_unwrapped) > _CACHE_SIZE:
            _unwrapped.popitem(last=False)
    return key


async def field_cipher(session: AsyncSession) -> FieldCipher:
    """The cipher for the organization this session's database belongs to."""
    cached = session.info.get("field_cipher")
    if isinstance(cached, FieldCipher):
        return cached
    source = session.info.get(SESSION_KEY) or _default
    if not isinstance(source, KeyWrapperSource):
        raise RuntimeError("this session has no field key wrapper")
    wrapper = await source.get()
    rows = (await session.execute(_KEYS)).all()
    created = False
    if not any(row.retired_at is None for row in rows):
        data_key = new_data_key()
        wrapped = await asyncio.to_thread(wrapper.wrap, data_key)
        await session.execute(
            _CREATE, {"id": new_id(), "ref": wrapper.reference, "wrapped": wrapped}
        )
        rows = (await session.execute(_KEYS)).all()
        created = True
    keys: dict[UUID, bytes] = {}
    active: UUID | None = None
    for row in rows:
        keys[row.id] = await asyncio.to_thread(
            _unwrap_blocking, wrapper, row.id, row.kek_ref, bytes(row.wrapped_key)
        )
        if row.retired_at is None:
            active = row.id
    if active is None:
        raise RuntimeError("the organization has no active data key")
    cipher = FieldCipher(active_id=active, keys=keys)
    # A key made in this transaction exists only if it commits: do not keep it past it.
    if not created:
        session.info["field_cipher"] = cipher
    return cipher
