"""Orders kept in memory, for tests. Synthetic data only."""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any
from uuid import UUID

from connect.modules.orders.application.ports import OrderFilter
from connect.modules.orders.domain.checks import (
    CheckSetting,
    CheckSettings,
    ContactState,
    clean_payer_checks,
    payer_settings,
)
from connect.modules.orders.domain.delivery import Delivery, StockHold
from connect.modules.orders.domain.forms import (
    FormTemplate,
    OrderForm,
    Organization,
    Person,
    Sheet,
    SignaturePage,
)
from connect.modules.orders.domain.insurance import Completion, OrderPolicy, PolicyOption
from connect.modules.orders.domain.orders import Order, OrderStatus, StatusMove
from connect.modules.orders.domain.paperwork import (
    Paper,
    PaperMove,
    PaperworkSettings,
    PayerPaperwork,
)
from connect.modules.orders.domain.shipments import LIVE, Shipment, ShipmentMove
from connect.modules.reference.domain.lists import ListDef
from connect.platform.common.errors import ConflictError


class MemoryOrderStore:
    def __init__(self) -> None:
        self.orders: dict[UUID, Order] = {}
        self.history: list[StatusMove] = []
        self.settings: dict[tuple[UUID, str, str], CheckSettings] = {}
        self.counter: dict[UUID, int] = {}
        self.locks: list[UUID] = []

    async def get(self, tenant_id: UUID, order_id: UUID) -> Order | None:
        found = self.orders.get(order_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def lock(self, tenant_id: UUID, order_id: UUID) -> Order | None:
        self.locks.append(order_id)
        return await self.get(tenant_id, order_id)

    async def get_many(self, tenant_id: UUID, order_ids: Sequence[UUID]) -> builtins.list[Order]:
        wanted = set(order_ids)
        return sorted(
            (o for o in self.orders.values() if o.tenant_id == tenant_id and o.id in wanted),
            key=lambda o: o.created_at,
        )

    async def page(
        self, tenant_id: UUID, where: OrderFilter, *, limit: int, offset: int
    ) -> tuple[builtins.list[Order], int]:
        found = [
            o
            for o in self.orders.values()
            if o.tenant_id == tenant_id
            and (where.status is None or o.status == where.status)
            and (not where.order_type or o.order_type == where.order_type)
            and (where.contact_id is None or o.contact_id == where.contact_id)
            and (where.branch_id is None or o.branch_id == where.branch_id)
            and (not where.number or where.number in o.number)
            and (where.assignee_id is None or o.assignee_id == where.assignee_id)
            and (not where.unassigned or o.assignee_id is None)
            and (where.approval is None or o.approval == where.approval)
            and (where.purpose is None or o.purpose == where.purpose)
            and (where.from_order_id is None or o.from_order_id == where.from_order_id)
            and (where.owner_id is None or o.owner_id == where.owner_id)
            and (where.warehouse_id is None or o.warehouse_id == where.warehouse_id)
            and (not where.statuses or o.status in where.statuses)
            and (not where.order_types or o.order_type in where.order_types)
            and ((o.deleted_at is not None) == where.deleted)
            and (
                not where.prescriber
                or where.prescriber.lower() in o.prescriber_name.lower()
                or where.prescriber == o.prescriber_npi
            )
            and (not where.needed_from or o.needed_date >= where.needed_from)
            and (not where.needed_to or "" < o.needed_date <= where.needed_to)
        ]
        found.sort(key=lambda o: o.created_at, reverse=True)
        return found[offset : offset + limit], len(found)

    async def of_contact(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[Order]:
        return sorted(
            (
                o
                for o in self.orders.values()
                if o.tenant_id == tenant_id and o.contact_id == contact_id
            ),
            key=lambda o: o.created_at,
        )

    async def not_cancelled(self, tenant_id: UUID) -> builtins.list[Order]:
        return sorted(
            (
                o
                for o in self.orders.values()
                if o.tenant_id == tenant_id and o.status != "cancelled"
            ),
            key=lambda o: o.created_at,
        )

    async def add(self, order: Order) -> None:
        self.orders[order.id] = order

    async def save(self, order: Order) -> None:
        self.orders[order.id] = order

    async def add_move(self, move: StatusMove) -> None:
        self.history.append(move)

    async def moves(self, tenant_id: UUID, order_id: UUID) -> builtins.list[StatusMove]:
        return [m for m in self.history if m.tenant_id == tenant_id and m.order_id == order_id]

    async def next_number(self, tenant_id: UUID) -> str:
        self.counter[tenant_id] = self.counter.get(tenant_id, 0) + 1
        return f"ORD-{self.counter[tenant_id]:06d}"

    async def repoint(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        for order in list(self.orders.values()):
            if order.tenant_id == tenant_id and order.contact_id == from_id:
                self.orders[order.id] = replace(order, contact_id=to_id)

    async def check_settings(self, tenant_id: UUID) -> builtins.list[CheckSettings]:
        return [s for (tenant, _t, _s), s in self.settings.items() if tenant == tenant_id]

    async def save_check_settings(self, settings: CheckSettings) -> None:
        self.settings[(settings.tenant_id, settings.order_type, settings.status)] = settings


class FixedLists:
    def __init__(self, lists: Sequence[ListDef]) -> None:
        self._lists = tuple(lists)

    async def current(self, tenant_id: UUID) -> tuple[ListDef, ...]:
        return self._lists


@dataclass
class FakeContacts:
    states: dict[UUID, ContactState] = field(default_factory=dict[UUID, ContactState])

    async def state(self, tenant_id: UUID, contact_id: UUID) -> ContactState | None:
        return self.states.get(contact_id)


@dataclass
class FakeCoverage:
    policies: set[UUID] = field(default_factory=set[UUID])
    authorized: set[UUID] = field(default_factory=set[UUID])
    asked: list[str] = field(default_factory=list[str])

    async def has_policy(self, tenant_id: UUID, contact_id: UUID, day: date) -> bool:
        self.asked.append("policy")
        return contact_id in self.policies

    async def has_authorization(self, tenant_id: UUID, order_id: UUID, day: date) -> bool:
        self.asked.append("authorization")
        return order_id in self.authorized

    async def setup_authorized(self, tenant_id: UUID, order_id: UUID, day: date) -> bool:
        self.asked.append("authorization_dates")
        return order_id in self.authorized

    payers: dict[UUID, str] = field(default_factory=dict[UUID, str])

    async def primary_payer(self, tenant_id: UUID, contact_id: UUID, day: date) -> str:
        return self.payers.get(contact_id, "")


@dataclass
class FakePayerChecks:
    """A payer's own checks by payer id and order type ("" for every type), as the rules
    module would resolve them: the type's own first, else the payer's for every type."""

    bodies: dict[tuple[str, str], Mapping[str, Any]] = field(
        default_factory=dict[tuple[str, str], Mapping[str, Any]]
    )

    def set(self, payer_id: str, body: Mapping[str, Any], order_type: str = "") -> None:
        self.bodies[(payer_id, order_type)] = clean_payer_checks(body)

    async def checks(
        self, tenant_id: UUID, payer_id: str, order_type: str, status: OrderStatus, day: date
    ) -> tuple[CheckSetting, ...] | None:
        body = self.bodies.get((payer_id, order_type)) or self.bodies.get((payer_id, ""))
        return payer_settings(body, status) if body is not None else None


@dataclass
class FakeDocuments:
    kinds_of: dict[UUID, frozenset[str]] = field(default_factory=dict[UUID, frozenset[str]])

    async def kinds(self, tenant_id: UUID, order_id: UUID) -> frozenset[str]:
        return self.kinds_of.get(order_id, frozenset())


@dataclass
class Refuse:
    why: str = "a claim exists for this order"

    async def refuses(self, tenant_id: UUID, order: Order) -> str:
        return self.why


class MemoryPaperworkStore:
    def __init__(self, orders: MemoryOrderStore) -> None:
        self.orders = orders
        self.papers: dict[UUID, Paper] = {}
        self.moves_kept: list[PaperMove] = []
        self.kept_settings: dict[UUID, PaperworkSettings] = {}

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[Paper]:
        return sorted(
            (
                p
                for p in self.papers.values()
                if p.tenant_id == tenant_id and p.order_id == order_id
            ),
            key=lambda p: p.created_at,
        )

    async def get(self, tenant_id: UUID, paper_id: UUID) -> Paper | None:
        found = self.papers.get(paper_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def lock(self, tenant_id: UUID, paper_id: UUID) -> Paper | None:
        return await self.get(tenant_id, paper_id)

    def _one_current(self, paper: Paper) -> None:
        for other in self.papers.values():
            if (
                other.id != paper.id
                and (other.tenant_id, other.order_id, other.key)
                == (paper.tenant_id, paper.order_id, paper.key)
                and not other.replaced
                and not paper.replaced
            ):
                raise AssertionError("two current papers of one need")

    async def add(self, paper: Paper) -> None:
        self._one_current(paper)
        self.papers[paper.id] = paper

    async def save(self, paper: Paper) -> None:
        self._one_current(paper)
        self.papers[paper.id] = paper

    async def add_move(self, move: PaperMove) -> None:
        self.moves_kept.append(move)

    async def moves(self, tenant_id: UUID, paper_id: UUID) -> builtins.list[PaperMove]:
        return [m for m in self.moves_kept if m.tenant_id == tenant_id and m.paper_id == paper_id]

    async def expiring(
        self,
        tenant_id: UUID,
        *,
        day: date,
        until: date,
        limit: int,
        offset: int,
        unwarned: bool = False,
    ) -> tuple[builtins.list[Paper], int]:
        found = sorted(
            (
                p
                for p in self.papers.values()
                if p.tenant_id == tenant_id
                and p.state == "valid"
                and not p.replaced
                and p.valid_until is not None
                and day <= p.valid_until <= until
                and (not unwarned or p.warned_on is None)
                and (o := self.orders.orders.get(p.order_id)) is not None
                and o.status != "cancelled"
            ),
            key=lambda p: (p.valid_until, p.id),
        )
        return found[offset : offset + limit], len(found)

    async def past_due(self, tenant_id: UUID, day: date) -> builtins.list[Paper]:
        return [
            p
            for p in self.papers.values()
            if p.tenant_id == tenant_id
            and p.state == "valid"
            and p.valid_until is not None
            and p.valid_until < day
        ]

    async def settings(self, tenant_id: UUID) -> PaperworkSettings | None:
        return self.kept_settings.get(tenant_id)

    async def save_settings(self, settings: PaperworkSettings) -> None:
        self.kept_settings[settings.tenant_id] = settings


@dataclass
class FakeDocumentsKnown:
    known: set[UUID] = field(default_factory=set[UUID])

    async def exists(self, tenant_id: UUID, document_id: UUID) -> bool:
        return document_id in self.known


@dataclass
class FakePaperworkRules:
    by_payer: dict[str, PayerPaperwork] = field(default_factory=dict[str, PayerPaperwork])

    async def paperwork(
        self, tenant_id: UUID, payer_id: str, order_type: str, day: date
    ) -> PayerPaperwork | None:
        return self.by_payer.get(payer_id)


@dataclass
class FakeQueue:
    raised: list[tuple[UUID, UUID, str]] = field(default_factory=list[tuple[UUID, UUID, str]])

    async def raise_expiring(
        self, tenant_id: UUID, order: Order, paper: Paper, summary: str
    ) -> None:
        self.raised.append((order.id, paper.id, summary))


class MemoryDeliveryStore:
    def __init__(self) -> None:
        self.rows: dict[tuple[UUID, UUID], Delivery] = {}

    async def get(self, tenant_id: UUID, order_id: UUID) -> Delivery | None:
        return self.rows.get((tenant_id, order_id))

    async def save(self, delivery: Delivery) -> None:
        self.rows[(delivery.tenant_id, delivery.order_id)] = delivery


class FakeStock:
    """Stock in memory: each allocation holds what it asks, consume and release settle it."""

    def __init__(self, available: int = 10) -> None:
        self.available = available
        self.kept: list[tuple[UUID, StockHold]] = []
        self.returned: list[tuple[UUID, UUID]] = []

    async def allocate(
        self,
        tenant_id: UUID,
        order_id: UUID,
        order_item_id: UUID,
        item_id: UUID,
        quantity: int,
        *,
        location_id: UUID | None,
        serial: str,
        by: UUID | None,
        by_module: str,
    ) -> builtins.list[StockHold]:
        if quantity > self.available:
            raise ConflictError("not enough available")
        self.available -= quantity
        hold = StockHold(order_item_id, item_id, location_id or item_id, quantity, "held")
        self.kept.append((order_id, hold))
        return [hold]

    async def holds_of(self, order_id: UUID) -> builtins.list[StockHold]:
        return [h for o, h in self.kept if o == order_id]

    async def holds(self, tenant_id: UUID, order_id: UUID) -> builtins.list[StockHold]:
        return await self.holds_of(order_id)

    async def _settle(self, order_id: UUID, status: str, item: UUID | None) -> int:
        units = 0
        for i, (o, h) in enumerate(self.kept):
            if o == order_id and h.status == "held" and (item is None or h.order_item_id == item):
                self.kept[i] = (o, replace(h, status=status))
                units += h.quantity
                if status == "released":
                    self.available += h.quantity
        return units

    async def release(
        self,
        tenant_id: UUID,
        order_id: UUID,
        *,
        order_item_id: UUID | None,
        by: UUID | None,
        by_module: str,
    ) -> int:
        return await self._settle(order_id, "released", order_item_id)

    async def consume(
        self, tenant_id: UUID, order_id: UUID, *, by: UUID | None, by_module: str
    ) -> int:
        return await self._settle(order_id, "consumed", None)

    async def return_units(
        self,
        tenant_id: UUID,
        order_id: UUID,
        units: Sequence[tuple[UUID, UUID]],
        *,
        reason: str,
        by: UUID | None,
        by_module: str,
    ) -> int:
        fresh = [u for u in units if u not in self.returned]
        self.returned += fresh
        self.available += len(fresh)
        return len(fresh)


class MemoryShipmentStore:
    def __init__(self) -> None:
        self.rows: dict[UUID, Shipment] = {}
        self.lines: list[ShipmentMove] = []

    async def add(self, shipment: Shipment) -> None:
        if shipment.status in LIVE and await self.live_for_order(
            shipment.tenant_id, shipment.order_id
        ):
            raise ConflictError("the order already has a shipment on its way")
        self.rows[shipment.id] = shipment

    async def get(self, tenant_id: UUID, shipment_id: UUID) -> Shipment | None:
        found = self.rows.get(shipment_id)
        return found if found and found.tenant_id == tenant_id else None

    async def lock(self, tenant_id: UUID, shipment_id: UUID) -> Shipment | None:
        return await self.get(tenant_id, shipment_id)

    async def save(self, shipment: Shipment) -> None:
        self.rows[shipment.id] = shipment

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[Shipment]:
        return [
            s for s in self.rows.values() if s.tenant_id == tenant_id and s.order_id == order_id
        ]

    async def live_for_order(self, tenant_id: UUID, order_id: UUID) -> Shipment | None:
        return next((s for s in await self.of_order(tenant_id, order_id) if s.status in LIVE), None)

    async def to_track(
        self, tenant_id: UUID, asked_before: datetime, max_failures: int
    ) -> builtins.list[Shipment]:
        return [
            s
            for s in self.rows.values()
            if s.tenant_id == tenant_id
            and s.status in LIVE
            and s.track_failures < max_failures
            and (s.last_tracked_at is None or s.last_tracked_at < asked_before)
        ]

    async def add_move(self, move: ShipmentMove) -> None:
        self.lines.append(move)

    async def moves(self, tenant_id: UUID, shipment_id: UUID) -> builtins.list[ShipmentMove]:
        return [m for m in self.lines if m.shipment_id == shipment_id]


class MemoryFormStore:
    def __init__(self) -> None:
        self.saved: dict[tuple[UUID, str, str], FormTemplate] = {}
        self.forms: dict[UUID, OrderForm] = {}

    async def templates(self, tenant_id: UUID) -> builtins.list[FormTemplate]:
        return [t for (tenant, _t, _k), t in self.saved.items() if tenant == tenant_id]

    async def save_template(self, template: FormTemplate) -> None:
        self.saved[(template.tenant_id, template.order_type, template.kind)] = template

    async def remove_template(self, tenant_id: UUID, order_type: str, kind: str) -> bool:
        return self.saved.pop((tenant_id, order_type, kind), None) is not None

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[OrderForm]:
        return sorted(
            (f for f in self.forms.values() if f.tenant_id == tenant_id and f.order_id == order_id),
            key=lambda f: f.printed_at,
        )

    async def lock(self, tenant_id: UUID, form_id: UUID) -> OrderForm | None:
        found = self.forms.get(form_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def add(self, form: OrderForm) -> None:
        self.forms[form.id] = form

    async def save(self, form: OrderForm) -> None:
        self.forms[form.id] = form


class MemoryTypeSettings:
    def __init__(self, approval: frozenset[str] = frozenset()) -> None:
        self.approval = set(approval)

    async def approval_types(self, tenant_id: UUID) -> frozenset[str]:
        return frozenset(self.approval)

    async def save_approval(
        self, tenant_id: UUID, order_type: str, required: bool, *, by: UUID, at: datetime
    ) -> None:
        if required:
            self.approval.add(order_type)
        else:
            self.approval.discard(order_type)


class MemoryInsuranceStore:
    def __init__(self) -> None:
        self.policies: dict[UUID, builtins.list[OrderPolicy]] = {}
        self.done: builtins.list[Completion] = []

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[OrderPolicy]:
        return sorted(self.policies.get(order_id, []), key=lambda p: p.rank)

    async def replace(
        self, tenant_id: UUID, order_id: UUID, policies: Sequence[OrderPolicy]
    ) -> None:
        self.policies[order_id] = list(policies)

    async def add_completion(self, completion: Completion) -> None:
        self.done.append(completion)

    async def completions(self, tenant_id: UUID, order_id: UUID) -> builtins.list[Completion]:
        return [c for c in reversed(self.done) if c.order_id == order_id]


@dataclass
class FakePolicies:
    """The contact's policies in force, in benefit order, by contact."""

    by_contact: dict[UUID, builtins.list[PolicyOption]] = field(
        default_factory=dict[UUID, builtins.list[PolicyOption]]
    )

    async def options(
        self, tenant_id: UUID, contact_id: UUID, day: date
    ) -> builtins.list[PolicyOption]:
        return list(self.by_contact.get(contact_id, []))


@dataclass
class FakeMembers:
    people: set[UUID] = field(default_factory=set[UUID])

    async def is_member(self, tenant_id: UUID, user_id: UUID) -> bool:
        return user_id in self.people


@dataclass
class FakeFormFacts:
    people: dict[UUID, Person] = field(default_factory=dict[UUID, Person])

    async def person(self, tenant_id: UUID, contact_id: UUID) -> Person | None:
        return self.people.get(contact_id)

    async def organization(self, tenant_id: UUID, branch_id: UUID | None) -> Organization:
        return Organization(name="Example Supply Co", phone="555-0100")


class FakeFormFiles:
    """Documents in memory: id to (kind, title, bytes, active)."""

    def __init__(self) -> None:
        self.kept: dict[UUID, tuple[str, str, bytes, bool]] = {}

    async def keep(
        self, tenant_id: UUID, order_id: UUID, kind: str, title: str, data: bytes, *, by: UUID
    ) -> UUID:
        document_id = UUID(int=len(self.kept) + 9000)
        self.kept[document_id] = (kind, title, data, True)
        return document_id

    async def read(self, tenant_id: UUID, document_id: UUID) -> bytes:
        return self.kept[document_id][2]

    async def retire(self, tenant_id: UUID, document_id: UUID) -> None:
        kind, title, data, _active = self.kept[document_id]
        self.kept[document_id] = (kind, title, data, False)


class TextPrinter:
    """A printer that writes what it was given as text: enough to check what a form shows
    without drawing it."""

    def __init__(self) -> None:
        self.sheets: builtins.list[Sheet] = []

    def pdf(self, sheet: Sheet) -> bytes:
        self.sheets.append(sheet)
        return f"%PDF {sheet.kind} {sheet.order_number} {sheet.wording}".encode()

    def signed(self, printed: bytes, page: SignaturePage) -> bytes:
        return printed + f" signed by {page.signer_name} ({page.printed_sha256})".encode()
