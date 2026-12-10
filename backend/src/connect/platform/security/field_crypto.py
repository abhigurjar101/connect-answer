"""Field encryption: one data key per organization, wrapped by a key it never sees (D38).

A sensitive column (a tax id, a person's phone) is stored as a sealed value:

    0x01 | data key id (16 bytes) | nonce (12 bytes) | AES-256-GCM ciphertext and tag

The additional data binds the value to its place (`table.column:row`), so a sealed value
copied to another row or column does not open. Each organization has its own data keys,
kept in its own database only in wrapped form; the key that wraps them (the KEK) is never
in a database. A new data key can be added at any time; old ones keep opening old values.

This module has no database code. `connect.platform.persistence.field_keys` loads and
creates an organization's keys.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

VERSION = b"\x01"
_NONCE = 12
_HEADER = 1 + 16 + _NONCE
DATA_KEY_BYTES = 32


class FieldCryptoError(ValueError):
    """A sealed value could not be opened: wrong place, unknown key, or altered."""


class KeyWrapper(Protocol):
    """Wraps and unwraps data keys with the KEK. `reference` names the KEK used, so a value
    wrapped by an older KEK can still be unwrapped after the KEK changes."""

    @property
    def reference(self) -> str: ...

    def wrap(self, data_key: bytes) -> bytes: ...

    def unwrap(self, reference: str, wrapped: bytes) -> bytes: ...


class LocalKeyWrapper:
    """AES-256-GCM key wrapping with a KEK held by the process (local and dev only; the
    settings refuse it elsewhere). The KEK comes from the secret store."""

    def __init__(self, kek: bytes, reference: str) -> None:
        if len(kek) != 32:
            raise ValueError("the field KEK must be 32 bytes")
        self._kek = AESGCM(kek)
        self._reference = reference

    @property
    def reference(self) -> str:
        return self._reference

    def wrap(self, data_key: bytes) -> bytes:
        nonce = os.urandom(_NONCE)
        return nonce + self._kek.encrypt(nonce, data_key, self._reference.encode("utf-8"))

    def unwrap(self, reference: str, wrapped: bytes) -> bytes:
        if reference != self._reference:
            raise FieldCryptoError(f"data key was wrapped by {reference!r}, not this KEK")
        try:
            return self._kek.decrypt(wrapped[:_NONCE], wrapped[_NONCE:], reference.encode("utf-8"))
        except InvalidTag as exc:
            raise FieldCryptoError("data key could not be unwrapped") from exc


def place(table: str, column: str, row: object) -> bytes:
    """The additional data that binds a sealed value to where it is stored."""
    return f"{table}.{column}:{row}".encode()


@dataclass(frozen=True, slots=True)
class FieldCipher:
    """An organization's data keys: the active one seals, any of them opens."""

    active_id: UUID
    keys: Mapping[UUID, bytes]

    def seal(self, plain: str, where: bytes) -> bytes:
        nonce = os.urandom(_NONCE)
        sealed = AESGCM(self.keys[self.active_id]).encrypt(nonce, plain.encode("utf-8"), where)
        return VERSION + self.active_id.bytes + nonce + sealed

    def seal_bytes(self, plain: bytes, where: bytes) -> bytes:
        """`seal` for raw bytes, such as a piece of a recording. Same format."""
        nonce = os.urandom(_NONCE)
        sealed = AESGCM(self.keys[self.active_id]).encrypt(nonce, plain, where)
        return VERSION + self.active_id.bytes + nonce + sealed

    def open_bytes(self, sealed: bytes, where: bytes) -> bytes:
        """`open` for a value sealed with `seal_bytes`."""
        if len(sealed) <= _HEADER or sealed[:1] != VERSION:
            raise FieldCryptoError("not a sealed value")
        key = self.keys.get(UUID(bytes=bytes(sealed[1:17])))
        if key is None:
            raise FieldCryptoError("sealed with a data key this organization does not have")
        try:
            return AESGCM(key).decrypt(bytes(sealed[17:_HEADER]), bytes(sealed[_HEADER:]), where)
        except InvalidTag as exc:
            raise FieldCryptoError("sealed value does not open here") from exc

    def open(self, sealed: bytes, where: bytes) -> str:
        if len(sealed) <= _HEADER or sealed[:1] != VERSION:
            raise FieldCryptoError("not a sealed value")
        key_id = UUID(bytes=bytes(sealed[1:17]))
        key = self.keys.get(key_id)
        if key is None:
            raise FieldCryptoError("sealed with a data key this organization does not have")
        try:
            plain = AESGCM(key).decrypt(bytes(sealed[17:_HEADER]), bytes(sealed[_HEADER:]), where)
        except InvalidTag as exc:
            raise FieldCryptoError("sealed value does not open here") from exc
        return plain.decode("utf-8")

    def lookup(self, plain: str, purpose: bytes) -> bytes:
        """A keyed fingerprint of a value, stored beside a sealed column so a row can be
        found by that value without opening every row. The same value gives the same
        fingerprint only inside one organization and one purpose."""
        return _fingerprint(self.keys[self.active_id], plain, purpose)

    def lookups(self, plain: str, purpose: bytes) -> tuple[bytes, ...]:
        """The fingerprint under every data key, to find rows written before a new key."""
        return tuple(_fingerprint(key, plain, purpose) for key in self.keys.values())


def _fingerprint(key: bytes, plain: str, purpose: bytes) -> bytes:
    purpose_key = hmac.new(key, b"lookup:" + purpose, hashlib.sha256).digest()
    return hmac.new(purpose_key, plain.encode("utf-8"), hashlib.sha256).digest()


def new_data_key() -> bytes:
    return AESGCM.generate_key(bit_length=256)
