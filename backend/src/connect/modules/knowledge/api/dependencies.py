"""Composition root for the knowledge routes.

The host builds one `KnowledgeRuntime` per process (`composition/knowledge/wiring.py`): how to build
each use case on a platform session (the shared library) and on a tenant's session (its own sources,
proposals and golden cases), with the ports to rules, orders and documents wired, so this module
imports no other module.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.knowledge.application.assistant import PolicyRuleAssistant
from connect.modules.knowledge.application.benchmarks import BenchmarkService
from connect.modules.knowledge.application.library import LibraryService
from connect.modules.knowledge.application.search import PolicySearch
from connect.modules.knowledge.application.sources import LibraryUpdates, OrgSourceService
from connect.modules.knowledge.domain.sources import Viewer
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class KnowledgeRuntime:
    library: Callable[[AsyncSession], LibraryService]
    """The shared library on a platform session."""
    search: Callable[[AsyncSession, AsyncSession | None], Awaitable[PolicySearch]]
    """Policy search on a platform session and, for an organization, its own session."""
    sources: Callable[[AsyncSession], OrgSourceService]
    assistant: Callable[[AsyncSession, AsyncSession], PolicyRuleAssistant]
    """On the organization's session and a platform session (for library policies)."""
    updates: Callable[[AsyncSession, AsyncSession], LibraryUpdates]
    """On a platform session and the organization's session."""
    staff_library: Callable[[AsyncSession, AsyncSession | None], LibraryService] | None = None
    """The library on a platform session with the staff control-plane session (terms)."""
    benchmarks: Callable[[AsyncSession], BenchmarkService] | None = None
    """The benchmark dataset on the organization's session."""


@dataclass(frozen=True, slots=True)
class KnowledgeClient:
    """Knowledge for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    tenant: AsyncSession
    platform: AsyncSession
    runtime: KnowledgeRuntime
    roles: frozenset[str] = frozenset()

    @property
    def viewer(self) -> Viewer:
        """Who is looking, for sources restricted to named people or roles."""
        return Viewer(self.user_id, self.roles)


def get_knowledge_runtime(request: Request) -> KnowledgeRuntime:
    runtime = getattr(request.app.state, "knowledge", None)
    if not isinstance(runtime, KnowledgeRuntime):
        raise ServiceUnavailableError("the knowledge library is not configured")
    return runtime


async def get_knowledge(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[KnowledgeRuntime, Depends(get_knowledge_runtime)],
) -> AsyncIterator[KnowledgeClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use knowledge")
    require_tenant_access(principal, tenant_id)
    databases = get_databases(settings)
    platform = databases.platform()
    try:
        async with databases.tenant(tenant_id) as session:
            try:
                yield KnowledgeClient(
                    tenant_id, principal.user_id, session, platform, runtime, principal.roles
                )
                await session.commit()
                await platform.commit()
            except Exception:
                await session.rollback()
                await platform.rollback()
                raise
    finally:
        await platform.close()
