"""Time-limited support access, for staff (ask, cancel, end, act under it) and for an
organization's administrators (approve, deny, end, standing approvals, history).

Every step is an event in `support_access_events`, written in the same transaction as the
change; staff steps are also in the staff audit log. Grants whose time is up are marked
expired whenever either side looks (`sweep`), so the list never shows a stale "approved";
the check for acting under a grant compares the clock, so it never depends on the sweep.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.tenants.application.staff import (
    AuditLog,
    StaffActor,
    TenantAdministrators,
    TenantRegistry,
)
from connect.modules.tenants.domain.lifecycle import AuditEntry
from connect.modules.tenants.domain.support_access import (
    STATE_LABELS,
    ActorKind,
    Event,
    Grant,
    GrantState,
    Preapproval,
    approve,
    cancel,
    clean_action,
    clean_note,
    deny,
    end,
    new_preapproval,
    request,
)
from connect.platform.common.errors import NotFoundError, PermissionDeniedError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.messaging.email import queue_email
from connect.platform.messaging.ports import OutboxWriter

READ_PERMISSION = "tenants.read"
"""Staff who may see organizations may ask for access; the organization decides."""


class SupportAccessStore(Protocol):
    async def add_grant(self, grant: Grant) -> None: ...

    async def save_grant(self, grant: Grant) -> None: ...

    async def grant(self, grant_id: UUID) -> Grant | None: ...

    async def grants(
        self,
        *,
        tenant_id: UUID | None,
        staff_user_id: UUID | None = None,
        states: tuple[GrantState, ...] = (),
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[Grant], int]: ...

    async def due(self, now: datetime, *, tenant_id: UUID | None) -> list[Grant]:
        """Grants that are still `requested` or `approved` but whose time is up."""
        ...

    async def add_preapproval(self, preapproval: Preapproval) -> None: ...

    async def save_preapproval(self, preapproval: Preapproval) -> None: ...

    async def preapproval(self, preapproval_id: UUID) -> Preapproval | None: ...

    async def preapprovals(self, tenant_id: UUID) -> list[Preapproval]: ...

    async def add_event(self, event: Event) -> None: ...

    async def events(self, grant_id: UUID) -> list[Event]: ...


@dataclass(frozen=True, slots=True)
class ClientActor:
    """An organization's person, whose permission the route checked."""

    user_id: UUID
    email: str
    tenant_id: UUID


class SupportAccessDesk:
    def __init__(
        self,
        store: SupportAccessStore,
        *,
        tenants: TenantRegistry | None = None,
        audit: AuditLog | None = None,
        administrators: TenantAdministrators | None = None,
        outbox: OutboxWriter | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._store = store
        self._tenants = tenants
        self._audit = audit
        self._administrators = administrators
        self._outbox = outbox
        self._clock = clock or utcnow

    # ---- shared --------------------------------------------------------------------------

    async def _event(
        self, grant: Grant, kind: ActorKind, email: str, action: str, detail: str = ""
    ) -> None:
        await self._store.add_event(
            Event(
                id=new_id(),
                grant_id=grant.id,
                tenant_id=grant.tenant_id,
                at=self._clock(),
                actor_kind=kind,
                actor_email=email,
                action=clean_action(action),
                detail=clean_note(detail),
            )
        )

    async def sweep(self, *, tenant_id: UUID | None = None) -> int:
        """Mark every grant whose time is up as expired, with its event."""
        now = self._clock()
        count = 0
        for grant in await self._store.due(now, tenant_id=tenant_id):
            if not grant.due_to_expire(now):
                continue
            ended = grant.expires_at if grant.state == "approved" else now
            await self._store.save_grant(replace(grant, state="expired", ended_at=ended))
            await self._event(grant, "system", "", "expired")
            count += 1
        return count

    async def _staff_audit(self, actor: StaffActor, grant: Grant, action: str, reason: str) -> None:
        if self._audit is None:
            return
        await self._audit.record(
            AuditEntry(
                id=new_id(),
                occurred_at=self._clock(),
                actor_id=actor.user_id,
                actor_email=actor.email,
                action=action,
                tenant_id=grant.tenant_id,
                subject=f"support access {grant.id}",
                reason=reason,
            )
        )

    # ---- staff ---------------------------------------------------------------------------

    async def ask(self, actor: StaffActor, tenant_id: UUID, *, hours: int, reason: str) -> Grant:
        actor.require(READ_PERMISSION)
        tenant = await self._tenants.get(tenant_id) if self._tenants is not None else None
        if self._tenants is not None and tenant is None:
            raise NotFoundError("organization not found")
        now = self._clock()
        standing = next(
            (
                p
                for p in await self._store.preapprovals(tenant_id)
                if p.covers(actor.email, hours, now)
            ),
            None,
        )
        grant = request(
            id=new_id(),
            tenant_id=tenant_id,
            staff_user_id=actor.user_id,
            staff_email=actor.email,
            reason=reason,
            hours=hours,
            now=now,
            standing=standing,
        )
        await self._store.add_grant(grant)
        await self._event(grant, "staff", actor.email, "requested", grant.reason)
        if grant.state == "approved" and standing is not None:
            await self._event(
                grant, "system", "", "approved ahead of time", f"standing approval {standing.id}"
            )
        await self._staff_audit(actor, grant, "support_access.request", grant.reason)
        if grant.state == "requested" and tenant is not None:
            await self._tell_administrators(grant, tenant.name)
        return grant

    async def _tell_administrators(self, grant: Grant, name: str) -> None:
        if self._administrators is None or self._outbox is None:
            return
        subject = "Connect Answer support asks for access to your organization"
        body = (
            f"{grant.staff_email} from Connect Answer support asks for access to {name} for"
            f" {grant.hours} hour(s).\n\nReason: {grant.reason}\n\nSign in and open Settings,"
            " Support access to approve or deny it. Nothing is opened until you approve."
        )
        for person in await self._administrators.of(grant.tenant_id):
            queue_email(
                self._outbox,
                tenant_id=grant.tenant_id,
                to=person.email,
                subject=subject,
                body=body,
                occurred_at=self._clock(),
            )

    async def staff_list(
        self,
        actor: StaffActor,
        *,
        tenant_id: UUID | None = None,
        mine: bool = False,
        states: tuple[GrantState, ...] = (),
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[Grant], int]:
        actor.require(READ_PERMISSION)
        await self.sweep(tenant_id=tenant_id)
        return await self._store.grants(
            tenant_id=tenant_id,
            staff_user_id=actor.user_id if mine else None,
            states=states,
            limit=max(1, min(limit, 200)),
            offset=max(0, offset),
        )

    async def _existing(self, grant_id: UUID, *, tenant_id: UUID | None = None) -> Grant:
        found = await self._store.grant(grant_id)
        if found is None or (tenant_id is not None and found.tenant_id != tenant_id):
            raise NotFoundError("that support access request was not found")
        return found

    async def staff_cancel(self, actor: StaffActor, grant_id: UUID) -> Grant:
        actor.require(READ_PERMISSION)
        found = await self._existing(grant_id)
        cancelled = cancel(found, staff_user_id=actor.user_id, now=self._clock())
        await self._store.save_grant(cancelled)
        await self._event(cancelled, "staff", actor.email, "cancelled")
        await self._staff_audit(actor, cancelled, "support_access.cancel", "")
        return cancelled

    async def staff_end(self, actor: StaffActor, grant_id: UUID) -> Grant:
        actor.require(READ_PERMISSION)
        found = await self._existing(grant_id)
        if found.staff_user_id != actor.user_id:
            raise PermissionDeniedError("only the staff member it was given to can end it")
        ended = end(found, by_email=actor.email, now=self._clock())
        await self._store.save_grant(ended)
        await self._event(ended, "staff", actor.email, "ended early")
        await self._staff_audit(actor, ended, "support_access.end", "")
        return ended

    async def use(self, actor: StaffActor, grant_id: UUID, action: str, detail: str = "") -> Grant:
        """The check before staff act under a grant, and the event that records it. Only the
        staff member it was given to, only while it runs."""
        actor.require(READ_PERMISSION)
        found = await self._existing(grant_id)
        if found.staff_user_id != actor.user_id:
            raise PermissionDeniedError("this support access was given to someone else")
        if not found.active(self._clock()):
            raise PermissionDeniedError("this support access is not running")
        await self._event(found, "staff", actor.email, action, detail)
        return found

    async def events(self, grant_id: UUID, *, tenant_id: UUID | None = None) -> list[Event]:
        await self._existing(grant_id, tenant_id=tenant_id)
        return await self._store.events(grant_id)

    # ---- the organization ----------------------------------------------------------------

    async def client_list(
        self, actor: ClientActor, *, limit: int = 100, offset: int = 0
    ) -> tuple[list[Grant], int, list[Preapproval]]:
        await self.sweep(tenant_id=actor.tenant_id)
        grants, total = await self._store.grants(
            tenant_id=actor.tenant_id, limit=max(1, min(limit, 200)), offset=max(0, offset)
        )
        return grants, total, await self._store.preapprovals(actor.tenant_id)

    async def client_approve(self, actor: ClientActor, grant_id: UUID, note: str = "") -> Grant:
        found = await self._existing(grant_id, tenant_id=actor.tenant_id)
        approved = approve(
            found, by=actor.user_id, by_email=actor.email, note=note, now=self._clock()
        )
        await self._store.save_grant(approved)
        await self._event(approved, "client", actor.email, "approved", approved.decision_note)
        return approved

    async def client_deny(self, actor: ClientActor, grant_id: UUID, note: str) -> Grant:
        found = await self._existing(grant_id, tenant_id=actor.tenant_id)
        denied = deny(found, by=actor.user_id, by_email=actor.email, note=note, now=self._clock())
        await self._store.save_grant(denied)
        await self._event(denied, "client", actor.email, "denied", denied.decision_note)
        return denied

    async def client_end(self, actor: ClientActor, grant_id: UUID, note: str = "") -> Grant:
        found = await self._existing(grant_id, tenant_id=actor.tenant_id)
        ended = end(found, by_email=actor.email, now=self._clock())
        await self._store.save_grant(ended)
        await self._event(ended, "client", actor.email, "ended early", note)
        return ended

    async def add_preapproval(
        self,
        actor: ClientActor,
        *,
        max_hours: int,
        valid_days: int,
        staff_email: str = "",
        note: str = "",
    ) -> Preapproval:
        made = new_preapproval(
            id=new_id(),
            tenant_id=actor.tenant_id,
            max_hours=max_hours,
            valid_days=valid_days,
            staff_email=staff_email,
            note=note,
            by=actor.user_id,
            by_email=actor.email,
            now=self._clock(),
        )
        await self._store.add_preapproval(made)
        return made

    async def revoke_preapproval(self, actor: ClientActor, preapproval_id: UUID) -> Preapproval:
        found = await self._store.preapproval(preapproval_id)
        if found is None or found.tenant_id != actor.tenant_id:
            raise NotFoundError("that standing approval was not found")
        if found.revoked_at is not None:
            return found
        revoked = replace(found, revoked_by=actor.user_id, revoked_at=self._clock())
        await self._store.save_preapproval(revoked)
        return revoked


def state_label(state: GrantState) -> str:
    return STATE_LABELS[state]
