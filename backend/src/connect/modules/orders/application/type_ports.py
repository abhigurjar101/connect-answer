"""What order type setup, CMN tools, Rx drafts and the order events need from storage and
from the modules around them. The host wires each port; orders imports no other module
but `reference`'s types."""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol
from uuid import UUID

from connect.modules.orders.domain.cmn import PaperLink, QuestionSet, RxDraft
from connect.modules.orders.domain.order_types import (
    AutoMove,
    DefaultLine,
    DeviceField,
    DeviceValues,
    MessageEvent,
    OrderTypeRecord,
    TypeCode,
    TypeMessage,
    TypeSetup,
    TypeTemplate,
)
from connect.modules.orders.domain.orders import Order, OrderStatus
from connect.modules.orders.domain.paperwork import Paper
from connect.modules.orders.domain.type_versions import TypeLinks, TypeVersion


class OrderTypeStore(Protocol):
    async def records(self, tenant_id: UUID) -> builtins.list[OrderTypeRecord]: ...

    async def record(self, tenant_id: UUID, code: str) -> OrderTypeRecord | None: ...

    async def save_record(self, record: OrderTypeRecord) -> None: ...

    async def setup(self, tenant_id: UUID, code: str) -> TypeSetup | None:
        """The old screen's setup of a type (t_0086). None: nothing saved yet."""
        ...

    async def save_setup(self, tenant_id: UUID, code: str, setup: TypeSetup) -> None: ...

    async def lines(
        self, tenant_id: UUID, order_type: str | None = None
    ) -> builtins.list[DefaultLine]:
        """The default lines of one type, or of every type."""
        ...

    async def replace_lines(
        self, tenant_id: UUID, order_type: str, lines: Sequence[DefaultLine]
    ) -> None: ...

    async def diagnoses(self, tenant_id: UUID, order_type: str) -> builtins.list[str]: ...

    async def replace_diagnoses(
        self, tenant_id: UUID, order_type: str, codes: Sequence[str]
    ) -> None: ...

    async def templates(
        self, tenant_id: UUID, order_type: str | None = None
    ) -> builtins.list[TypeTemplate]: ...

    async def template(self, tenant_id: UUID, template_id: UUID) -> TypeTemplate | None: ...

    async def save_template(self, template: TypeTemplate) -> None:
        """Add or change."""
        ...

    async def messages(
        self, tenant_id: UUID, order_type: str | None = None
    ) -> builtins.list[TypeMessage]: ...

    async def replace_messages(
        self, tenant_id: UUID, order_type: str, messages: Sequence[TypeMessage]
    ) -> None: ...

    async def codes(self, tenant_id: UUID) -> builtins.list[TypeCode]: ...

    async def replace_codes(
        self, tenant_id: UUID, order_type: str, codes: Sequence[TypeCode]
    ) -> None:
        """The type's outside codes; a code another type had moves to this one."""
        ...

    async def fields(self, tenant_id: UUID, order_type: str) -> builtins.list[DeviceField]: ...

    async def replace_fields(
        self, tenant_id: UUID, order_type: str, fields: Sequence[DeviceField]
    ) -> None:
        """Keep these fields (by key); a field left out is kept switched off, so values
        already saved still show."""
        ...

    async def values(self, tenant_id: UUID, order_id: UUID) -> DeviceValues | None: ...

    async def save_values(self, values: DeviceValues) -> None: ...

    async def auto_moves(self, tenant_id: UUID) -> builtins.list[AutoMove]: ...

    async def save_auto_move(self, move: AutoMove) -> None: ...

    async def remove_auto_move(self, tenant_id: UUID, move_id: UUID) -> bool: ...


class CmnStore(Protocol):
    async def links_of_paper(self, tenant_id: UUID, paper_id: UUID) -> builtins.list[PaperLink]:
        """Live and ended, oldest first."""
        ...

    async def links_of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[PaperLink]:
        """Live links into this order."""
        ...

    async def add_link(self, link: PaperLink) -> None: ...

    async def end_link(self, tenant_id: UUID, link_id: UUID, *, by: UUID, at: datetime) -> bool: ...

    async def relink(self, tenant_id: UUID, old_paper: UUID, new_paper: UUID, at: datetime) -> int:
        """Move every live link of the old paper to the new one. Returns how many moved."""
        ...

    async def question_sets(self, tenant_id: UUID) -> builtins.list[QuestionSet]: ...

    async def save_question_set(self, tenant_id: UUID, found: QuestionSet) -> None: ...

    async def remove_question_set(self, tenant_id: UUID, key: str) -> bool: ...

    async def drafts(
        self, tenant_id: UUID, *, contact_id: UUID | None, order_id: UUID | None
    ) -> builtins.list[RxDraft]:
        """Newest first."""
        ...

    async def draft(self, tenant_id: UUID, draft_id: UUID) -> RxDraft | None: ...

    async def save_draft(self, draft: RxDraft) -> None:
        """Add or change."""
        ...


class TypeFiles(Protocol):
    """PDFs kept as documents, by `documents`."""

    async def keep(
        self,
        tenant_id: UUID,
        *,
        owner_type: str,
        owner_id: UUID,
        kind: str,
        title: str,
        data: bytes,
        by: UUID,
    ) -> UUID: ...

    async def read(self, tenant_id: UUID, document_id: UUID) -> bytes: ...


@dataclass(frozen=True, slots=True)
class PrintHeader:
    """What the top of a printed page says: the organization, the order and the contact."""

    organization: str
    order_number: str = ""
    contact_name: str = ""
    contact_birth_date: str = ""
    printed_on: date | None = None
    organization_phone: str = ""


@dataclass(frozen=True, slots=True)
class PrintedQuestion:
    section: str
    text: str
    answer: str


class PaperPrinter(Protocol):
    def with_cover(self, header: PrintHeader, title: str, template: bytes) -> bytes:
        """A cover page naming the order and contact, then the template's pages."""
        ...

    def questions(
        self,
        header: PrintHeader,
        title: str,
        facts: Sequence[tuple[str, str]],
        answers: Sequence[PrintedQuestion],
    ) -> bytes:
        """A filled-in question set with a signature block for the prescriber."""
        ...


class People(Protocol):
    """The contact's name and date of birth and the organization's name and phone, for a
    printed page (from `contacts` and `tenants`)."""

    async def header(
        self, tenant_id: UUID, contact_id: UUID, branch_id: UUID | None
    ) -> PrintHeader: ...


class OrderMessenger(Protocol):
    """Sends one of orders' templates to the order's contact, through `messaging`, which
    asks the contact's consent and keeps the quiet hours. Returns the message's status."""

    async def send(
        self,
        order: Order,
        template_key: str,
        *,
        event: MessageEvent,
        by: UUID | None,
        key: str = "",
    ) -> str:
        """`key` makes a repeat of the same send (an outbox event handled again) one
        message; empty: every send is a new message."""
        ...

    def template_keys(self) -> Mapping[str, str]:
        """Orders' template keys with their labels."""
        ...


class OrderEvents(Protocol):
    """Told, in the same transaction, when an order is made, its type changes or its
    status moves. The host writes each to the tenant's outbox."""

    async def created(self, order: Order, *, by: UUID | None, by_module: str) -> None: ...

    async def type_changed(self, order: Order, before: str, *, by: UUID | None) -> None: ...

    async def status_changed(
        self,
        order: Order,
        from_status: OrderStatus,
        to_status: OrderStatus,
        *,
        by: UUID | None,
        by_module: str,
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class PrescribingScreen:
    vendor: str
    url: str
    expires_at: datetime | None = None


class Prescribing(Protocol):
    """The e-prescribing vendor's screen for the contact, through the `EPrescribing`
    integration port. Raises `ServiceUnavailableError` when it is not set up."""

    @property
    def configured(self) -> bool: ...

    async def screen(
        self, tenant_id: UUID, user_id: UUID, contact_id: UUID, medications: Sequence[str]
    ) -> PrescribingScreen: ...


class PaperLinks(Protocol):
    """Papers of other orders linked into an order (one CMN on several orders), and moving
    the links when a paper is replaced."""

    async def linked(self, order: Order) -> builtins.list[Paper]:
        """The linked papers, each with the item of this order it is for."""
        ...

    async def relink(self, tenant_id: UUID, old_paper: UUID, new_paper: UUID) -> int: ...


class TypeVersionStore(Protocol):
    """An order type's version history and links (t_0107). Versions are only added to."""

    async def latest_version(self, tenant_id: UUID, order_type: str) -> TypeVersion | None: ...

    async def add_version(self, version: TypeVersion) -> None: ...

    async def versions(self, tenant_id: UUID, order_type: str) -> builtins.list[TypeVersion]:
        """Newest first, each with its copy of the setup."""
        ...

    async def version(
        self, tenant_id: UUID, order_type: str, number: int
    ) -> TypeVersion | None: ...

    async def links(self, tenant_id: UUID, order_type: str) -> TypeLinks | None: ...

    async def save_links(self, links: TypeLinks) -> None: ...


class ProductCatalog(Protocol):
    """Which inventory items are the organization's, through `inventory`."""

    async def known(self, tenant_id: UUID, item_ids: Sequence[UUID]) -> set[UUID]: ...
