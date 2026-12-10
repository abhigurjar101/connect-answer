"""The order grid's extra columns, gathered for a page of orders in a few queries.

- The insurance is the order's own: the policies it bills, by rank (`orders_policies`).
- The last comment is the newest of the order's notes, kept by `workqueue` on record type
  `order` (sealed there; opened here only to be cut short for the grid).
- The referral source is the order's details (`referral_source_id`), named from the
  directory's people and places when it points at one of them.

`details` also serves the compliance grids (through `hosts.compliance`): the referral
source, facility, primary marketing rep and STAT from the order's details.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.crm.infrastructure.models import AccountRow
from connect.modules.directory.infrastructure.models import DirectoryPersonRow, DirectoryPlaceRow
from connect.modules.orders.domain.desk import ORDER_RECORD
from connect.modules.orders.domain.grid import GridFacts, comment_text, payer_text
from connect.modules.orders.infrastructure.desk import SqlDeskStore
from connect.modules.orders.infrastructure.models import OrderPolicyRow
from connect.modules.workqueue.infrastructure.repository import SqlWorkStore

REFERRAL_SOURCE = "referral_source_id"
"""The order detail that names the referral source (a directory entry or a CRM account)."""
FACILITY = "facility_id"
"""The order detail that names the facility (a directory place)."""
MARKETING_REP = "primary_marketing_id"
"""The order detail that names the primary marketing rep (a person of the organization)."""
STAT = "stat"


@dataclass(frozen=True, slots=True)
class OrderDetailFacts:
    """A few of an order's details, named for a grid."""

    referral_source: str = ""
    facility: str = ""
    marketing_rep_id: UUID | None = None
    """A person of the organization; the screen names them from its people list."""
    stat: str = ""
    """Yes, No or empty."""


def _ref(raw: str) -> UUID | None:
    try:
        return UUID(raw)
    except ValueError:
        return None


class OrderGridAdapter:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _insurance(self, tenant_id: UUID, ids: Sequence[UUID]) -> dict[UUID, list[str]]:
        rows = await self._session.scalars(
            select(OrderPolicyRow)
            .where(OrderPolicyRow.tenant_id == tenant_id, OrderPolicyRow.order_id.in_(list(ids)))
            .order_by(OrderPolicyRow.order_id, OrderPolicyRow.rank)
        )
        found: dict[UUID, list[str]] = {}
        for row in rows:
            found.setdefault(row.order_id, []).append(payer_text(row.payer_name, row.plan_name))
        return found

    async def details(
        self, tenant_id: UUID, order_ids: Sequence[UUID]
    ) -> dict[UUID, OrderDetailFacts]:
        """The referral source, facility, primary marketing rep and STAT of each order that
        has details; an order with none is left out."""
        store = SqlDeskStore(self._session)
        values: dict[UUID, Mapping[str, str]] = {}
        for order_id in dict.fromkeys(order_ids):
            found = (await store.details(tenant_id, order_id)).values
            if found:
                values[order_id] = found
        refs = {
            ref
            for found in values.values()
            for key in (REFERRAL_SOURCE, FACILITY)
            if (ref := _ref(found.get(key, ""))) is not None
        }
        names = await self._names(tenant_id, refs) if refs else {}

        def named(raw: str) -> str:
            ref = _ref(raw)
            return names.get(ref, "") if ref is not None else ""

        return {
            order_id: OrderDetailFacts(
                referral_source=named(found.get(REFERRAL_SOURCE, "")),
                facility=named(found.get(FACILITY, "")),
                marketing_rep_id=_ref(found.get(MARKETING_REP, "")),
                stat=found.get(STAT, ""),
            )
            for order_id, found in values.items()
        }

    async def _names(self, tenant_id: UUID, refs: set[UUID]) -> dict[UUID, str]:
        """A directory person or place, or a CRM account (named by its directory entry)."""
        wanted = list(refs)
        # Not dict(result): a result has keys() (its column names), so dict() would read it
        # as a mapping.
        found = await self._session.execute(
            select(AccountRow.id, AccountRow.directory_id).where(
                AccountRow.tenant_id == tenant_id, AccountRow.id.in_(wanted)
            )
        )
        accounts: dict[UUID, UUID] = {
            account_id: directory_id for account_id, directory_id in found
        }
        look = list({*wanted, *accounts.values()})
        names: dict[UUID, str] = {}
        for person in await self._session.scalars(
            select(DirectoryPersonRow).where(
                DirectoryPersonRow.tenant_id == tenant_id, DirectoryPersonRow.id.in_(look)
            )
        ):
            names[person.id] = f"{person.last_name}, {person.first_name}".strip(", ")
        for place in await self._session.scalars(
            select(DirectoryPlaceRow).where(
                DirectoryPlaceRow.tenant_id == tenant_id, DirectoryPlaceRow.id.in_(look)
            )
        ):
            names[place.id] = place.name
        for account_id, directory_id in accounts.items():
            names.setdefault(account_id, names.get(directory_id, ""))
        return names

    async def facts(self, tenant_id: UUID, order_ids: Sequence[UUID]) -> Mapping[UUID, GridFacts]:
        ids = list(order_ids)
        if not ids:
            return {}
        insurance = await self._insurance(tenant_id, ids)
        notes = await SqlWorkStore(self._session).latest_notes(tenant_id, ORDER_RECORD, ids)
        details = await self.details(tenant_id, ids)
        found: dict[UUID, GridFacts] = {}
        for order_id in ids:
            payers = insurance.get(order_id, [])
            note = notes.get(order_id)
            found[order_id] = GridFacts(
                order_id=order_id,
                primary_insurance=payers[0] if payers else "",
                secondary_insurance=payers[1] if len(payers) > 1 else "",
                referral_source=details.get(order_id, OrderDetailFacts()).referral_source,
                last_comment=comment_text(note.text) if note is not None else "",
                last_comment_at=note.created_at if note is not None else None,
            )
        return found
