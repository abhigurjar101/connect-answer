"""Shipping: the carriers, the fulfilment partner, the address check, and how orders keep a
label and raise a shipment that needs a person.

On a developer's machine (`CONNECT_ENV=local`) the local fakes in
`connect.integrations.shipping.fake` and `connect.integrations.address.fake` stand in, one
per process. Anywhere else each vendor is used only when its own settings are filled in
(the owner's account; `platform/config/settings.py`): UPS, FedEx and USPS behind one
`CarrierRouter`, VGM as the fulfilment partner, the USPS Addresses API for address checks.
With none set up the answer is "not connected". A label is kept by `documents` as a
document of the order. The ship-from address is the named branch, else the
organization's default branch for billing, else its first active branch with an address,
asked of `tenants`.
"""

from __future__ import annotations

from functools import cache
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.workqueue.wiring import workqueue_service
from connect.integrations.address.fake import FakeAddressCheck
from connect.integrations.address.usps import UspsAddressCheck
from connect.integrations.fulfilment.vgm import VgmFulfilment
from connect.integrations.ports import AddressCheck, Fulfilment, ShipAddress, Shipper
from connect.integrations.shipping.fake import FakeFulfilment, FakeShipper
from connect.integrations.shipping.fedex import FedexShipper
from connect.integrations.shipping.router import CarrierRouter
from connect.integrations.shipping.ups import UpsShipper
from connect.integrations.shipping.usps import UspsShipper
from connect.modules.documents.application.service import DocumentService
from connect.modules.orders.domain.shipments import Shipment
from connect.modules.tenants.domain.organization import Branch
from connect.modules.tenants.infrastructure.setup_repository import SqlBranchStore
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings

ORDER_OWNER = "order"
LABEL_KIND = "OT"
"""Other: the client's document list has no shipping label kind."""
SHIPMENT_EXCEPTION = "shipment_exception"
"""The kind of "Needs you" item orders raises for a shipment that needs a person."""


@cache
def _fakes() -> tuple[FakeShipper, FakeFulfilment, FakeAddressCheck]:
    return FakeShipper(), FakeFulfilment(), FakeAddressCheck()


@cache
def _ups(client_id: str, secret: str, account: str, base: str) -> UpsShipper:
    return UpsShipper(
        client_id=client_id, client_secret=secret, account_number=account, base_url=base
    )


@cache
def _fedex(client_id: str, secret: str, account: str, base: str) -> FedexShipper:
    return FedexShipper(
        client_id=client_id, client_secret=secret, account_number=account, base_url=base
    )


@cache
def _usps(
    client_id: str,
    secret: str,
    base: str,
    crid: str,
    mid: str,
    manifest: str,
    account: str,
    kind: str,
) -> UspsShipper:
    return UspsShipper(
        client_id=client_id,
        client_secret=secret,
        base_url=base,
        crid=crid,
        mid=mid,
        manifest_mid=manifest,
        account_number=account,
        account_type=kind,
    )


@cache
def _usps_address(client_id: str, secret: str, base: str) -> UspsAddressCheck:
    return UspsAddressCheck(client_id=client_id, client_secret=secret, base_url=base)


@cache
def _vgm(base: str, key: str, account: str) -> VgmFulfilment:
    return VgmFulfilment(base_url=base, api_key=key, account=account)


def build_carriers(settings: Settings) -> Shipper | None:
    """The carriers whose accounts are set up, behind one router; none: None."""
    s = settings
    carriers: dict[str, Shipper] = {}
    ups = _ups(s.ups_client_id, s.ups_client_secret, s.ups_account_number, s.ups_base_url)
    if ups.configured:
        carriers["ups"] = ups
    fedex = _fedex(
        s.fedex_client_id, s.fedex_client_secret, s.fedex_account_number, s.fedex_base_url
    )
    if fedex.configured:
        carriers["fedex"] = fedex
    usps = _usps(
        s.usps_client_id,
        s.usps_client_secret,
        s.usps_base_url,
        s.usps_crid,
        s.usps_mid,
        s.usps_manifest_mid,
        s.usps_account_number,
        s.usps_account_type,
    )
    if usps.configured:
        carriers["usps"] = usps
    return CarrierRouter(carriers) if carriers else None


def build_shipping(settings: Settings) -> tuple[Shipper | None, Fulfilment | None]:
    if settings.env == "local":
        shipper, partner, _check = _fakes()
        return shipper, partner
    vgm = _vgm(settings.vgm_base_url, settings.vgm_api_key, settings.vgm_account)
    return build_carriers(settings), (vgm if vgm.configured else None)


def build_address_check(settings: Settings) -> AddressCheck | None:
    if settings.env == "local":
        return _fakes()[2]
    usps = _usps_address(
        settings.usps_client_id, settings.usps_client_secret, settings.usps_base_url
    )
    return usps if usps.configured else None


def _whole(branch: Branch) -> ShipAddress | None:
    where = branch.address
    if not (where.line1 and where.city and where.state and where.postal_code):
        return None
    return ShipAddress(
        name=branch.name,
        line1=where.line1,
        line2=where.line2,
        city=where.city,
        state=where.state,
        postal_code=where.postal_code,
        phone=branch.phone,
    )


class BranchShipFrom:
    def __init__(self, session: AsyncSession) -> None:
        self._branches = SqlBranchStore(session)

    async def address(self, tenant_id: UUID, branch_id: UUID | None = None) -> ShipAddress | None:
        if branch_id is not None:
            named = await self._branches.get(tenant_id, branch_id)
            return _whole(named) if named is not None and named.active else None
        default = await self._branches.default_billing(tenant_id)
        candidates = [default] if default is not None else []
        candidates += [b for b in await self._branches.list(tenant_id) if b.active]
        for branch in candidates:
            found = _whole(branch)
            if found is not None:
                return found
        return None


class LabelDocuments:
    """A label kept as a document of the order, by `documents`, of the kind "Other"."""

    def __init__(self, documents: DocumentService) -> None:
        self._documents = documents

    async def keep(
        self, tenant_id: UUID, order_id: UUID, title: str, data: bytes, *, by: UUID
    ) -> UUID:
        document = await self._documents.upload(
            tenant_id,
            by,
            owner_type=ORDER_OWNER,
            owner_id=order_id,
            kind=LABEL_KIND,
            title=title,
            data=data,
            content_type="application/pdf",
            page_count=1,
        )
        return document.id


class ShipmentNeedsYou:
    """A "Needs you" item on the order for a shipment that needs a person (a backorder or
    a hold at the partner, a carrier's exception), kept by `workqueue`. Orders does not
    settle it: a person closes it once the shipment is sorted out."""

    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def raise_exception(self, tenant_id: UUID, shipment: Shipment, summary: str) -> None:
        await self._work.raise_item(
            WorkItem(
                id=uuid4(),
                tenant_id=tenant_id,
                kind=SHIPMENT_EXCEPTION,
                record_type=ORDER_OWNER,
                record_id=shipment.order_id,
                summary=summary,
                raised_by="shipments",
                raised_by_module="orders",
                opened_at=utcnow(),
                details={
                    "shipment_id": str(shipment.id),
                    "via": shipment.via,
                    "direction": shipment.direction,
                },
                source="orders",
            )
        )
