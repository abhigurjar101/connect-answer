"""What billing reads of an order, kept by `orders` and asked through billing's `Orders`
port. Billing keeps no copy of an order: these are views, made fresh on every ask.

The diagnoses of an order sit in its sealed medical part; billing asks for them only when
it builds a claim, and seals them again on the claim.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from uuid import UUID


@dataclass(frozen=True, slots=True)
class OrderLine:
    id: UUID
    code: str
    quantity: int = 1
    price_type: str = ""
    modifiers: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class BillingOrder:
    id: UUID
    tenant_id: UUID
    contact_id: UUID
    number: str
    status: str
    items: tuple[OrderLine, ...] = ()
    branch_id: UUID | None = None
    order_type: str = ""
    order_date: date | None = None
    self_pay: bool = False
    prescriber_name: str = ""
    prescriber_npi: str = ""
    delivered_on: date | None = None
    """The day the order was delivered, when it was."""
    referring_name: str = ""
    referring_npi: str = ""
    contract_id: UUID | None = None
    """Wave 3 (t_0102): the referring provider and the payer contract, for the claim."""
    delivery_proof: bool = False
    """The delivery has proof: the signed delivery ticket or the carrier's proof is attached,
    or the signature was captured. Read only by the `proof_before_claim` switch."""

    @property
    def cancelled(self) -> bool:
        return self.status == "cancelled"

    def item(self, item_id: UUID) -> OrderLine | None:
        return next((line for line in self.items if line.id == item_id), None)

    def service_day(self, today: date) -> date:
        """The day an item is priced on: delivered, else ordered, else today."""
        return self.delivered_on or self.order_date or today
