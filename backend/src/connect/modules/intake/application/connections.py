"""The Connections screen: which fax route a client uses and whether Parachute is pulled.

Looking shows whether an account is kept for each vendor, never the account itself.
Saving is audited (who, the route, Parachute on or off).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from connect.modules.intake.application.ports import ConnectionStore, Store
from connect.modules.intake.domain.connections import (
    Connections,
    FaxRoute,
    changed_connections,
)
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import NotFoundError, ValidationError
from connect.platform.common.time import utcnow


@dataclass(frozen=True, slots=True)
class ConnectionsView:
    connections: Connections
    accounts: dict[FaxRoute, bool]
    """Whether an account is kept for each vendor route (the mailbox: always False)."""
    vendors_enabled: bool
    parachute_missing: tuple[str, ...]
    """What is missing before Parachute can be pulled, in words. Empty: ready."""
    fax_gateway: str


class ConnectionsDesk:
    def __init__(
        self,
        connections: ConnectionStore,
        store: Store,
        *,
        accounts: Callable[[UUID, FaxRoute], bool],
        vendors_enabled: bool,
        parachute_missing: Callable[[UUID], Sequence[str]],
        audit: AuditLog | None = None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._connections = connections
        self._store = store
        self._accounts = accounts
        self._vendors_enabled = vendors_enabled
        self._parachute_missing = parachute_missing
        self._audit = audit
        self._now = now

    async def view(self, tenant_id: UUID, *, agent_missing: Sequence[str] = ()) -> ConnectionsView:
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("the Intake employee is not hired")
        found = await self._connections.connections(tenant_id)
        return ConnectionsView(
            connections=found,
            accounts={
                "mailbox": False,
                "efax": self._accounts(tenant_id, "efax"),
                "faxage": self._accounts(tenant_id, "faxage"),
            },
            vendors_enabled=self._vendors_enabled,
            # Parachute switched off: nothing is missing, so nothing asks for its login.
            parachute_missing=(
                (*agent_missing, *self._parachute_missing(tenant_id)) if found.parachute_on else ()
            ),
            fax_gateway=agent.settings.fax_gateway,
        )

    async def save(
        self,
        tenant_id: UUID,
        *,
        by: UUID,
        fax_route: FaxRoute,
        parachute_on: bool | None = None,
        agent_missing: Sequence[str] = (),
    ) -> ConnectionsView:
        """`parachute_on` None keeps Parachute's switch as it is. It is switched on only on
        Connections → Logins, where the written-permission confirm is asked (P35); here it
        may only be switched off."""
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("the Intake employee is not hired")
        old = await self._connections.connections(tenant_id)
        if parachute_on and not old.parachute_on:
            raise ValidationError(
                "Switch Parachute on in Connections → Logins, where its written permission "
                "is confirmed."
            )
        if parachute_on is None:
            parachute_on = old.parachute_on
        changed = changed_connections(
            old,
            fax_route=fax_route,
            parachute_on=parachute_on,
            fax_gateway=agent.settings.fax_gateway,
            by=by,
            now=self._now(),
        )
        await self._connections.save_connections(changed)
        if self._audit is not None:
            await self._audit.record(
                AuditRecord(
                    actor_kind="user",
                    actor_id=by,
                    action="intake.connections.save",
                    target_type="intake_connections",
                    target_id=str(tenant_id),
                    detail={"fax_route": fax_route, "parachute_on": parachute_on},
                )
            )
        return await self.view(tenant_id, agent_missing=agent_missing)
