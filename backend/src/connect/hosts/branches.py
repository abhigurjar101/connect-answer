"""A branch's billing identity, kept by `tenants`, for the modules that need it.

Intake declares the `BillingBranch` port; the hosts wire it here on a tenant's session, so
Intake never imports the tenants module. The branch comes back as Intake's `BillingOffice`
(a `Branch` with its address and taxonomy code), with the organization's Availity submitter
id from coverage's Eligibility settings, for prior authorization requests. The same class
gives Intake every branch with its place (`BranchOffices`), for choosing the branch nearest
the patient.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.coverage.infrastructure.checks import SqlCheckStore
from connect.modules.intake.domain.billing import BillingOffice
from connect.modules.intake.domain.branch_choice import BranchOffice
from connect.modules.intake.domain.rules import Branch as IntakeBranch
from connect.modules.tenants.domain.organization import Branch as TenantBranch
from connect.modules.tenants.infrastructure.setup_repository import SqlBranchStore


class DefaultBillingBranch:
    """The organization's default branch for billing, as Intake's billing provider."""

    def __init__(self, session: AsyncSession) -> None:
        self._branches = SqlBranchStore(session)
        self._checks = SqlCheckStore(session)

    async def default_billing(self, tenant_id: UUID) -> IntakeBranch | None:
        found = await self._branches.default_billing(tenant_id)
        if found is None:
            return None
        return await self._office(tenant_id, found)

    async def offices(self, tenant_id: UUID) -> list[BranchOffice]:
        return [
            BranchOffice(
                id=branch.id,
                name=branch.name,
                zip=branch.address.postal_code,
                state=branch.address.state,
                city=branch.address.city,
                active=branch.active,
                default=branch.default_billing,
            )
            for branch in await self._branches.list(tenant_id)
        ]

    async def billing_for(self, tenant_id: UUID, branch_id: UUID) -> IntakeBranch | None:
        found = await self._branches.get(tenant_id, branch_id)
        if found is None or found.tenant_id != tenant_id or not found.active:
            return None
        return await self._office(tenant_id, found)

    async def _office(self, tenant_id: UUID, found: TenantBranch) -> BillingOffice:
        settings = await self._checks.settings(tenant_id)
        return BillingOffice(
            name=found.name,
            npi=found.npi,
            tax_id="".join(character for character in found.tax_id if character.isdigit()),
            address_line1=found.address.line1,
            address_line2=found.address.line2,
            city=found.address.city,
            state=found.address.state,
            zip=found.address.postal_code,
            phone=found.phone,
            taxonomy_code=found.taxonomy_code,
            submitter_id=settings.submitter_id if settings is not None else "",
        )
