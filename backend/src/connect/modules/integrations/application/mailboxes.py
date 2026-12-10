"""The mailbox use cases: add, change, switch on or off, and check a mailbox.

A check asks the `MailboxProbe` (the platform's Microsoft app; a local fake on a
developer's machine) for the mailbox's folders, in a worker thread. The answer is kept on
the mailbox with the time and, when it failed, a plain-English reason; the error's own
words are never kept. Whether the app may read a mailbox for this organization is the
host's `allowed` (staff's list); the app's secret is never seen here.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Protocol
from uuid import UUID, uuid4

from connect.integrations.ports import MailboxAuthError, MailboxProbe
from connect.modules.integrations.domain.mailboxes import (
    MAX_MAILBOXES,
    NO_FOLDER,
    NOT_SET_UP_ALLOWED,
    NOT_SET_UP_APP,
    REFUSED,
    UNREACHABLE,
    CheckState,
    Mailbox,
    clean_address,
    clean_folder,
    purpose_of,
)
from connect.platform.common.errors import (
    ConflictError,
    IntegrationNotConfigured,
    NotFoundError,
    ValidationError,
)
from connect.platform.common.time import utcnow


class MailboxStore(Protocol):
    async def list(self, tenant_id: UUID) -> list[Mailbox]: ...

    async def get(self, tenant_id: UUID, mailbox_id: UUID) -> Mailbox | None: ...

    async def save(self, mailbox: Mailbox) -> None: ...


class MailboxService:
    def __init__(
        self,
        store: MailboxStore,
        probe: MailboxProbe | None,
        allowed: Callable[[UUID, str], bool],
        *,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._probe = probe
        self._allowed = allowed
        self._now = now
        self._new_id = new_id

    @property
    def app_set_up(self) -> bool:
        return self._probe is not None and self._probe.configured

    def allowed(self, tenant_id: UUID, address: str) -> bool:
        return self._allowed(tenant_id, address)

    async def list(self, tenant_id: UUID) -> list[Mailbox]:
        return await self._store.list(tenant_id)

    async def get(self, tenant_id: UUID, mailbox_id: UUID) -> Mailbox:
        found = await self._store.get(tenant_id, mailbox_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("there is no such mailbox")
        return found

    async def enabled_for(self, tenant_id: UUID, purpose: str) -> Mailbox | None:
        """The first mailbox switched on for this purpose, for the module that reads it."""
        for mailbox in await self._store.list(tenant_id):
            if mailbox.enabled and mailbox.purpose == purpose:
                return mailbox
        return None

    async def add(
        self, tenant_id: UUID, *, purpose: str, address: str, folder: str, by: UUID
    ) -> Mailbox:
        existing = await self._store.list(tenant_id)
        if len(existing) >= MAX_MAILBOXES:
            raise ValidationError(f"an organization keeps up to {MAX_MAILBOXES} mailboxes")
        chosen = purpose_of(purpose)
        clean = clean_address(address)
        if any(m.address == clean and m.purpose == chosen for m in existing):
            raise ConflictError("this mailbox is already set up for that")
        now = self._now()
        mailbox = Mailbox(
            id=self._new_id(),
            tenant_id=tenant_id,
            purpose=chosen,
            address=clean,
            folder=clean_folder(folder),
            enabled=False,
            created_at=now,
            updated_at=now,
            created_by=by,
            updated_by=by,
        )
        await self._store.save(mailbox)
        return mailbox

    async def change(self, tenant_id: UUID, mailbox_id: UUID, *, folder: str, by: UUID) -> Mailbox:
        """Choose the folder. The address and purpose stay; add another mailbox instead."""
        before = await self.get(tenant_id, mailbox_id)
        saved = replace(before, folder=clean_folder(folder), updated_at=self._now(), updated_by=by)
        await self._store.save(saved)
        return saved

    async def switch(
        self, tenant_id: UUID, mailbox_id: UUID, *, enabled: bool, by: UUID
    ) -> Mailbox:
        """Switching on needs a good check first, so nothing is read from a mailbox that
        cannot be read."""
        before = await self.get(tenant_id, mailbox_id)
        if enabled and before.check_state != "ok":
            raise ValidationError("test the connection first; switch it on once it works")
        now = self._now()
        saved = replace(
            before,
            enabled=enabled,
            # Switched on again: read only what arrives from now on.
            switched_on_at=now if enabled and not before.enabled else before.switched_on_at,
            updated_at=now,
            updated_by=by,
        )
        await self._store.save(saved)
        return saved

    async def mark_read(self, tenant_id: UUID, mailbox_id: UUID, through: datetime) -> None:
        """Keep the newest message read, for the module that reads the mailbox."""
        before = await self.get(tenant_id, mailbox_id)
        if before.read_through is None or through > before.read_through:
            await self._store.save(replace(before, read_through=through))

    async def check(self, tenant_id: UUID, mailbox_id: UUID) -> Mailbox:
        """Test the connection now and keep how it went."""
        before = await self.get(tenant_id, mailbox_id)
        state, problem, folders = await self._probe_once(tenant_id, before)
        saved = replace(
            before,
            checked_at=self._now(),
            check_state=state,
            check_problem=problem,
            folders=folders or before.folders,
        )
        await self._store.save(saved)
        return saved

    async def check_all(self, tenant_id: UUID) -> int:
        """Check every mailbox switched on; for the scheduled job."""
        checked = 0
        for mailbox in await self._store.list(tenant_id):
            if mailbox.enabled:
                await self.check(tenant_id, mailbox.id)
                checked += 1
        return checked

    async def _probe_once(
        self, tenant_id: UUID, mailbox: Mailbox
    ) -> tuple[CheckState, str, tuple[str, ...]]:
        probe = self._probe
        if probe is None or not probe.configured:
            return "not_set_up", NOT_SET_UP_APP, ()
        if not self._allowed(tenant_id, mailbox.address):
            return "not_set_up", NOT_SET_UP_ALLOWED, ()
        try:
            found = await asyncio.to_thread(probe.folders, mailbox=mailbox.address)
        except IntegrationNotConfigured:
            return "not_set_up", NOT_SET_UP_APP, ()
        except MailboxAuthError:
            return "failed", REFUSED, ()
        except Exception:
            return "failed", UNREACHABLE, ()
        folders = tuple(found)
        if mailbox.folder and mailbox.folder.casefold() not in {f.casefold() for f in folders}:
            return "failed", NO_FOLDER.format(folder=f'"{mailbox.folder}"'), folders
        return "ok", "", folders
