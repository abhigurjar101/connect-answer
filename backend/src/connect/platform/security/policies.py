"""Permission checks used by module HTTP routes."""

from uuid import UUID

from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.tenancy.directory import ModuleAccess


def require_staff(principal: Principal) -> None:
    if principal.kind != "staff":
        raise PermissionDeniedError("staff access required")


def require_tenant_access(principal: Principal, tenant_id: UUID) -> None:
    if not principal.allows_tenant(tenant_id):
        raise PermissionDeniedError("tenant access denied")


async def require_module(
    principal: Principal, access: ModuleAccess, tenant_id: UUID, module: str
) -> None:
    """Refuse a client whose tenant does not have this module. A module's routes call
    this after `require_tenant_access`. Staff are not limited by a tenant's modules."""
    if principal.kind == "staff":
        return
    if module not in await access.enabled(tenant_id):
        raise PermissionDeniedError("this module is not turned on for your organization")
