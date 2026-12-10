"""What the order desk needs from storage and from the modules around it (t_0079).

Edit locks are the platform's (`connect.platform.locks`); line prices, the claim and the
patient's share are `billing`'s; notes are `workqueue`'s; confirmations go through
`messaging`; a warehouse is one of `inventory`'s locations; the contact's addresses are
`contacts`'. The host wires each port, so orders still imports no other module.
"""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.orders.domain.desk import (
    Bucket,
    Call,
    Confirmation,
    CustomField,
    DeskSettings,
    FieldChange,
    NoteRule,
)
from connect.modules.orders.domain.details import OrderDetails
from connect.modules.orders.domain.orders import Item, Order, StatusMove


class EditLocks(Protocol):
    """Who is editing a record now, kept by the platform's edit locks."""

    async def held_by_other(
        self, tenant_id: UUID, record_type: str, record_id: UUID, user_id: UUID
    ) -> UUID | None:
        """The person holding a live lock on the record, when it is not `user_id`."""
        ...


@dataclass(frozen=True, slots=True)
class LinePrice:
    charge_cents: int | None
    """Per unit, from the fee schedule. None when no schedule has a line."""
    authorization_required: bool | None = None
    why: str = ""


class LinePricing(Protocol):
    """Prices for an order's lines from `billing`'s fee schedules, for the order's payer,
    branch and day."""

    async def prices(self, order: Order, items: Sequence[Item]) -> dict[UUID, LinePrice]: ...


@dataclass(frozen=True, slots=True)
class ClaimStart:
    claim_ids: tuple[UUID, ...] = ()
    message: str = ""
    """What happened, in plain words, for the order's system note."""


class ClaimStarter(Protocol):
    """Asks `billing` to start the claim of a completed order: its charges, then draft
    claims. Nothing is sent: a person submits a claim."""

    async def start(self, order: Order, *, by: UUID | None) -> ClaimStart: ...


@dataclass(frozen=True, slots=True)
class ShareLine:
    code: str
    allowed_cents: int | None
    patient_cents: int | None


@dataclass(frozen=True, slots=True)
class ShareView:
    """A patient responsibility estimate made by `billing` for the order."""

    id: UUID
    made_at: datetime
    allowed_cents: int
    patient_cents: int
    payer_cents: int
    payer_id: str = ""
    lines: tuple[ShareLine, ...] = ()
    steps: tuple[str, ...] = ()


class ShareEstimates(Protocol):
    async def latest(self, order: Order) -> ShareView | None: ...

    async def estimate(self, order: Order, *, by: UUID) -> ShareView:
        """Make a new estimate from the order's lines and the coverage the payer last
        gave. Refuses (`ValidationError`) when a line has no price."""
        ...


@dataclass(frozen=True, slots=True)
class OrderNote:
    id: UUID
    kind: str
    reason: str
    severity: str
    text: str
    state: str
    created_by: UUID
    created_at: datetime
    closed_at: datetime | None = None
    closed_by: UUID | None = None
    source: str = "person"


class OrderNotes(Protocol):
    """The order's notes, kept by `workqueue` (record type `order`)."""

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[OrderNote]: ...

    async def add(
        self,
        tenant_id: UUID,
        order_id: UUID,
        *,
        by: UUID,
        kind: str,
        reason: str,
        text: str,
        severity: str = "",
    ) -> OrderNote: ...

    async def system(
        self, tenant_id: UUID, order_id: UUID, *, by: UUID | None, kind: str, text: str
    ) -> None:
        """A note written by orders itself (source `orders`)."""
        ...

    async def close(self, tenant_id: UUID, order_id: UUID, note_id: UUID, *, by: UUID) -> None: ...


@dataclass(frozen=True, slots=True)
class Sent:
    message_id: UUID | None
    status: str
    problem: str = ""
    channel: str = "text"


class Confirmations(Protocol):
    """A confirmation to the order's contact from a template, through `messaging`."""

    async def send(
        self, order: Order, kind: str, *, channel: str, by: UUID, values: Mapping[str, str]
    ) -> Sent:
        """`channel` is text, email or empty (the contact's choice). Never raises for a
        refusal: a blocked or failed message is answered with its status."""
        ...

    async def words(self, tenant_id: UUID, message_id: UUID) -> str:
        """The words that were sent, kept sealed by `messaging`; empty when not kept."""
        ...

    def kinds(self) -> builtins.list[tuple[str, str]]:
        """The confirmation kinds and their names."""
        ...


class Warehouses(Protocol):
    async def exists(self, tenant_id: UUID, location_id: UUID) -> bool: ...


@dataclass(frozen=True, slots=True)
class AddressOption:
    key: str
    """`main` for the contact's own address, else `extra-<n>`."""
    label: str
    text: str


class ContactAddresses(Protocol):
    async def options(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[AddressOption]:
        """The contact's addresses in use, the main one first."""
        ...


@dataclass(frozen=True, slots=True)
class SummaryFacts:
    order: Order
    type_label: str
    history: tuple[StatusMove, ...]
    failing_checks: tuple[str, ...]
    open_notes: tuple[str, ...]
    custom: tuple[tuple[str, str], ...] = ()


class OrderSummarizer(Protocol):
    @property
    def configured(self) -> bool: ...

    async def summarize(self, facts: SummaryFacts) -> str:
        """A short plain summary for a person to read. Raises `ServiceUnavailableError`
        when the AI is not set up or does not answer."""
        ...


@dataclass(frozen=True, slots=True)
class DeliveryChoice:
    order_id: UUID
    label: str
    address: str
    chosen_by: UUID | None
    chosen_at: datetime


class DeskStore(Protocol):
    async def buckets(self, tenant_id: UUID) -> builtins.list[Bucket]: ...
    async def bucket(self, tenant_id: UUID, bucket_id: UUID) -> Bucket | None: ...
    async def save_bucket(self, bucket: Bucket) -> None: ...
    async def remove_bucket(self, tenant_id: UUID, bucket_id: UUID) -> None: ...

    async def add_changes(self, changes: Sequence[FieldChange]) -> None: ...
    async def changes(
        self, tenant_id: UUID, order_id: UUID, *, limit: int, offset: int
    ) -> tuple[builtins.list[FieldChange], int]: ...

    async def calls(self, tenant_id: UUID, order_id: UUID) -> builtins.list[Call]: ...
    async def running_call(self, tenant_id: UUID, user_id: UUID) -> Call | None: ...
    async def save_call(self, call: Call) -> None: ...

    async def confirmations(
        self, tenant_id: UUID, order_id: UUID
    ) -> builtins.list[Confirmation]: ...
    async def add_confirmation(self, confirmation: Confirmation) -> None: ...

    async def note_rules(self, tenant_id: UUID) -> builtins.list[NoteRule]: ...
    async def replace_note_rules(
        self, tenant_id: UUID, order_type: str, rules: Sequence[NoteRule]
    ) -> None: ...

    async def custom_fields(self, tenant_id: UUID) -> builtins.list[CustomField]: ...
    async def save_custom_field(self, field: CustomField) -> None: ...
    async def custom_values(self, tenant_id: UUID, order_id: UUID) -> dict[str, str]: ...
    async def save_custom_values(
        self, tenant_id: UUID, order_id: UUID, values: Mapping[str, str], *, by: UUID
    ) -> None: ...

    async def delivery_choice(self, tenant_id: UUID, order_id: UUID) -> DeliveryChoice | None: ...
    async def save_delivery_choice(self, tenant_id: UUID, choice: DeliveryChoice) -> None: ...

    async def details(self, tenant_id: UUID, order_id: UUID) -> OrderDetails: ...
    async def save_details(self, details: OrderDetails) -> None: ...

    async def settings(self, tenant_id: UUID) -> DeskSettings: ...
    async def save_settings(self, tenant_id: UUID, settings: DeskSettings) -> None: ...
