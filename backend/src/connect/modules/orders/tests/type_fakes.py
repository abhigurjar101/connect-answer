"""Order type setup, CMN links, question sets and prescription drafts kept in memory, for
tests. Synthetic data only."""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from uuid import UUID, uuid4

from connect.modules.orders.application.type_ports import (
    PrescribingScreen,
    PrintedQuestion,
    PrintHeader,
)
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
from connect.modules.orders.domain.orders import Order
from connect.modules.reference.domain.lists import ListDef, Option


class MemoryTypeStore:
    def __init__(self) -> None:
        self.records_: dict[str, OrderTypeRecord] = {}
        self.lines_: list[DefaultLine] = []
        self.diagnoses_: dict[str, list[str]] = {}
        self.templates_: dict[UUID, TypeTemplate] = {}
        self.messages_: dict[str, list[TypeMessage]] = {}
        self.codes_: list[TypeCode] = []
        self.fields_: dict[str, list[DeviceField]] = {}
        self.values_: dict[UUID, DeviceValues] = {}
        self.moves_: dict[UUID, AutoMove] = {}
        self.setups_: dict[str, TypeSetup] = {}

    async def records(self, tenant_id: UUID) -> builtins.list[OrderTypeRecord]:
        return [r for r in self.records_.values() if r.tenant_id == tenant_id]

    async def record(self, tenant_id: UUID, code: str) -> OrderTypeRecord | None:
        found = self.records_.get(code)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_record(self, record: OrderTypeRecord) -> None:
        self.records_[record.code] = record

    async def setup(self, tenant_id: UUID, code: str) -> TypeSetup | None:
        return self.setups_.get(code)

    async def save_setup(self, tenant_id: UUID, code: str, setup: TypeSetup) -> None:
        self.setups_[code] = setup

    async def lines(
        self, tenant_id: UUID, order_type: str | None = None
    ) -> builtins.list[DefaultLine]:
        return [
            x
            for x in self.lines_
            if x.tenant_id == tenant_id and (order_type is None or x.order_type == order_type)
        ]

    async def replace_lines(
        self, tenant_id: UUID, order_type: str, lines: Sequence[DefaultLine]
    ) -> None:
        self.lines_ = [x for x in self.lines_ if x.order_type != order_type] + list(lines)

    async def diagnoses(self, tenant_id: UUID, order_type: str) -> builtins.list[str]:
        return list(self.diagnoses_.get(order_type, []))

    async def replace_diagnoses(
        self, tenant_id: UUID, order_type: str, codes: Sequence[str]
    ) -> None:
        self.diagnoses_[order_type] = list(codes)

    async def templates(
        self, tenant_id: UUID, order_type: str | None = None
    ) -> builtins.list[TypeTemplate]:
        return [
            t
            for t in self.templates_.values()
            if t.tenant_id == tenant_id and (order_type is None or t.order_type == order_type)
        ]

    async def template(self, tenant_id: UUID, template_id: UUID) -> TypeTemplate | None:
        return self.templates_.get(template_id)

    async def save_template(self, template: TypeTemplate) -> None:
        self.templates_[template.id] = template

    async def messages(
        self, tenant_id: UUID, order_type: str | None = None
    ) -> builtins.list[TypeMessage]:
        if order_type is None:
            return [m for found in self.messages_.values() for m in found]
        return list(self.messages_.get(order_type, []))

    async def replace_messages(
        self, tenant_id: UUID, order_type: str, messages: Sequence[TypeMessage]
    ) -> None:
        self.messages_[order_type] = list(messages)

    async def codes(self, tenant_id: UUID) -> builtins.list[TypeCode]:
        return list(self.codes_)

    async def replace_codes(
        self, tenant_id: UUID, order_type: str, codes: Sequence[TypeCode]
    ) -> None:
        keys = {(c.system.casefold(), c.outside_code.casefold()) for c in codes}
        self.codes_ = [
            c
            for c in self.codes_
            if c.order_type != order_type
            and (c.system.casefold(), c.outside_code.casefold()) not in keys
        ] + list(codes)

    async def fields(self, tenant_id: UUID, order_type: str) -> builtins.list[DeviceField]:
        return list(self.fields_.get(order_type, []))

    async def replace_fields(
        self, tenant_id: UUID, order_type: str, fields: Sequence[DeviceField]
    ) -> None:
        keys = {f.key for f in fields}
        kept = [
            replace(f, active=False, position=1000)
            for f in self.fields_.get(order_type, [])
            if f.key not in keys
        ]
        self.fields_[order_type] = [*fields, *kept]

    async def values(self, tenant_id: UUID, order_id: UUID) -> DeviceValues | None:
        return self.values_.get(order_id)

    async def save_values(self, values: DeviceValues) -> None:
        self.values_[values.order_id] = values

    async def auto_moves(self, tenant_id: UUID) -> builtins.list[AutoMove]:
        return [m for m in self.moves_.values() if m.tenant_id == tenant_id]

    async def save_auto_move(self, move: AutoMove) -> None:
        self.moves_[move.id] = move

    async def remove_auto_move(self, tenant_id: UUID, move_id: UUID) -> bool:
        return self.moves_.pop(move_id, None) is not None


class MemoryCmnStore:
    def __init__(self) -> None:
        self.links: dict[UUID, PaperLink] = {}
        self.sets: dict[str, QuestionSet] = {}
        self.drafts_: dict[UUID, RxDraft] = {}

    async def links_of_paper(self, tenant_id: UUID, paper_id: UUID) -> builtins.list[PaperLink]:
        return [x for x in self.links.values() if x.paper_id == paper_id]

    async def links_of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[PaperLink]:
        return [x for x in self.links.values() if x.order_id == order_id and x.live]

    async def add_link(self, link: PaperLink) -> None:
        self.links[link.id] = link

    async def end_link(self, tenant_id: UUID, link_id: UUID, *, by: UUID, at: datetime) -> bool:
        found = self.links.get(link_id)
        if found is None or not found.live:
            return False
        self.links[link_id] = replace(found, unlinked_at=at, unlinked_by=by)
        return True

    async def relink(self, tenant_id: UUID, old_paper: UUID, new_paper: UUID, at: datetime) -> int:
        moved = 0
        for link in list(self.links.values()):
            if link.paper_id == old_paper and link.live:
                self.links[link.id] = replace(link, paper_id=new_paper)
                moved += 1
        return moved

    async def question_sets(self, tenant_id: UUID) -> builtins.list[QuestionSet]:
        return list(self.sets.values())

    async def save_question_set(self, tenant_id: UUID, found: QuestionSet) -> None:
        self.sets[found.key] = found

    async def remove_question_set(self, tenant_id: UUID, key: str) -> bool:
        return self.sets.pop(key, None) is not None

    async def drafts(
        self, tenant_id: UUID, *, contact_id: UUID | None, order_id: UUID | None
    ) -> builtins.list[RxDraft]:
        found = [
            d
            for d in self.drafts_.values()
            if (contact_id is None or d.contact_id == contact_id)
            and (order_id is None or d.order_id == order_id)
        ]
        return sorted(found, key=lambda d: d.created_at, reverse=True)

    async def draft(self, tenant_id: UUID, draft_id: UUID) -> RxDraft | None:
        return self.drafts_.get(draft_id)

    async def save_draft(self, draft: RxDraft) -> None:
        self.drafts_[draft.id] = draft


class EditableLists:
    """The client's lists, with the order type list changed by cloning."""

    def __init__(self, lists: Sequence[ListDef]) -> None:
        self.lists = list(lists)

    async def current(self, tenant_id: UUID) -> tuple[ListDef, ...]:
        return tuple(self.lists)

    async def add_option(self, tenant_id: UUID, code: str, label: str) -> None:
        self.lists = [
            replace(d, options=(*d.options, Option(code, label))) if d.key == "order_type" else d
            for d in self.lists
        ]


@dataclass
class MemoryFiles:
    kept: dict[UUID, tuple[str, UUID, str, bytes]] = field(
        default_factory=dict[UUID, tuple[str, UUID, str, bytes]]
    )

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
    ) -> UUID:
        document_id = uuid4()
        self.kept[document_id] = (owner_type, owner_id, kind, data)
        return document_id

    async def read(self, tenant_id: UUID, document_id: UUID) -> bytes:
        return self.kept[document_id][3]


class TextPaperPrinter:
    """Prints as plain text, so a test reads what a page says."""

    def with_cover(self, header: PrintHeader, title: str, template: bytes) -> bytes:
        return f"COVER {title} {header.order_number} {header.contact_name}\n".encode() + template

    def questions(
        self,
        header: PrintHeader,
        title: str,
        facts: Sequence[tuple[str, str]],
        answers: Sequence[PrintedQuestion],
    ) -> bytes:
        lines = [title, header.order_number, *(f"{k}: {v}" for k, v in facts if v)]
        lines += [f"{a.text} = {a.answer}" for a in answers]
        return "\n".join(lines).encode()


class FakePeople:
    async def header(
        self, tenant_id: UUID, contact_id: UUID, branch_id: UUID | None
    ) -> PrintHeader:
        return PrintHeader(organization="Sample Medical Supply", contact_name="Pat Example")


@dataclass
class FakeMessenger:
    sent: list[tuple[UUID, str, MessageEvent, str]] = field(
        default_factory=list[tuple[UUID, str, MessageEvent, str]]
    )

    def template_keys(self) -> Mapping[str, str]:
        return {"order_confirmation": "Order confirmation", "order_on_hold": "Order on hold"}

    async def send(
        self,
        order: Order,
        template_key: str,
        *,
        event: MessageEvent,
        by: UUID | None,
        key: str = "",
    ) -> str:
        self.sent.append((order.id, template_key, event, key))
        return "queued"


@dataclass
class FakeOutbox:
    events: list[tuple[str, Mapping[str, object]]] = field(
        default_factory=list[tuple[str, Mapping[str, object]]]
    )

    def append(
        self,
        *,
        tenant_id: UUID | None,
        event_type: str,
        payload: Mapping[str, object],
        occurred_at: datetime,
    ) -> UUID:
        self.events.append((event_type, payload))
        return uuid4()


@dataclass
class FakePrescribing:
    configured: bool = True
    asked: list[tuple[UUID, tuple[str, ...]]] = field(
        default_factory=list[tuple[UUID, tuple[str, ...]]]
    )

    async def screen(
        self, tenant_id: UUID, user_id: UUID, contact_id: UUID, medications: Sequence[str]
    ) -> PrescribingScreen:
        self.asked.append((contact_id, tuple(medications)))
        return PrescribingScreen("Test vendor", "http://localhost/screen/1")


@dataclass
class FakeBranches:
    known: set[UUID] = field(default_factory=set[UUID])

    async def exists(self, tenant_id: UUID, branch_id: UUID) -> bool:
        return branch_id in self.known
