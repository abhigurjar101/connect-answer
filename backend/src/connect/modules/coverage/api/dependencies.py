"""Composition root for the coverage routes.

The host builds one `CoverageRuntime` per process. It says where the lists of values come
from and how to ask whether a contact exists, so this module imports no other module but
`reference`'s types.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.coverage.application.authorizations import AuthorizationService
from connect.modules.coverage.application.checks import EligibilityChecks
from connect.modules.coverage.application.eligibility import EligibilityService
from connect.modules.coverage.application.master import (
    HistoryRecorder,
    PartyService,
    PayerDirectory,
    SourceIdService,
)
from connect.modules.coverage.application.payers import PayerService
from connect.modules.coverage.application.plans import PlanService
from connect.modules.coverage.application.policies import PolicyService
from connect.modules.coverage.application.ports import ListSource, People
from connect.modules.coverage.infrastructure.master_repository import (
    SqlHistoryStore,
    SqlPartyStore,
    SqlSourceIdStore,
)
from connect.modules.coverage.infrastructure.plans_repository import SqlPlanStore
from connect.modules.coverage.infrastructure.records import (
    SqlAuthorizationStore,
    SqlPolicyStore,
    SqlResultStore,
)
from connect.modules.coverage.infrastructure.repository import SqlPayerStore
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class CoverageRuntime:
    # The lists coverage checks fields against, on the tenant's session.
    lists: Callable[[AsyncSession], ListSource]
    # Whether a contact exists, on the tenant's session. `contacts` keeps them.
    people: Callable[[AsyncSession], People]


@dataclass(frozen=True, slots=True)
class CoverageClient:
    """Coverage for one signed-in person of one organization. Only the payers are needed
    by the payer routes; the rest are there for the records routes."""

    tenant_id: UUID
    user_id: UUID
    payers: PayerService
    policies: PolicyService | None = None
    results: EligibilityService | None = None
    authorizations: AuthorizationService | None = None
    plans: PlanService | None = None
    """A payer's plans and groups (t_0095)."""
    history: HistoryRecorder | None = None
    """The master history of payers, plans, administrators and networks (t_0107)."""
    parties: PartyService | None = None
    source_ids: SourceIdService | None = None
    directory: PayerDirectory | None = None

    def need_history(self) -> HistoryRecorder:
        if self.history is None:
            raise ServiceUnavailableError("coverage history is not configured")
        return self.history

    def need_parties(self) -> PartyService:
        if self.parties is None:
            raise ServiceUnavailableError("administrators and networks are not configured")
        return self.parties

    def need_source_ids(self) -> SourceIdService:
        if self.source_ids is None:
            raise ServiceUnavailableError("source ids are not configured")
        return self.source_ids

    def need_directory(self) -> PayerDirectory:
        if self.directory is None:
            raise ServiceUnavailableError("the payer directory is not configured")
        return self.directory

    def need_plans(self) -> PlanService:
        if self.plans is None:
            raise ServiceUnavailableError("plans and groups are not configured")
        return self.plans

    def need_policies(self) -> PolicyService:
        if self.policies is None:
            raise ServiceUnavailableError("policies are not configured")
        return self.policies

    def need_results(self) -> EligibilityService:
        if self.results is None:
            raise ServiceUnavailableError("eligibility results are not configured")
        return self.results

    def need_authorizations(self) -> AuthorizationService:
        if self.authorizations is None:
            raise ServiceUnavailableError("authorizations are not configured")
        return self.authorizations


def get_coverage_runtime(request: Request) -> CoverageRuntime | None:
    runtime = getattr(request.app.state, "coverage", None)
    return runtime if isinstance(runtime, CoverageRuntime) else None


async def get_coverage(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[CoverageRuntime | None, Depends(get_coverage_runtime)],
) -> AsyncIterator[CoverageClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use coverage")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            payers = SqlPayerStore(session)
            policies = SqlPolicyStore(session)
            history = HistoryRecorder(SqlHistoryStore(session))
            parties = SqlPartyStore(session)
            plan_store = SqlPlanStore(session)
            source_ids = SqlSourceIdStore(session)
            yield CoverageClient(
                tenant_id=tenant_id,
                user_id=principal.user_id,
                payers=PayerService(payers, history=history),
                policies=PolicyService(
                    policies, runtime.lists(session), runtime.people(session), payers=payers
                )
                if runtime is not None
                else None,
                results=EligibilityService(SqlResultStore(session), policies),
                authorizations=AuthorizationService(SqlAuthorizationStore(session), payers),
                plans=PlanService(plan_store, payers, history=history, parties=parties),
                history=history,
                parties=PartyService(parties, history=history),
                source_ids=SourceIdService(
                    source_ids, payers=payers, plans=plan_store, parties=parties, history=history
                ),
                directory=PayerDirectory(payers, source_ids),
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise


# ---- eligibility checks --------------------------------------------------------------------

NOT_SWITCHED_ON = (
    "Eligibility is not switched on for your organization yet. Contact Connect Answer."
)


class EligibilityNotSwitchedOn(PermissionDeniedError):
    """Neither Eligibility nor Intake is switched on. Its code lets a screen tell it apart
    from a missing permission."""

    code = "eligibility_not_switched_on"


@dataclass(frozen=True, slots=True)
class EligibilityRuntime:
    # The checks on a tenant's session, with this process's provider and catalogue.
    checks: Callable[[AsyncSession], EligibilityChecks]
    # Whether the organization may use eligibility (Eligibility or Intake switched on).
    switched_on: Callable[[UUID], Awaitable[bool]]


@dataclass(frozen=True, slots=True)
class EligibilityClient:
    tenant_id: UUID
    user_id: UUID
    checks: EligibilityChecks
    payers: PayerService


def get_eligibility_runtime(request: Request) -> EligibilityRuntime:
    runtime = getattr(request.app.state, "eligibility", None)
    if not isinstance(runtime, EligibilityRuntime):
        raise ServiceUnavailableError("eligibility is not configured")
    return runtime


async def get_eligibility(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[EligibilityRuntime, Depends(get_eligibility_runtime)],
) -> AsyncIterator[EligibilityClient]:
    """For an organization's own people, once Eligibility (or Intake) is switched on for it.
    The tenant in the path must be one the signed-in person belongs to."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use eligibility")
    require_tenant_access(principal, tenant_id)
    if not await runtime.switched_on(tenant_id):
        raise EligibilityNotSwitchedOn(NOT_SWITCHED_ON)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield EligibilityClient(
                tenant_id=tenant_id,
                user_id=principal.user_id,
                checks=runtime.checks(session),
                payers=PayerService(SqlPayerStore(session)),
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise
