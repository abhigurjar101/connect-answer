"""Edit locks over HTTP, under `/tenants/{tenant_id}/locks/{record_type}/{record_id}`.

Looking, taking, keeping and giving back a lock need read access to the record's kind
(`orders.see` for an order, `contacts.see` for a contact): the lock only says who is
editing. Taking a lock over from someone else needs `records.take_over`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import needs, require_permission
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.locks.locks import (
    HEARTBEAT_SECONDS,
    LOCK_SECONDS,
    EditLocks,
    LockState,
    RecordType,
)
from connect.platform.locks.store import SqlLockStore
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import (
    CONTACTS_SEE,
    ORDERS_SEE,
    RECORDS_TAKE_OVER,
    Level,
)
from connect.platform.security.policies import require_tenant_access

router = APIRouter(prefix="/tenants/{tenant_id}/locks", tags=["locks"])


@dataclass(frozen=True, slots=True)
class LockClient:
    tenant_id: UUID
    user_id: UUID
    locks: EditLocks


async def get_locks(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[LockClient]:
    """For the organization's own people. Each route asks for read access to the record's
    kind; taking over asks for `records.take_over` as well."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to edit records")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield LockClient(tenant_id, principal.user_id, EditLocks(SqlLockStore(session)))
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Client = Annotated[LockClient, Depends(get_locks)]


class PlatformEditLockModel(BaseModel):
    record_type: str
    record_id: UUID
    held: bool
    """Someone holds the record now."""
    mine: bool
    """The person asking holds it: they may edit."""
    held_by: UUID | None
    acquired_at: datetime | None
    expires_at: datetime | None
    taken_from: UUID | None
    """When the holder took it over from someone else: who."""
    lock_seconds: int = LOCK_SECONDS
    heartbeat_seconds: int = HEARTBEAT_SECONDS

    @classmethod
    def of(cls, state: LockState) -> PlatformEditLockModel:
        lock = state.lock
        return cls(
            record_type=state.record_type,
            record_id=state.record_id,
            held=lock is not None,
            mine=state.mine,
            held_by=lock.held_by if lock else None,
            acquired_at=lock.acquired_at if lock else None,
            expires_at=lock.expires_at if lock else None,
            taken_from=lock.taken_from if lock else None,
        )


def _add_routes(kind: RecordType, see: str, noun: str) -> None:
    """The five lock routes of one kind of record, each declaring its permission."""
    looks = needs(see, Level.READ)
    takes = needs(RECORDS_TAKE_OVER, Level.WRITE)

    async def get_lock(record_id: UUID, client: Client) -> PlatformEditLockModel:
        return PlatformEditLockModel.of(
            await client.locks.state(client.tenant_id, kind, record_id, client.user_id)
        )

    async def take_lock(record_id: UUID, client: Client) -> PlatformEditLockModel:
        return PlatformEditLockModel.of(
            await client.locks.try_lock(client.tenant_id, kind, record_id, client.user_id)
        )

    async def keep_lock(record_id: UUID, client: Client) -> PlatformEditLockModel:
        return PlatformEditLockModel.of(
            await client.locks.heartbeat(client.tenant_id, kind, record_id, client.user_id)
        )

    async def release_lock(record_id: UUID, client: Client) -> PlatformEditLockModel:
        return PlatformEditLockModel.of(
            await client.locks.release(client.tenant_id, kind, record_id, client.user_id)
        )

    async def take_over_lock(record_id: UUID, client: Client) -> PlatformEditLockModel:
        return PlatformEditLockModel.of(
            await client.locks.take_over(client.tenant_id, kind, record_id, client.user_id)
        )

    path = f"/{kind}/{{record_id}}"
    router.add_api_route(
        path,
        get_lock,
        methods=["GET"],
        name=f"get_{kind}_edit_lock",
        summary=f"Who is editing the {noun} now",
        **looks,
    )
    router.add_api_route(
        path,
        take_lock,
        methods=["POST"],
        name=f"take_{kind}_edit_lock",
        summary=f"Take the {noun}'s lock when it is free, or renew ours",
        description="When someone else holds it nothing changes and the answer names them.",
        **looks,
    )
    router.add_api_route(
        f"{path}/heartbeat",
        keep_lock,
        methods=["POST"],
        name=f"keep_{kind}_edit_lock",
        summary="Keep our lock; sent every 30 seconds while the record is open for editing",
        **looks,
    )
    router.add_api_route(
        path,
        release_lock,
        methods=["DELETE"],
        name=f"release_{kind}_edit_lock",
        summary="Give our lock back; someone else's is left as it is",
        **looks,
    )
    router.add_api_route(
        f"{path}/take-over",
        take_over_lock,
        methods=["POST"],
        name=f"take_over_{kind}_edit_lock",
        summary=f"Take the {noun}'s lock from whoever holds it",
        description="Their screen turns read-only at its next heartbeat.",
        dependencies=[*takes["dependencies"], Depends(require_permission(see, Level.READ))],
        openapi_extra=takes["openapi_extra"],
    )


_add_routes("order", ORDERS_SEE, "order")
_add_routes("contact", CONTACTS_SEE, "contact")
