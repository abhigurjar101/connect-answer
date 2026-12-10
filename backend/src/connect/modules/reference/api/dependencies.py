"""Composition root for the reference routes.

The host builds one `ReferenceRuntime` per process with the lists every module offers.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request

from connect.modules.reference.application.lists import ListRegistry, ReferenceLists
from connect.modules.reference.application.records import RecordRegistry, SetupRecords
from connect.modules.reference.infrastructure.records import SqlRecordStore
from connect.modules.reference.infrastructure.repository import SqlListStore
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class ReferenceRuntime:
    # Every list the modules offer, added when the process starts.
    registry: ListRegistry
    # Every setup record list the modules offer.
    records: RecordRegistry = field(default_factory=RecordRegistry)


def get_reference_runtime(request: Request) -> ReferenceRuntime:
    runtime = getattr(request.app.state, "reference", None)
    if not isinstance(runtime, ReferenceRuntime):
        raise ServiceUnavailableError("the lists of values are not configured")
    return runtime


async def get_reference_lists(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[ReferenceRuntime, Depends(get_reference_runtime)],
) -> AsyncIterator[ReferenceLists]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to see these lists")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield ReferenceLists(SqlListStore(session), runtime.registry)
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_setup_records(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[ReferenceRuntime, Depends(get_reference_runtime)],
) -> AsyncIterator[SetupRecords]:
    """The setup record lists, for an organization's own people, checked like the lists."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to see these lists")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield SetupRecords(SqlRecordStore(session), runtime.records)
            await session.commit()
        except Exception:
            await session.rollback()
            raise
