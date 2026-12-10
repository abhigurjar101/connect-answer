"""The shared secure link service. Any module asks for a link through a port the host
wires to this service; the page the link opens checks it here."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from uuid import UUID, uuid4

from connect.modules.portal.application.ports import IssuedLink, LinkStore
from connect.modules.portal.domain.links import (
    NOT_VALID,
    SecureLink,
    clean_days,
    clean_purpose,
    clean_record_type,
    expiry,
    new_token,
    refusal,
    token_hash,
)
from connect.platform.common.errors import ConflictError, NotFoundError
from connect.platform.common.time import utcnow

MAX_LIST = 100


class LinkRefused(ConflictError):
    """The link is real but no longer works. The message says why, for the page."""

    def __init__(self, message: str, state: str) -> None:
        super().__init__(message)
        self.state = state


class SecureLinkService:
    def __init__(
        self,
        store: LinkStore,
        *,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._now = now
        self._new_id = new_id

    async def issue(
        self,
        tenant_id: UUID,
        *,
        purpose: str,
        contact_id: UUID,
        record_type: str,
        record_id: UUID,
        days: int | None = None,
        single_use: bool = True,
        by: UUID | None = None,
        by_module: str = "",
    ) -> IssuedLink:
        """A new link. The token is returned once, to put in the message; only its hash is
        kept."""
        now = self._now()
        token = new_token()
        link = SecureLink(
            id=self._new_id(),
            tenant_id=tenant_id,
            purpose=clean_purpose(purpose),
            contact_id=contact_id,
            record_type=clean_record_type(record_type),
            record_id=record_id,
            token_hash=token_hash(token),
            created_at=now,
            expires_at=expiry(now, clean_days(days)),
            single_use=single_use,
            created_by=by,
            created_by_module=by_module,
        )
        await self._store.add_link(link)
        return IssuedLink(link, token)

    async def find(self, tenant_id: UUID, token: str, purpose: str) -> SecureLink:
        """The link this token is, for this purpose, whatever its state. A token that is not
        a link, or is one for another purpose, is answered the same: not valid."""
        found = await self._store.link_by_token(tenant_id, token_hash(token))
        if found is None or found.tenant_id != tenant_id or found.purpose != purpose:
            raise NotFoundError(NOT_VALID)
        return found

    async def open(self, tenant_id: UUID, token: str, purpose: str) -> SecureLink:
        """The link, when it still works; the first opening and each one are counted. One
        that no longer works raises `LinkRefused` with what to tell the person."""
        found = await self.find(tenant_id, token, purpose)
        now = self._now()
        state = found.state(now)
        if state != "open":
            raise LinkRefused(refusal(state), state)
        opened = replace(found, opened_at=found.opened_at or now, open_count=found.open_count + 1)
        await self._store.save_link(opened)
        return opened

    async def use(self, tenant_id: UUID, link_id: UUID) -> SecureLink:
        """The task the link was for is done. A link for one use then stops working."""
        found = await self._store.get_link(tenant_id, link_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError(NOT_VALID)
        if found.used_at is not None:
            return found
        used = replace(found, used_at=self._now())
        await self._store.save_link(used)
        return used

    async def withdraw(self, tenant_id: UUID, by: UUID, link_id: UUID) -> SecureLink:
        """A person stops a link. Withdrawing it again changes nothing."""
        found = await self._store.get_link(tenant_id, link_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that link is not in your records")
        if found.withdrawn_at is not None:
            return found
        stopped = replace(found, withdrawn_at=self._now(), withdrawn_by=by)
        await self._store.save_link(stopped)
        return stopped

    async def of_contact(
        self, tenant_id: UUID, contact_id: UUID, *, purpose: str | None = None
    ) -> list[SecureLink]:
        return await self._store.links_of(tenant_id, contact_id, purpose=purpose, limit=MAX_LIST)
