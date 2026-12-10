"""Composition root for the rule test bench's routes (GF4).

The host builds one `RuleBenchRuntime` per process: how to build the bench on a tenant's
session, with every owner's judge, past orders and the knowledge module's golden cases
wired, so this module imports no other module.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.rules.application.bench import RuleBenchService
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class RuleBenchRuntime:
    service: Callable[[AsyncSession], RuleBenchService]


def get_rule_bench_runtime(request: Request) -> RuleBenchRuntime:
    runtime = getattr(request.app.state, "rule_bench", None)
    if not isinstance(runtime, RuleBenchRuntime):
        raise ServiceUnavailableError("the rule test bench is not configured")
    return runtime


@dataclass(frozen=True, slots=True)
class BenchClient:
    """The rule test bench for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    bench: RuleBenchService


async def get_bench(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[RuleBenchRuntime, Depends(get_rule_bench_runtime)],
) -> AsyncIterator[BenchClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use rules")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield BenchClient(
                tenant_id=tenant_id, user_id=principal.user_id, bench=runtime.service(session)
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_bench_reading(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[RuleBenchRuntime, Depends(get_rule_bench_runtime)],
) -> AsyncIterator[BenchClient]:
    """As `get_bench`, for a route that only reads: whatever happens, the transaction is
    rolled back, so trying a rule can never write anything."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use rules")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield BenchClient(
                tenant_id=tenant_id, user_id=principal.user_id, bench=runtime.service(session)
            )
        finally:
            await session.rollback()
