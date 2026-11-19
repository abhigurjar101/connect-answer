"""Passkeys (D40): a key pair on the person's device or in their password manager. We keep
the public key; signing in proves the device still holds the private one."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

MAX_PER_PERSON = 10
NAME_MAX = 60


@dataclass(frozen=True, slots=True)
class Passkey:
    id: UUID
    user_id: UUID
    credential_id: bytes
    public_key: bytes
    sign_count: int
    transports: tuple[str, ...]
    backed_up: bool
    name: str
    created_at: datetime
    last_used_at: datetime | None


@dataclass(frozen=True, slots=True)
class NewCredential:
    """What a browser's new passkey proved, once its attestation checked out."""

    credential_id: bytes
    public_key: bytes
    sign_count: int
    transports: tuple[str, ...]
    backed_up: bool


def clean_name(name: str) -> str:
    """The label the person gave it, so they can tell their passkeys apart."""
    cleaned = " ".join(name.split())[:NAME_MAX]
    return cleaned or "Passkey"


def user_handle(user_id: UUID) -> bytes:
    """The WebAuthn user handle: the person's id, which says nothing about them."""
    return user_id.bytes
