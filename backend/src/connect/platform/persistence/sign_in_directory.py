"""Which organizations an email address or a passkey belongs to (D41, control plane cp_0005).

People sign in with only an email and password, or a passkey; this says which organization
databases to ask. Only hashes are kept. Code that adds an account or a passkey in an
organization's database notes it on the session (`note_email`, `note_passkey`); once that
session commits, `Databases.tenant` writes the notes here. A row that is missing or stale
costs one sign-in attempt, never data: the organization's own database decides, and
`rebuild` restores the rows from it.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from connect.platform.tenancy.context import apply_session_context

NOTES_KEY = "connect.sign_in_directory"


@dataclass(frozen=True, slots=True)
class Note:
    kind: Literal["email", "passkey_added", "passkey_removed"]
    key_hash: str


def email_hash(email: str) -> str:
    return hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()


def credential_hash(credential_id: bytes) -> str:
    return hashlib.sha256(credential_id).hexdigest()


def _note(session: AsyncSession, note: Note) -> None:
    notes = session.info.get(NOTES_KEY)
    if isinstance(notes, list):
        notes.append(note)


def note_email(session: AsyncSession, email: str) -> None:
    """This organization now has an account with this email (written after commit)."""
    _note(session, Note("email", email_hash(email)))


def note_passkey(session: AsyncSession, credential_id: bytes, *, added: bool) -> None:
    _note(
        session,
        Note("passkey_added" if added else "passkey_removed", credential_hash(credential_id)),
    )


async def _platform_context(session: AsyncSession) -> None:
    # Read and written on behalf of the platform, not of a person.
    await apply_session_context(
        session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )


async def apply_notes(
    control_plane: async_sessionmaker[AsyncSession], tenant_id: UUID, notes: list[Note]
) -> None:
    if not notes:
        return
    async with control_plane() as session:
        await _platform_context(session)
        for note in notes:
            if note.kind == "email":
                await session.execute(
                    text(
                        "INSERT INTO sign_in_directory (email_hash, tenant_id)"
                        " VALUES (:hash, :tenant) ON CONFLICT DO NOTHING"
                    ),
                    {"hash": note.key_hash, "tenant": tenant_id},
                )
            elif note.kind == "passkey_added":
                await session.execute(
                    text(
                        "INSERT INTO passkey_directory (credential_hash, tenant_id)"
                        " VALUES (:hash, :tenant)"
                        " ON CONFLICT (credential_hash) DO UPDATE SET tenant_id = :tenant"
                    ),
                    {"hash": note.key_hash, "tenant": tenant_id},
                )
            else:
                await session.execute(
                    text(
                        "DELETE FROM passkey_directory"
                        " WHERE credential_hash = :hash AND tenant_id = :tenant"
                    ),
                    {"hash": note.key_hash, "tenant": tenant_id},
                )
        await session.commit()


async def organizations_for_email(
    control_plane: async_sessionmaker[AsyncSession], email: str
) -> list[UUID]:
    async with control_plane() as session:
        await _platform_context(session)
        found = await session.execute(
            text("SELECT tenant_id FROM sign_in_directory WHERE email_hash = :hash"),
            {"hash": email_hash(email)},
        )
        tenants = [row.tenant_id for row in found]
        await session.rollback()
    return tenants


async def organization_for_passkey(
    control_plane: async_sessionmaker[AsyncSession], credential_id: bytes
) -> UUID | None:
    async with control_plane() as session:
        await _platform_context(session)
        found = await session.scalar(
            text("SELECT tenant_id FROM passkey_directory WHERE credential_hash = :hash"),
            {"hash": credential_hash(credential_id)},
        )
        await session.rollback()
    return found


async def rebuild(
    control_plane: async_sessionmaker[AsyncSession],
    tenant_id: UUID,
    *,
    emails: list[str],
    credential_ids: list[bytes],
) -> None:
    """Replace one organization's rows with what its own database holds."""
    async with control_plane() as session:
        await _platform_context(session)
        for table in ("sign_in_directory", "passkey_directory"):
            await session.execute(
                text(f"DELETE FROM {table} WHERE tenant_id = :tenant"), {"tenant": tenant_id}
            )
        await session.commit()
    await apply_notes(
        control_plane,
        tenant_id,
        [Note("email", email_hash(email)) for email in emails]
        + [Note("passkey_added", credential_hash(item)) for item in credential_ids],
    )
