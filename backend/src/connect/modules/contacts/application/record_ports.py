"""What the record around a contact needs: its own storage (alerts, the allergy and disease
lists, recent contacts, branch access, settings, the history of changes, greetings sent),
and what other modules answer through ports the host wires: open orders, devices on file,
orders by number, policies, branches, the first order of a quick add, filing a document,
printing the face sheet and sending a greeting. Contacts imports none of those modules."""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.contacts.domain.people import Person
from connect.modules.contacts.domain.record import (
    ChangeEntry,
    ClinicalEntry,
    ContactAlert,
    ContactSettings,
    EquipmentLine,
    FaceSheet,
    MessageChannel,
    PolicyLine,
)


class RecordStore(Protocol):
    """Contacts' own tables around a contact. Every call names the tenant."""

    async def alerts(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[ContactAlert]: ...

    async def get_alert(self, tenant_id: UUID, alert_id: UUID) -> ContactAlert | None: ...

    async def save_alert(self, alert: ContactAlert) -> None:
        """Add the alert or replace the one kept."""
        ...

    async def clinical(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[ClinicalEntry]: ...

    async def get_clinical(self, tenant_id: UUID, entry_id: UUID) -> ClinicalEntry | None: ...

    async def save_clinical(self, entry: ClinicalEntry) -> None: ...

    async def opened(self, tenant_id: UUID, user_id: UUID, contact_id: UUID, at: datetime) -> None:
        """The person opened the contact: keep it among their recent ones (at most 50)."""
        ...

    async def recent(self, tenant_id: UUID, user_id: UUID, limit: int) -> builtins.list[UUID]:
        """The contacts the person opened, last opened first."""
        ...

    async def branch_access(self, tenant_id: UUID, user_id: UUID) -> frozenset[UUID]: ...

    async def all_branch_access(self, tenant_id: UUID) -> dict[UUID, frozenset[UUID]]: ...

    async def set_branch_access(
        self, tenant_id: UUID, user_id: UUID, branches: frozenset[UUID], by: UUID, at: datetime
    ) -> None: ...

    async def settings(self, tenant_id: UUID) -> ContactSettings: ...

    async def save_settings(self, settings: ContactSettings) -> None: ...

    async def add_change(self, entry: ChangeEntry) -> None: ...

    async def changes(
        self, tenant_id: UUID, contact_ids: Sequence[UUID], limit: int
    ) -> builtins.list[ChangeEntry]:
        """Newest first."""
        ...

    async def greeted(
        self, tenant_id: UUID, contact_id: UUID, year: int, channel: str, at: datetime
    ) -> bool:
        """Keep that the contact is greeted this year. False when they already were."""
        ...

    async def greeting_sent(
        self, tenant_id: UUID, contact_id: UUID, year: int, message_id: UUID | None
    ) -> None: ...

    async def move(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        """On a merge: the merged contact's alerts and allergy and disease lists move."""
        ...


class OpenOrders(Protocol):
    """How many orders of the contact are not completed nor cancelled. Orders answers."""

    async def open_orders(self, tenant_id: UUID, contact_id: UUID) -> int: ...


class Equipment(Protocol):
    """What the contact has from completed orders, with serial numbers. Orders and
    inventory answer."""

    async def on_file(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[EquipmentLine]: ...


class OrderNumbers(Protocol):
    async def contact_of(self, tenant_id: UUID, number: str) -> UUID | None:
        """The contact of the order with this number. Orders answers."""
        ...

    async def contacts_of_external(self, tenant_id: UUID, external_id: str) -> list[UUID]:
        """The contacts of the orders with this id in an earlier system (an order's legacy
        id)."""
        ...

    async def contacts_of_tracking(self, tenant_id: UUID, tracking: str) -> list[UUID]:
        """The contacts of the orders with a shipment of this tracking number."""
        ...


class Policies(Protocol):
    """The contact's insurance policies, and who has one with a member id. Coverage
    answers."""

    async def with_member(self, tenant_id: UUID, member_id: str) -> builtins.list[UUID]: ...

    async def of_contact(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[PolicyLine]: ...


class Branches(Protocol):
    """The client's branches, by id, with their names. Tenants answers."""

    async def names(self, tenant_id: UUID) -> Mapping[UUID, str]: ...

    async def organization(self, tenant_id: UUID, branch_id: UUID | None) -> str:
        """The organization's name as it prints on a page."""
        ...


@dataclass(frozen=True, slots=True)
class FirstOrderLine:
    code: str
    quantity: int = 1


@dataclass(frozen=True, slots=True)
class FirstOrder:
    order_type: str = ""
    branch_id: UUID | None = None
    needed_date: str = ""
    lines: tuple[FirstOrderLine, ...] = ()


@dataclass(frozen=True, slots=True)
class MadeOrder:
    id: UUID
    number: str


class FirstOrders(Protocol):
    """Adds the first order of a contact made by a quick add, through orders' own service,
    in the same transaction."""

    async def add(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, order: FirstOrder
    ) -> MadeOrder: ...


class Filer(Protocol):
    """Keeps a printed page as a document of the contact. Documents answers."""

    async def file(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, title: str, pdf: bytes
    ) -> UUID: ...


class Printer(Protocol):
    def face_sheet(self, sheet: FaceSheet) -> bytes: ...


class Greeter(Protocol):
    """Sends the birthday greeting through messaging, whose gate asks the contact's
    consent again. The message's id, or None when nothing went."""

    async def greet(
        self, tenant_id: UUID, person: Person, channel: MessageChannel, address: str, key: str
    ) -> UUID | None: ...


@dataclass(frozen=True, slots=True)
class RecordPorts:
    """What the host wires. Each may be missing: the feature then says so or does
    nothing."""

    store: RecordStore | None = None
    open_orders: OpenOrders | None = None
    equipment: Equipment | None = None
    order_numbers: OrderNumbers | None = None
    policies: Policies | None = None
    branches: Branches | None = None
    first_orders: FirstOrders | None = None
    filer: Filer | None = None
    printer: Printer | None = None
    greeter: Greeter | None = None
