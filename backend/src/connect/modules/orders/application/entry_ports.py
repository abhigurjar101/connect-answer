"""What the order entry to qualification checks (wave 3, builder H1) need from storage and
from the modules around them.

Orders keeps its own order entry switches and each order's clinical reviews and
disclosures (`EntryStore`). The rest (the patient's ZIP against the service areas, the
policies, plans and eligibility answer, the payer contracts, the Medicare ZIP list, the
dates read from the order's papers) belongs to `contacts`, `inventory`, `coverage`,
`billing` and `intake`: the host reads it through `EntryHost`, so orders imports none of
them.
"""

from __future__ import annotations

import builtins
from datetime import date, datetime
from typing import Protocol
from uuid import UUID

from connect.modules.orders.domain.entry import Attestation, EntryFacts, EntrySwitches
from connect.modules.orders.domain.orders import Order


class EntryStore(Protocol):
    """The organization's order entry switches and an order's clinical reviews and
    disclosures, kept by orders itself."""

    async def switches(self, tenant_id: UUID) -> EntrySwitches:
        """Every switch off when the organization never saved them."""
        ...

    async def save_switches(self, switches: EntrySwitches) -> None: ...

    async def attestations(self, tenant_id: UUID, order_id: UUID) -> builtins.list[Attestation]:
        """Withdrawn ones included, oldest first."""
        ...

    async def add_attestation(self, attestation: Attestation) -> None: ...

    async def withdraw(
        self, tenant_id: UUID, attestation_id: UUID, by: UUID, at: datetime
    ) -> None: ...


class EntryHost(Protocol):
    """What the host reads for the order entry checks from the modules around orders."""

    async def gather(self, order: Order, keys: frozenset[str], day: date) -> EntryFacts:
        """The facts for the checks in `keys` (a subset of `entry.HOST_KEYS`); a fact it
        cannot read stays None ("not connected", never a pass)."""
        ...

    async def contract_in_force(self, order: Order, day: date) -> tuple[UUID, str] | None:
        """The contract (id and name) with the order's primary payer in force on the day,
        for linking it to the order. None: none is."""
        ...
