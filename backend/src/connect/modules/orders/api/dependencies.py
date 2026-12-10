"""Composition root for the order routes.

The host builds one `OrdersRuntime` per process. It says how to build the order service on
a tenant's session, with the lists, the branches, the check sources and the reopen guard
wired, so this module imports no other module but `reference`'s types.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.orders.application.actions import OrderActions
from connect.modules.orders.application.addresses import AddressChecks
from connect.modules.orders.application.delivery import DeliveryService
from connect.modules.orders.application.entry import OrderEntryService
from connect.modules.orders.application.forms import OrderFormService
from connect.modules.orders.application.insurance import InsuranceService
from connect.modules.orders.application.paperwork import PaperworkService
from connect.modules.orders.application.ports import ApprovalSetup
from connect.modules.orders.application.safety import SafetyChecklistService
from connect.modules.orders.application.service import OrderService
from connect.modules.orders.application.shipments import ShipmentService
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class OrderExtras:
    """An order's forms, its insurance, the actions on whole orders, and which order types
    need an approval, on one tenant's session."""

    forms: OrderFormService
    insurance: InsuranceService
    actions: OrderActions
    approvals: ApprovalSetup


@dataclass(frozen=True, slots=True)
class OrdersRuntime:
    # The order service on a tenant's session, with what it reads from other modules.
    service: Callable[[AsyncSession], OrderService]
    # An order's paperwork on a tenant's session, with documents, coverage, rules and the
    # work queue wired.
    paperwork: Callable[[AsyncSession], PaperworkService]
    # An order's stock and delivery on a tenant's session, with inventory wired. None:
    # the delivery routes answer that they are not configured.
    delivery: Callable[[AsyncSession], DeliveryService] | None = None
    # An order's shipments on a tenant's session, with the carrier, the partner and
    # documents wired. None: the shipment routes answer that they are not configured.
    shipments: Callable[[AsyncSession], ShipmentService] | None = None
    # An order's forms (printed through documents), its insurance (from coverage), and
    # copy, split, pickup, approval and bulk actions. None: those routes answer that they
    # are not configured.
    extras: Callable[[AsyncSession], OrderExtras] | None = None
    # Address checks for any screen (no session: nothing is kept). None: the address
    # routes answer that they are not configured.
    addresses: AddressChecks | None = None
    # An order's safety checklist (home safety, setup, education; wave 2). None: those
    # routes answer that they are not configured.
    safety: Callable[[AsyncSession], SafetyChecklistService] | None = None
    # Order entry switches, clinical reviews, disclosures and contract link (wave 3 H1).
    # None: those routes answer that they are not configured.
    entry: Callable[[AsyncSession], OrderEntryService] | None = None


@dataclass(frozen=True, slots=True)
class OrdersClient:
    """Orders for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    orders: OrderService
    paperwork: PaperworkService
    delivery: DeliveryService | None = None
    shipments: ShipmentService | None = None
    extras: OrderExtras | None = None
    user_email: str = ""
    """Printed as the witness on a signature page."""
    safety: SafetyChecklistService | None = None
    entry: OrderEntryService | None = None

    def need_extras(self) -> OrderExtras:
        if self.extras is None:
            raise ServiceUnavailableError("order forms, insurance and actions are not configured")
        return self.extras


def get_orders_runtime(request: Request) -> OrdersRuntime:
    runtime = getattr(request.app.state, "orders", None)
    if not isinstance(runtime, OrdersRuntime):
        raise ServiceUnavailableError("orders are not configured")
    return runtime


async def get_orders(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[OrdersRuntime, Depends(get_orders_runtime)],
) -> AsyncIterator[OrdersClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use orders")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield OrdersClient(
                tenant_id=tenant_id,
                user_id=principal.user_id,
                orders=runtime.service(session),
                paperwork=runtime.paperwork(session),
                delivery=runtime.delivery(session) if runtime.delivery else None,
                shipments=runtime.shipments(session) if runtime.shipments else None,
                extras=runtime.extras(session) if runtime.extras else None,
                user_email=principal.email,
                safety=runtime.safety(session) if runtime.safety else None,
                entry=runtime.entry(session) if runtime.entry else None,
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise
