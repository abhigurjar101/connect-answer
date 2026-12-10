"""What the compliance use cases need from storage and from the modules around them.

The contact is kept by `contacts`, the order and its delivery by `orders`, the serial by
`inventory`, the policy by `coverage`, the usage pattern by `rules`, the branch's time
zone by `tenants`, a coaching message by `messaging` and a "Needs you" item by
`workqueue`. The device maker's system is reached through `connect.integrations.ports.
UsageData`. The host wires each port, so compliance imports no other module.
"""

from __future__ import annotations

import builtins
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol
from uuid import UUID

from connect.integrations.ports import UsageData
from connect.modules.compliance.domain.devices import (
    Device,
    DeviceIssue,
    DeviceMove,
    DeviceStatus,
    Settings,
    UsageDay,
    Window,
)
from connect.modules.compliance.domain.rules import UsageRule
from connect.modules.compliance.domain.work import (
    FollowUp,
    LongTermCheck,
    Note,
    ProposedDay,
    Report,
    Therapy,
)


class ComplianceStore(Protocol):
    async def add_device(self, device: Device) -> None:
        """A second live device for one order item code is refused (`ConflictError`)."""
        ...

    async def get_device(self, tenant_id: UUID, device_id: UUID) -> Device | None: ...

    async def lock_device(self, tenant_id: UUID, device_id: UUID) -> Device | None: ...

    async def save_device(self, device: Device) -> None: ...

    async def devices(
        self,
        tenant_id: UUID,
        *,
        q: str,
        statuses: Collection[DeviceStatus],
        contact_id: UUID | None,
        order_id: UUID | None,
        setup_from: date | None,
        setup_to: date | None,
        limit: int,
        offset: int,
        removed: bool | None = None,
        issue: DeviceIssue | None = None,
        today: date | None = None,
        branch_id: UUID | None = None,
        maker: str | None = None,
    ) -> tuple[builtins.list[Device], int]:
        """Newest setup first, and how many fit in all. `q` matches the item code or the
        reason. `removed`: only those taken out of their bucket (True), only the others
        (False), or both (None). `issue` (worked out on `today`): only the devices of that
        bucket (see `DeviceIssue`)."""
        ...

    async def latest_windows(
        self, tenant_id: UUID, device_ids: Collection[UUID]
    ) -> dict[UUID, Window]:
        """Each device's newest evaluation kept."""
        ...

    async def usage_days(self, tenant_id: UUID, device_ids: Collection[UUID]) -> dict[UUID, int]:
        """How many days of use are kept for each device."""
        ...

    async def live_devices(self, tenant_id: UUID) -> builtins.list[Device]: ...

    async def put_usage(self, days: Sequence[UsageDay]) -> int:
        """Keep each day once per device; a day given again replaces the one kept.
        Returns how many rows changed."""
        ...

    async def usage(
        self, tenant_id: UUID, device_id: UUID, start: date | None, end: date | None
    ) -> builtins.list[UsageDay]:
        """Oldest first."""
        ...

    async def add_window(self, window: Window) -> None: ...

    async def windows(
        self, tenant_id: UUID, device_id: UUID, *, limit: int
    ) -> builtins.list[Window]:
        """Newest first."""
        ...

    async def add_move(self, move: DeviceMove) -> None: ...

    async def moves(self, tenant_id: UUID, device_id: UUID) -> builtins.list[DeviceMove]:
        """Oldest first."""
        ...

    async def settings(self, tenant_id: UUID) -> Settings | None: ...

    async def save_settings(self, settings: Settings) -> None: ...

    async def repoint_contact(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None: ...


@dataclass(frozen=True, slots=True)
class ContactState:
    found: bool
    active: bool = True
    merged: bool = False


class Contacts(Protocol):
    async def state(self, tenant_id: UUID, contact_id: UUID) -> ContactState: ...


@dataclass(frozen=True, slots=True)
class DeliveredOrder:
    id: UUID
    contact_id: UUID
    codes: frozenset[str]
    branch_id: UUID | None = None
    delivered_on: date | None = None


class Orders(Protocol):
    async def order(self, tenant_id: UUID, order_id: UUID) -> DeliveredOrder | None: ...


class Serials(Protocol):
    """The serial number delivered for an order's item, kept by `inventory`."""

    async def serial(self, tenant_id: UUID, order_id: UUID, code: str) -> str:
        """ "" when none is known."""
        ...


class Rules(Protocol):
    """The usage pattern for the contact's primary payer and the item code, an approved
    rule set kept by `rules` (the payer asked of `coverage`)."""

    async def rule(
        self, tenant_id: UUID, contact_id: UUID, code: str, day: date
    ) -> UsageRule | None: ...


class Branches(Protocol):
    async def time_zone(self, tenant_id: UUID, branch_id: UUID | None) -> str: ...


class Coaching(Protocol):
    """A coaching message to the contact through `messaging` (consent and quiet hours are
    messaging's)."""

    async def coach(self, device: Device, summary: Mapping[str, object]) -> bool: ...


class WorkQueue(Protocol):
    async def raise_item(self, device: Device, kind: str, summary: str) -> None: ...


# ---- the work around a device (3 December 2026) ------------------------------------------


class WorkStore(Protocol):
    """Notes, follow-ups, reports, therapy detail and long-term checks."""

    async def add_note(self, note: Note) -> None: ...

    async def get_note(self, tenant_id: UUID, note_id: UUID) -> Note | None: ...

    async def save_note(self, note: Note) -> None: ...

    async def notes(self, tenant_id: UUID, device_id: UUID) -> builtins.list[Note]:
        """Newest first."""
        ...

    async def add_follow_up(self, follow_up: FollowUp) -> None: ...

    async def get_follow_up(self, tenant_id: UUID, follow_up_id: UUID) -> FollowUp | None: ...

    async def save_follow_up(self, follow_up: FollowUp) -> None: ...

    async def follow_ups(
        self,
        tenant_id: UUID,
        *,
        device_id: UUID | None,
        open_only: bool,
        due_by: date | None,
        assignee_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[FollowUp], int]:
        """Soonest due first, and how many fit in all."""
        ...

    async def due_follow_ups(self, tenant_id: UUID, day: date) -> builtins.list[FollowUp]:
        """Open follow-ups due on or before `day` whose item is not raised yet."""
        ...

    async def add_report(self, report: Report) -> None: ...

    async def get_report(self, tenant_id: UUID, report_id: UUID) -> Report | None: ...

    async def save_report(self, report: Report) -> None: ...

    async def reports(self, tenant_id: UUID, device_id: UUID) -> builtins.list[Report]:
        """Newest first."""
        ...

    async def reports_to_read(self, tenant_id: UUID, now: datetime) -> builtins.list[Report]:
        """Queued reports whose next try is due."""
        ...

    async def put_therapy(self, rows: Sequence[Therapy]) -> int: ...

    async def therapy(
        self, tenant_id: UUID, device_id: UUID, start: date | None, end: date | None
    ) -> builtins.list[Therapy]:
        """Oldest first."""
        ...

    async def add_check(self, check: LongTermCheck) -> None: ...

    async def checks(self, tenant_id: UUID, device_id: UUID) -> builtins.list[LongTermCheck]:
        """Newest first."""
        ...

    async def counts(self, tenant_id: UUID, branch_id: UUID | None) -> dict[str, int]:
        """Devices by status (removed ones apart, as `removed`), open follow-ups due by
        today (`follow_ups_due`, given by the caller), and reports waiting for a person
        (`reports_to_review`)."""
        ...


@dataclass(frozen=True, slots=True)
class Maker:
    """A maker's system a client can use: its name, its label, and the system when the
    client set it up (None: not set up)."""

    name: str
    label: str
    system: UsageData | None = None


class Makers(Protocol):
    def makers(self, tenant_id: UUID) -> Sequence[Maker]: ...


@dataclass(frozen=True, slots=True)
class PatientFacts:
    """What a maker is given to add the patient, and where an email goes. Never kept here."""

    first_name: str
    last_name: str
    birth_date: date | None = None
    email: str = ""


class Patients(Protocol):
    async def patient(self, tenant_id: UUID, contact_id: UUID) -> PatientFacts | None: ...


@dataclass(frozen=True, slots=True)
class StoredFile:
    content_type: str
    data: bytes
    owners: frozenset[tuple[str, UUID]]
    """The record the document belongs to and every record it is linked to."""


class Files(Protocol):
    """Documents, kept by `documents`."""

    async def keep(
        self,
        tenant_id: UUID,
        by: UUID | None,
        *,
        contact_id: UUID,
        order_id: UUID,
        title: str,
        data: bytes,
        content_type: str,
    ) -> UUID:
        """A document of the contact, linked to the order. Returns its id."""
        ...

    async def read(self, tenant_id: UUID, document_id: UUID) -> StoredFile | None: ...


class ReportReadError(Exception):
    """The report could not be read. It may be tried again."""


class ReportReader(Protocol):
    """Reads each day's use from a maker's compliance report, through the document
    reading ports. Proposes only: a person accepts the days."""

    def read(self, *, data: bytes, content_type: str) -> Sequence[ProposedDay]: ...


@dataclass(frozen=True, slots=True)
class ComplianceOrderDraft:
    order_id: UUID
    """Fixed by the device and the reason, so the same order is never made twice."""
    contact_id: UUID
    codes: tuple[str, ...]
    branch_id: UUID | None = None
    order_type: str = ""
    by_user: UUID | None = None


class OrderMaker(Protocol):
    async def create(self, tenant_id: UUID, draft: ComplianceOrderDraft) -> UUID:
        """Make the order through orders' own service; an order with the id already made
        is answered with its id."""
        ...


class PatientEmail(Protocol):
    async def email(self, device: Device, by: UUID, subject: str, body: str) -> str:
        """Send through `messaging` (consent first). Returns the message's state:
        `sent`, `scheduled`, `blocked` or `no_address`."""
        ...


@dataclass(frozen=True, slots=True)
class OrderFacts:
    """What the old compliance grids showed beside a device, read from the modules around
    it when asked and never kept by compliance."""

    prescriber_name: str = ""
    prescriber_npi: str = ""
    primary_payer_id: str = ""
    primary_payer: str = ""
    secondary_payer: str = ""
    plan_type: str = ""
    """The primary policy's plan type: the old "insurance group"."""
    technician_id: UUID | None = None
    """The resource that delivered (or will deliver) the order."""
    technician: str = ""
    schedule_start: datetime | None = None
    schedule_end: datetime | None = None
    """The delivery appointment's window."""
    warehouse_id: UUID | None = None
    last_note: str = ""
    """The newest note on the patient (the work queue's)."""
    last_note_at: datetime | None = None
    referral_source: str = ""
    """The order's referral source, named (a directory entry or a CRM account)."""
    facility: str = ""
    """The order's facility, named."""
    marketing_rep_id: UUID | None = None
    """The order's primary marketing rep: a person of the organization."""
    stat: str = ""
    """Whether the order is STAT: "Yes", "No" or empty."""


class Facts(Protocol):
    async def facts(
        self, tenant_id: UUID, devices: Sequence[Device], today: date, *, details: bool = False
    ) -> dict[UUID, OrderFacts]:
        """By device id. A device whose order or patient is not found gets empty facts.
        With `details`, the order's referral source, facility, marketing rep and STAT are
        read too (they are sealed, so only when a grid shows them)."""
        ...


class Store(ComplianceStore, WorkStore, Protocol):
    """Devices and the work around them, in the tenant's database."""
