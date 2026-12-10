"""What the integrations use cases need from storage and from the modules around them.

A person is matched or added by `contacts`, a draft order made by `orders`, a file kept by
`documents`, a policy added by `coverage`, and a "Needs you" item raised and settled in
`workqueue`, each through its own service. The outside systems are reached through
`connect.integrations.ports.PartnerFeed`. The host wires each port, so integrations imports
no other module.
"""

from __future__ import annotations

import builtins
from collections.abc import Collection, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol
from uuid import UUID

from connect.integrations.ports import PartnerFile
from connect.modules.integrations.domain.mapping import FieldMap, MappedItem
from connect.modules.integrations.domain.records import (
    Connection,
    Direction,
    InboundMessage,
    Link,
    LinkKind,
    MessageDirection,
    MessageMove,
    OutboundMessage,
)
from connect.modules.integrations.domain.results import AckRecord, Result

ConnectionSort = Literal["name", "-name", "created_at", "-created_at"]
InSort = Literal["received_at", "-received_at", "kind", "-kind", "status", "-status"]
OutSort = Literal["created_at", "-created_at", "kind", "-kind", "status", "-status"]


@dataclass(frozen=True, slots=True)
class MessageQuery:
    q: str = ""
    """Matches the message kind or the outside system's id; the payload is sealed and is
    never searched."""
    statuses: tuple[str, ...] = ()
    connection_id: UUID | None = None
    since: datetime | None = None
    until: datetime | None = None
    sort: str = "-received_at"
    limit: int = 50
    offset: int = 0


class IntegrationStore(Protocol):
    # ---- connections -------------------------------------------------------------------
    async def add_connection(self, connection: Connection) -> None:
        """A second connection with the same name is refused (`ConflictError`)."""
        ...

    async def get_connection(self, tenant_id: UUID, connection_id: UUID) -> Connection | None: ...

    async def save_connection(self, connection: Connection) -> None: ...

    async def connections(
        self,
        tenant_id: UUID,
        *,
        q: str,
        active: bool | None,
        direction: Direction | None,
        sort: ConnectionSort,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Connection], int]: ...

    async def active_connections(self, tenant_id: UUID) -> builtins.list[Connection]: ...

    # ---- field maps ---------------------------------------------------------------------
    async def add_map(self, field_map: FieldMap) -> None:
        """A version given twice is refused (`ConflictError`)."""
        ...

    async def current_map(
        self, tenant_id: UUID, connection_id: UUID, kind: str
    ) -> FieldMap | None: ...

    async def map_versions(
        self, tenant_id: UUID, connection_id: UUID, kind: str
    ) -> builtins.list[FieldMap]:
        """Newest first."""
        ...

    async def map_kinds(self, tenant_id: UUID, connection_id: UUID) -> builtins.list[FieldMap]:
        """The current map of each kind, by kind."""
        ...

    # ---- messages in --------------------------------------------------------------------
    async def add_inbound(self, message: InboundMessage) -> bool:
        """Keep it once per connection and external id. False: it was already kept."""
        ...

    async def get_inbound(self, tenant_id: UUID, message_id: UUID) -> InboundMessage | None: ...

    async def lock_inbound(self, tenant_id: UUID, message_id: UUID) -> InboundMessage | None: ...

    async def save_inbound(self, message: InboundMessage) -> None: ...

    async def inbound(
        self, tenant_id: UUID, query: MessageQuery
    ) -> tuple[builtins.list[InboundMessage], int]: ...

    async def inbound_to_work(self, tenant_id: UUID, *, limit: int) -> builtins.list[UUID]:
        """Messages received or mapped, oldest first."""
        ...

    # ---- messages out -------------------------------------------------------------------
    async def add_outbound(self, message: OutboundMessage) -> bool:
        """Keep it once per connection and external id. False: it was already kept."""
        ...

    async def get_outbound(self, tenant_id: UUID, message_id: UUID) -> OutboundMessage | None: ...

    async def lock_outbound(self, tenant_id: UUID, message_id: UUID) -> OutboundMessage | None: ...

    async def save_outbound(self, message: OutboundMessage) -> None: ...

    async def outbound(
        self, tenant_id: UUID, query: MessageQuery
    ) -> tuple[builtins.list[OutboundMessage], int]: ...

    async def outbound_due(
        self, tenant_id: UUID, now: datetime, *, limit: int
    ) -> builtins.list[UUID]:
        """Queued messages whose next try is due, oldest first."""
        ...

    # ---- history and links --------------------------------------------------------------
    async def add_move(self, move: MessageMove) -> None: ...

    async def moves(
        self, tenant_id: UUID, direction: MessageDirection, message_id: UUID
    ) -> builtins.list[MessageMove]:
        """Oldest first."""
        ...

    async def add_link(self, link: Link) -> None:
        """Keep it once per connection, kind and external id."""
        ...

    async def find_link(
        self, tenant_id: UUID, connection_id: UUID, kind: LinkKind, external_id: str
    ) -> UUID | None: ...

    async def links_to(
        self, tenant_id: UUID, kind: LinkKind, record_id: UUID, connection_ids: Collection[UUID]
    ) -> dict[UUID, str]:
        """For each of these connections that knows the record: its own id of it."""
        ...

    # ---- results and acknowledgements (HL7) --------------------------------------------
    async def inbound_by_external(
        self, tenant_id: UUID, connection_id: UUID, external_id: str
    ) -> InboundMessage | None: ...

    async def set_link(self, link: Link) -> None:
        """Keep it, or point the connection's id at this record instead (a booking moved,
        a result corrected)."""
        ...

    async def add_result(self, result: Result) -> None: ...

    async def get_result(self, tenant_id: UUID, result_id: UUID) -> Result | None: ...

    async def results(
        self, tenant_id: UUID, contact_id: UUID, *, limit: int, offset: int
    ) -> tuple[builtins.list[Result], int]:
        """Newest first."""
        ...

    async def add_ack(self, ack: AckRecord) -> None: ...

    async def acks(
        self, tenant_id: UUID, direction: MessageDirection, message_id: UUID
    ) -> builtins.list[AckRecord]:
        """Oldest first: the acknowledgements of one message in or out."""
        ...

    async def outbound_of_record(
        self, tenant_id: UUID, connection_id: UUID, record_type: str, record_id: UUID
    ) -> builtins.list[OutboundMessage]:
        """The messages queued for this record on this connection, oldest first."""
        ...


class Contacts(Protocol):
    """The people a client serves, kept by `contacts`."""

    async def exists(self, tenant_id: UUID, contact_id: UUID) -> bool:
        """On file and not merged into another."""
        ...

    async def matching(
        self, tenant_id: UUID, values: Mapping[str, str], on: Sequence[str]
    ) -> builtins.list[UUID]:
        """Every contact (not merged) whose identifiers named in `on` are each exactly
        these values. The caller decides what one, none or several mean."""
        ...

    async def add(self, tenant_id: UUID, values: Mapping[str, str], *, anyway: bool) -> UUID:
        """Add a contact with these values, through contacts' own checks. Unless `anyway`
        (a person chose to add a new one), a possible second record of someone on file is
        refused (`ValidationError`)."""
        ...

    async def values(self, tenant_id: UUID, contact_id: UUID) -> dict[str, str] | None:
        """The contact's fields a message names a person with, or None when not on file."""
        ...

    async def differs(
        self, tenant_id: UUID, contact_id: UUID, values: Mapping[str, str]
    ) -> builtins.list[str]:
        """The names of the fields given that are not what the contact has now."""
        ...

    async def update(self, tenant_id: UUID, contact_id: UUID, values: Mapping[str, str]) -> None:
        """Change the fields given through contacts' own change (its checks); the others
        stay as they are."""
        ...


class Appointments(Protocol):
    """The bookings of `scheduling`, through its own service (the one booking path)."""

    async def book(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID,
        starts_at: datetime,
        minutes: int,
        purpose: str,
        resource_id: UUID | None,
        type_id: UUID | None,
        mode: str,
    ) -> UUID:
        """With a resource it is booked; without one it is a request a person books."""
        ...

    async def status(self, tenant_id: UUID, appointment_id: UUID) -> str | None:
        """The appointment's status, or None when it is not on file."""
        ...

    async def reschedule(
        self, tenant_id: UUID, appointment_id: UUID, *, starts_at: datetime, reason: str
    ) -> UUID:
        """A new appointment at the new time; the old one points at it. Returns the new
        id."""
        ...

    async def cancel(self, tenant_id: UUID, appointment_id: UUID, reason: str) -> None: ...

    async def starts_at(self, tenant_id: UUID, appointment_id: UUID) -> datetime | None: ...


class Orders(Protocol):
    async def add_draft(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        values: Mapping[str, Any],
        items: Sequence[MappedItem],
    ) -> UUID:
        """A new order as a person would add it (it starts open, with the next number),
        through orders' own checks."""
        ...


class Documents(Protocol):
    async def attach(
        self,
        tenant_id: UUID,
        *,
        owner_type: str,
        owner_id: UUID,
        kind: str,
        title: str,
        file: PartnerFile,
    ) -> UUID:
        """Keep the file as a document of the record, through documents' own service."""
        ...


class Coverage(Protocol):
    async def add_policy(
        self, tenant_id: UUID, contact_id: UUID, values: Mapping[str, str]
    ) -> UUID: ...


class WorkQueue(Protocol):
    async def raise_item(
        self, message: InboundMessage, connection: Connection, reason: str
    ) -> UUID: ...

    async def settle(self, tenant_id: UUID, item_id: UUID, *, resolved: bool, words: str) -> None:
        """Close the item: resolved (applied) or withdrawn (rejected)."""
        ...


class Savepoint(Protocol):
    """Everything one message makes is kept, or none of it."""

    def __call__(self) -> AbstractAsyncContextManager[object]: ...
