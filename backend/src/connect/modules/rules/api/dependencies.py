"""Composition root for the rule set routes.

The host builds one `RulesRuntime` per process. It says how to build the rule service on a
tenant's session, with every module's kinds registered, so this module imports no other
module.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.rules.application.checks import CheckStudioService
from connect.modules.rules.application.lists import ListRulesService
from connect.modules.rules.application.runs import CheckRunService
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.application.words import CheckWriter
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class RulesRuntime:
    # The rule service on a tenant's session, with every module's kinds.
    service: Callable[[AsyncSession], RuleService]
    # The Check Studio on a tenant's session, with orders, billing, Intake and the work
    # queue wired by the host. None: the check catalog routes answer "not configured".
    studio: Callable[[AsyncSession], CheckStudioService] | None = None
    # Check runs, re-evaluations, what applies and monitoring (wave 3). None: those
    # routes answer "not configured".
    runs: Callable[[AsyncSession], CheckRunService] | None = None
    # Writes a draft custom check from a person's words (wave 3). None: not set up.
    writer: Callable[[Settings], CheckWriter] | None = None
    # The list checks, the payer prescription rules switch and the diagnosis mapping drafts
    # (wave 3), with the knowledge library and Intake wired by the host. None: "not
    # configured".
    lists: Callable[[AsyncSession], ListRulesService] | None = None


def get_rules_runtime(request: Request) -> RulesRuntime:
    runtime = getattr(request.app.state, "rules", None)
    if not isinstance(runtime, RulesRuntime):
        raise ServiceUnavailableError("rules are not configured")
    return runtime


@dataclass(frozen=True, slots=True)
class StudioClient:
    """The check catalog for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    studio: CheckStudioService


async def get_studio(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[RulesRuntime, Depends(get_rules_runtime)],
) -> AsyncIterator[StudioClient]:
    """For an organization's own people, as `get_rules`."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use checks")
    require_tenant_access(principal, tenant_id)
    if runtime.studio is None:
        raise ServiceUnavailableError("the check catalog is not configured")
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield StudioClient(
                tenant_id=tenant_id, user_id=principal.user_id, studio=runtime.studio(session)
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise


@dataclass(frozen=True, slots=True)
class RunsClient:
    """Check runs and the Studio's wave 3 tools for one signed-in person of one
    organization."""

    tenant_id: UUID
    user_id: UUID
    runs: CheckRunService
    studio: CheckStudioService
    writer: CheckWriter | None


async def get_runs(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[RulesRuntime, Depends(get_rules_runtime)],
) -> AsyncIterator[RunsClient]:
    """For an organization's own people, as `get_studio`."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use checks")
    require_tenant_access(principal, tenant_id)
    if runtime.runs is None or runtime.studio is None:
        raise ServiceUnavailableError("check runs are not configured")
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield RunsClient(
                tenant_id=tenant_id,
                user_id=principal.user_id,
                runs=runtime.runs(session),
                studio=runtime.studio(session),
                writer=runtime.writer(settings) if runtime.writer is not None else None,
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise


@dataclass(frozen=True, slots=True)
class RulesClient:
    """Rule sets for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    rules: RuleService


async def get_rules(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[RulesRuntime, Depends(get_rules_runtime)],
) -> AsyncIterator[RulesClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use rules")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield RulesClient(
                tenant_id=tenant_id, user_id=principal.user_id, rules=runtime.service(session)
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise


@dataclass(frozen=True, slots=True)
class ListsClient:
    """The list checks, payer prescription rules and diagnosis mappings for one person."""

    tenant_id: UUID
    user_id: UUID
    lists: ListRulesService


async def get_lists(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[RulesRuntime, Depends(get_rules_runtime)],
) -> AsyncIterator[ListsClient]:
    """For an organization's own people, as `get_rules`."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use checks")
    require_tenant_access(principal, tenant_id)
    if runtime.lists is None:
        raise ServiceUnavailableError("the list checks are not configured")
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield ListsClient(
                tenant_id=tenant_id, user_id=principal.user_id, lists=runtime.lists(session)
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise
