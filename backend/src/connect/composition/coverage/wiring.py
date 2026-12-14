"""Coverage, and the wiring from a module's port to it.

`coverage` imports no other module but `reference`'s types. Its lists are added to the
reference registry in `composition/reference/wiring.py`. A policy covers one of the client's
contacts: whether the contact exists is asked of the `contacts` module here, as no database key
joins the two modules' tables. When contacts merges two people, their policies and eligibility
results follow (see `composition/contacts/wiring.py`).
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.contacts.wiring import contact_service
from connect.composition.reference.wiring import owner_lists
from connect.modules.coverage.api.dependencies import CoverageRuntime
from connect.modules.coverage.application.authorizations import AuthorizationService
from connect.modules.coverage.application.eligibility import EligibilityService
from connect.modules.coverage.application.master import HistoryRecorder
from connect.modules.coverage.application.payers import PayerService
from connect.modules.coverage.application.policies import PolicyService
from connect.modules.coverage.domain.lists import OWNER as COVERAGE_LISTS
from connect.modules.coverage.domain.payer_class import payer_class_of
from connect.modules.coverage.domain.plans import match_plan
from connect.modules.coverage.infrastructure.master_repository import SqlHistoryStore
from connect.modules.coverage.infrastructure.plans_repository import SqlPlanStore
from connect.modules.coverage.infrastructure.records import (
    SqlAuthorizationStore,
    SqlPolicyStore,
    SqlResultStore,
)
from connect.modules.coverage.infrastructure.repository import SqlPayerStore

coverage_lists = owner_lists(COVERAGE_LISTS)


class ContactPeople:
    """Whether a contact exists, asked of `contacts` on the tenant's session."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def exists(self, tenant_id: UUID, contact_id: UUID) -> bool:
        return await contact_service(self._session).get(tenant_id, contact_id) is not None


def payer_service(session: AsyncSession) -> PayerService:
    """The payers on a tenant's session: what a module's own port is wired to."""
    return PayerService(SqlPayerStore(session), history=HistoryRecorder(SqlHistoryStore(session)))


class CoveragePayerClasses:
    """GF1: the class of a payer as rules read it, on the tenant's session: the class of the
    payer's plan a policy names (its code, spaces and case ignored) first, then the payer's
    own, then the default from the payer record. Empty: not known. Wired to Intake's
    `PayerClasses` port and read by the order checks' facts."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def class_of(self, tenant_id: UUID, payer_id: str, plan_number: str) -> str:
        if not payer_id.strip():
            return ""
        payer = await SqlPayerStore(self._session).get(tenant_id, payer_id.strip())
        if payer is None:
            return ""
        plan = (
            match_plan(
                await SqlPlanStore(self._session).of_payer(tenant_id, payer.payer_id),
                "plan",
                plan_number,
            )
            if plan_number.strip()
            else None
        )
        return payer_class_of(payer, plan).code


def policy_service(session: AsyncSession) -> PolicyService:
    """A person's policies on a tenant's session."""
    return PolicyService(SqlPolicyStore(session), coverage_lists(session), ContactPeople(session))


def eligibility_service(session: AsyncSession) -> EligibilityService:
    """The eligibility results on a tenant's session."""
    return EligibilityService(SqlResultStore(session), SqlPolicyStore(session))


def authorization_service(session: AsyncSession) -> AuthorizationService:
    """The authorizations on a tenant's session."""
    return AuthorizationService(SqlAuthorizationStore(session), SqlPayerStore(session))


def build_coverage_runtime() -> CoverageRuntime:
    return CoverageRuntime(lists=coverage_lists, people=ContactPeople)
