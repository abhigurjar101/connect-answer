"""Composition root for the billing routes.

The host builds one `BillingRuntime` per process. It says how to build each billing
service on a tenant's session, with the modules around billing wired to its ports, so
billing imports no other module.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.billing.application.card_on_file import CardOnFileService
from connect.modules.billing.application.claim_work import ClaimWorkService
from connect.modules.billing.application.claims import ClaimService
from connect.modules.billing.application.coding import ClaimCodingService
from connect.modules.billing.application.contracts import ContractService
from connect.modules.billing.application.edi import EdiService
from connect.modules.billing.application.extras import BillingExtrasService
from connect.modules.billing.application.fee_governance import FeeGovernanceService
from connect.modules.billing.application.payments import PatientAccountService
from connect.modules.billing.application.pricing import PricingService
from connect.modules.billing.application.remittance import RemittanceService
from connect.modules.billing.application.revenue import RevenueReview
from connect.modules.billing.application.routing import RoutingService
from connect.modules.billing.application.statements import StatementService
from connect.modules.billing.application.switches import BillingSwitchService
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import granted_level
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import BILLING_CONTRACT_RATES_SEE, Level
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class BillingRuntime:
    pricing: Callable[[AsyncSession], PricingService]
    claims: Callable[[AsyncSession], ClaimService]
    remittances: Callable[[AsyncSession], RemittanceService]
    payments: Callable[[AsyncSession], PatientAccountService]
    cards: Callable[[AsyncSession], CardOnFileService] | None = None
    work: Callable[[AsyncSession], ClaimWorkService] | None = None
    statements: Callable[[AsyncSession], StatementService] | None = None
    edi: Callable[[AsyncSession], EdiService] | None = None
    extras: Callable[[AsyncSession], BillingExtrasService] | None = None
    contracts: Callable[[AsyncSession], ContractService] | None = None
    routing: Callable[[AsyncSession], RoutingService] | None = None
    revenue: Callable[[AsyncSession], RevenueReview] | None = None
    """The revenue review (wave 2). None: its routes answer that it is not configured."""
    coding: Callable[[AsyncSession], ClaimCodingService] | None = None
    switches: Callable[[AsyncSession], BillingSwitchService] | None = None
    """Billing's safety switches (wave 3). None: their routes answer not configured."""
    governance: Callable[[AsyncSession], FeeGovernanceService] | None = None
    """Fee version approval, contract precedence and column maps (t_0107)."""


@dataclass(frozen=True, slots=True)
class BillingClient:
    """Billing for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    pricing: PricingService
    claims: ClaimService
    remittances: RemittanceService
    payments: PatientAccountService
    cards: CardOnFileService | None = None
    work_service: ClaimWorkService | None = None
    statement_service: StatementService | None = None
    edi_service: EdiService | None = None
    extras_service: BillingExtrasService | None = None
    contracts_service: ContractService | None = None
    routing_service: RoutingService | None = None
    coding_service: ClaimCodingService | None = None
    rates_check: Callable[[], Awaitable[bool]] | None = None
    """Whether the person may see restricted contract rates (`billing.contracts.rates`)."""
    revenue_service: RevenueReview | None = None
    switches_service: BillingSwitchService | None = None

    @property
    def switches(self) -> BillingSwitchService:
        if self.switches_service is None:
            raise ServiceUnavailableError("billing's safety switches are not configured")
        return self.switches_service

    governance_service: FeeGovernanceService | None = None

    @property
    def governance(self) -> FeeGovernanceService:
        if self.governance_service is None:
            raise ServiceUnavailableError("fee schedule approval is not configured")
        return self.governance_service

    @property
    def revenue(self) -> RevenueReview:
        if self.revenue_service is None:
            raise ServiceUnavailableError("the revenue review is not configured")
        return self.revenue_service

    async def sees_rates(self) -> bool:
        return await self.rates_check() if self.rates_check is not None else False

    @property
    def contracts(self) -> ContractService:
        if self.contracts_service is None:
            raise ServiceUnavailableError("contracts are not configured")
        return self.contracts_service

    @property
    def coding(self) -> ClaimCodingService:
        if self.coding_service is None:
            raise ServiceUnavailableError("claim narratives and modifiers are not configured")
        return self.coding_service

    @property
    def routing(self) -> RoutingService:
        if self.routing_service is None:
            raise ServiceUnavailableError("claim routing is not configured")
        return self.routing_service

    @property
    def extras(self) -> BillingExtrasService:
        if self.extras_service is None:
            raise ServiceUnavailableError("fees, code lists and EOB reading are not configured")
        return self.extras_service

    @property
    def edi(self) -> EdiService:
        if self.edi_service is None:
            raise ServiceUnavailableError("claim files and the clearinghouse are not configured")
        return self.edi_service

    @property
    def work(self) -> ClaimWorkService:
        if self.work_service is None:
            raise ServiceUnavailableError("working claims is not configured")
        return self.work_service

    @property
    def statements(self) -> StatementService:
        if self.statement_service is None:
            raise ServiceUnavailableError("statements are not configured")
        return self.statement_service


def _rates_check(session: AsyncSession, user_id: UUID) -> Callable[[], Awaitable[bool]]:
    async def check() -> bool:
        return await granted_level(session, user_id, BILLING_CONTRACT_RATES_SEE) >= Level.READ

    return check


def get_billing_runtime(request: Request) -> BillingRuntime:
    runtime = getattr(request.app.state, "patient_billing", None)
    if not isinstance(runtime, BillingRuntime):
        raise ServiceUnavailableError("billing is not configured")
    return runtime


async def get_billing(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[BillingRuntime, Depends(get_billing_runtime)],
) -> AsyncIterator[BillingClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use billing")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield BillingClient(
                tenant_id=tenant_id,
                user_id=principal.user_id,
                pricing=runtime.pricing(session),
                claims=runtime.claims(session),
                remittances=runtime.remittances(session),
                payments=runtime.payments(session),
                cards=runtime.cards(session) if runtime.cards is not None else None,
                work_service=runtime.work(session) if runtime.work is not None else None,
                statement_service=(
                    runtime.statements(session) if runtime.statements is not None else None
                ),
                edi_service=runtime.edi(session) if runtime.edi is not None else None,
                extras_service=runtime.extras(session) if runtime.extras is not None else None,
                contracts_service=(
                    runtime.contracts(session) if runtime.contracts is not None else None
                ),
                routing_service=runtime.routing(session) if runtime.routing is not None else None,
                coding_service=runtime.coding(session) if runtime.coding is not None else None,
                rates_check=_rates_check(session, principal.user_id),
                revenue_service=runtime.revenue(session) if runtime.revenue is not None else None,
                switches_service=(
                    runtime.switches(session) if runtime.switches is not None else None
                ),
                governance_service=(
                    runtime.governance(session) if runtime.governance is not None else None
                ),
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise


@dataclass(frozen=True, slots=True)
class BillingEvents:
    """The payment provider's notices for one organization. Nobody signs in: the notice's
    signature is verified by the provider's port, and only the provider's own answer
    settles a request."""

    settings: Settings
    runtime: BillingRuntime

    async def take(self, tenant_id: UUID, body: bytes, signature: str) -> bool:
        async with get_databases(self.settings).tenant(tenant_id) as session:
            try:
                taken = await self.runtime.payments(session).take_event(tenant_id, body, signature)
                await session.commit()
                return taken
            except Exception:
                await session.rollback()
                raise


def get_billing_events(
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[BillingRuntime, Depends(get_billing_runtime)],
) -> BillingEvents:
    return BillingEvents(settings=settings, runtime=runtime)
