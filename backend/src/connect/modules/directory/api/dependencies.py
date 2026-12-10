"""Composition root for the directory routes.

The host builds one `DirectoryRuntime` per process. It says where the directory's lists of
values come from, who the organization's people are (a rep must be one), and which public
NPI sources are switched on, so this module imports no other module but `reference`'s
types.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.integrations.ports import ExclusionList, NpiSearch, PractitionerEnrollment
from connect.modules.directory.application.exclusions import ExclusionService, ReviewQueue
from connect.modules.directory.application.groups import GroupService
from connect.modules.directory.application.ports import ListSource, Members
from connect.modules.directory.application.registry import RegistryService
from connect.modules.directory.application.service import DirectoryService
from connect.modules.directory.infrastructure.exclusions_repository import SqlExclusionStore
from connect.modules.directory.infrastructure.repository import SqlDirectoryStore, SqlGroupStore
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class DirectoryRuntime:
    # The lists the directory checks fields against, on the tenant's session.
    lists: Callable[[AsyncSession], ListSource]
    # Whether someone is one of the organization's people, on the tenant's session.
    members: Callable[[AsyncSession], Members] | None = None
    # The public NPI registry's search; None while it is switched off.
    registry: NpiSearch | None = None
    # CMS's Order and Referring data (PECOS); None while it is switched off.
    enrollment: PractitionerEnrollment | None = None
    # The public exclusion lists switched on (the OIG's LEIE; SAM.gov needs an account).
    # Empty: screening records "not checked" for a person to review.
    exclusion_lists: tuple[ExclusionList, ...] = ()
    # Where a possible match or a failed lookup is given to a person, on the tenant's
    # session. None: the screening is kept without a review item.
    review: Callable[[AsyncSession], ReviewQueue] | None = None


@dataclass(frozen=True, slots=True)
class DirectoryClient:
    """The directory for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    service: DirectoryService
    groups: GroupService
    registry: RegistryService
    exclusions: ExclusionService | None = None


def get_directory_runtime(request: Request) -> DirectoryRuntime:
    runtime = getattr(request.app.state, "directory", None)
    if not isinstance(runtime, DirectoryRuntime):
        raise ServiceUnavailableError("the directory is not configured")
    return runtime


async def get_directory(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[DirectoryRuntime, Depends(get_directory_runtime)],
) -> AsyncIterator[DirectoryClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use the directory")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            service = DirectoryService(
                SqlDirectoryStore(session),
                runtime.lists(session),
                members=runtime.members(session) if runtime.members else None,
            )
            yield DirectoryClient(
                tenant_id=tenant_id,
                user_id=principal.user_id,
                service=service,
                groups=GroupService(service, SqlGroupStore(session)),
                registry=RegistryService(
                    service, search=runtime.registry, enrollment=runtime.enrollment
                ),
                exclusions=ExclusionService(
                    service,
                    SqlExclusionStore(session),
                    lists=runtime.exclusion_lists,
                    review=runtime.review(session) if runtime.review else None,
                ),
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise
