"""Fulfilment (orders): serial and lot scans, per-item scan settings, dispensed units and
candidate masks, and the wiring from its ports to other modules.

`orders` imports no other module. Here, on the tenant's session:

- **Stock items and serial units** are read from `inventory`'s tables (read only), as
  `OrderStock` already reaches its service for holds.
- **Device records** come from the knowledge library's published AccessGUDID release
  (`fda_gudid`, platform database). With no published release the lookup answers nothing
  and a scan is matched by the organization's own device identifiers and serials.
- **Document signals** for candidate masks are asked of `documents`' own search (the words
  index of the order's documents); a document is named in a reason, never quoted.
- **Earlier masks** are the mask codes on the contact's earlier orders.
- **Intelligence events** go to the tenant outbox (ids and codes only).

Delivery's `ScanGate` (`fulfilment_gate`) is wired into `hosts.orders.delivery_service`, so
every way an order is delivered (the office, a technician's stop, a shipment) waits for the
scans a stock item requires, and only then.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.documents.wiring import NoFiles, document_service
from connect.composition.inventory.wiring import OrderStock
from connect.modules.documents.domain.manage import DocumentQuery
from connect.modules.inventory.infrastructure.models import ItemRow, LotRow, SerialRow
from connect.modules.knowledge.infrastructure.library_repository import SqlLibraryStore
from connect.modules.orders.api.fulfilment_dependencies import FulfilmentRuntime
from connect.modules.orders.application.fulfilment import FulfilmentService
from connect.modules.orders.domain.masks import MASK_CODES, Evidence, PriorMask
from connect.modules.orders.domain.orders import Order
from connect.modules.orders.domain.scanning import (
    DeviceRecord,
    DispensedUnit,
    SerialFact,
    StockItem,
)
from connect.modules.orders.infrastructure.fulfilment import SqlFulfilmentStore
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.platform.config.settings import Settings
from connect.platform.messaging.outbox import SqlOutbox
from connect.platform.persistence.databases import get_databases

log = structlog.get_logger(__name__)

GUDID = "fda_gudid"
ORDER_OWNER = "order"
MAX_DOCUMENTS = 20


class InventoryStockItems:
    """`StockItems`: inventory's items and serial units, read only."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def items(self, tenant_id: UUID) -> list[StockItem]:
        rows = await self._session.scalars(
            select(ItemRow).where(ItemRow.tenant_id == tenant_id).order_by(ItemRow.code)
        )
        return [
            StockItem(
                id=row.id,
                code=row.code,
                name=row.name,
                billing_code=row.billing_code,
                manufacturer=row.manufacturer,
                reference_id=str((row.details or {}).get("reference_id") or ""),
                serialized=row.serialized,
                lot_tracked=row.lot_tracked,
                active=row.active,
            )
            for row in rows
        ]

    async def serials(self, tenant_id: UUID, serial: str) -> list[SerialFact]:
        rows = await self._session.scalars(
            select(SerialRow).where(SerialRow.tenant_id == tenant_id, SerialRow.serial == serial)
        )
        return [
            SerialFact(row.item_id, row.status, row.order_id, row.order_item_id) for row in rows
        ]

    async def unit_names(
        self, tenant_id: UUID, serial_ids: Sequence[UUID], lot_ids: Sequence[UUID]
    ) -> tuple[dict[UUID, str], dict[UUID, str]]:
        serials: dict[UUID, str] = {}
        lots: dict[UUID, str] = {}
        if serial_ids:
            for row in await self._session.scalars(
                select(SerialRow).where(
                    SerialRow.tenant_id == tenant_id, SerialRow.id.in_(list(serial_ids))
                )
            ):
                serials[row.id] = row.serial
        if lot_ids:
            for row in await self._session.scalars(
                select(LotRow).where(LotRow.tenant_id == tenant_id, LotRow.id.in_(list(lot_ids)))
            ):
                lots[row.id] = row.number
        return serials, lots


class GudidDevices:
    """`DeviceLookup`: the published AccessGUDID release of the knowledge library."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def device(self, device_identifier: str) -> DeviceRecord | None:
        try:
            async with get_databases(self._settings).platform() as session:
                store = SqlLibraryStore(session)
                release = await store.published(GUDID)
                if release is None:
                    return None
                found = await store.item(release.id, device_identifier)
        except Exception:  # The library being out of reach never stops a scan.
            log.warning("fulfilment.gudid_unavailable")
            return None
        if found is None:
            return None
        body = found.body
        return DeviceRecord(
            device_identifier=device_identifier,
            brand=found.title[:200],
            company=str(body.get("company") or "")[:200],
            model=str(body.get("model") or "")[:100],
            catalog_number=str(body.get("catalog_number") or "")[:100],
            description=str(body.get("description") or "")[:500],
        )


class RecordMaskEvidence:
    """`MaskEvidenceSource`: the order's documents (through `documents`' own search) and
    the contact's earlier orders."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def document_signals(
        self, tenant_id: UUID, order_id: UUID, queries: Mapping[str, str]
    ) -> dict[str, list[Evidence]]:
        documents = document_service(self._session, NoFiles())
        found: dict[str, list[Evidence]] = {}
        for key, words in queries.items():
            try:
                hits, _total = await documents.search(
                    tenant_id,
                    DocumentQuery(words=words, owner_type=ORDER_OWNER, owner_id=order_id),
                    limit=MAX_DOCUMENTS,
                )
            except Exception:  # Documents not set up for search: no signals from them.
                return {}
            if hits:
                found[key] = [
                    Evidence(
                        "document",
                        hit.document.title or hit.document.kind or "A document",
                        hit.document.id,
                        hit.pages,
                    )
                    for hit in hits
                ]
        return found

    async def prior_masks(self, order: Order) -> list[PriorMask]:
        earlier = [
            o
            for o in await SqlOrderStore(self._session).of_contact(
                order.tenant_id, order.contact_id
            )
            if o.id != order.id and o.status != "cancelled" and o.created_at <= order.created_at
        ]
        earlier.sort(key=lambda o: o.created_at, reverse=True)
        out: list[PriorMask] = []
        for found in earlier:
            for code in sorted(found.codes & MASK_CODES):
                out.append(PriorMask(found.id, found.number, code))
        return out


def fulfilment_service(session: AsyncSession, settings: Settings) -> FulfilmentService:
    return FulfilmentService(
        SqlFulfilmentStore(session),
        SqlOrderStore(session),
        stock=OrderStock(session),
        items=InventoryStockItems(session),
        devices=GudidDevices(settings),
        evidence=RecordMaskEvidence(session),
        events=SqlOutbox(session),
    )


def fulfilment_gate(session: AsyncSession) -> FulfilmentService:
    """Delivery's `ScanGate`: only what deciding "is a scan still missing" needs."""
    return FulfilmentService(
        SqlFulfilmentStore(session),
        SqlOrderStore(session),
        stock=OrderStock(session),
        items=InventoryStockItems(session),
    )


async def dispensed_units(
    session: AsyncSession, tenant_id: UUID, order_id: UUID
) -> list[DispensedUnit]:
    """The read query billing narratives use: each unit with a serial or lot that went out
    on the order (scanned, or held by its serial or lot), with the order item's code."""
    return await fulfilment_gate(session).dispensed(tenant_id, order_id)


def build_fulfilment_runtime(settings: Settings) -> FulfilmentRuntime:
    return FulfilmentRuntime(service=lambda session: fulfilment_service(session, settings))
