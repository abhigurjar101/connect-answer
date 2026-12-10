"""What fulfilment (scans, candidate masks) needs from storage and other modules.

Every port is wired by the host: stock items and serial units from `inventory`, device
records from the knowledge library's AccessGUDID release, document words from `documents`.
"""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from typing import Protocol
from uuid import UUID

from connect.modules.orders.domain.masks import Evidence, MaskSelection, PriorMask
from connect.modules.orders.domain.orders import Order
from connect.modules.orders.domain.scanning import (
    DeliveryScan,
    DeviceRecord,
    ItemScanSettings,
    SerialFact,
    StockItem,
)


class FulfilmentStore(Protocol):
    """Orders' own tables: scans, per-item scan settings and mask selections."""

    async def add_scan(self, scan: DeliveryScan) -> None: ...

    async def save_scan(self, scan: DeliveryScan) -> None: ...

    async def scan(self, tenant_id: UUID, scan_id: UUID) -> DeliveryScan | None: ...

    async def scans(self, tenant_id: UUID, order_id: UUID) -> builtins.list[DeliveryScan]:
        """Every scan of the order, kept and removed, oldest first."""
        ...

    async def serial_kept_elsewhere(self, tenant_id: UUID, serial: str, order_id: UUID) -> bool:
        """Whether a kept scan of this serial number is on another order."""
        ...

    async def item_settings(self, tenant_id: UUID) -> builtins.list[ItemScanSettings]: ...

    async def save_item_settings(self, settings: ItemScanSettings) -> None: ...

    async def selection(self, tenant_id: UUID, order_id: UUID) -> MaskSelection | None: ...

    async def selections(
        self, tenant_id: UUID, order_ids: Sequence[UUID]
    ) -> builtins.list[MaskSelection]: ...

    async def save_selection(self, selection: MaskSelection) -> None:
        """Picking again replaces the order's selection."""
        ...


class StockItems(Protocol):
    """`inventory`'s stock items and serial units, read only."""

    async def items(self, tenant_id: UUID) -> builtins.list[StockItem]:
        """Every stock item of the organization, active or not."""
        ...

    async def serials(self, tenant_id: UUID, serial: str) -> builtins.list[SerialFact]:
        """Inventory's units with this serial number (any item)."""
        ...

    async def unit_names(
        self, tenant_id: UUID, serial_ids: Sequence[UUID], lot_ids: Sequence[UUID]
    ) -> tuple[dict[UUID, str], dict[UUID, str]]:
        """Serial numbers and lot numbers by their ids."""
        ...


class DeviceLookup(Protocol):
    """A device identifier looked up in the published AccessGUDID release."""

    async def device(self, device_identifier: str) -> DeviceRecord | None: ...


class MaskEvidenceSource(Protocol):
    """Where candidate masks look besides the order itself."""

    async def document_signals(
        self, tenant_id: UUID, order_id: UUID, queries: Mapping[str, str]
    ) -> dict[str, builtins.list[Evidence]]:
        """For each named web-search query, the order's documents whose words match it."""
        ...

    async def prior_masks(self, order: Order) -> builtins.list[PriorMask]:
        """Mask codes on the contact's earlier orders, newest first."""
        ...
