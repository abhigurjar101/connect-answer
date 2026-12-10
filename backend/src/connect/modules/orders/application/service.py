"""The order use cases: keeping a module's orders (Intake's), adding and changing an order
and its items, the medical part, status moves with their history, and the order checks.

Who may do it is decided before the call, by the route's permission or by the calling
module. Every call names the organization, and an order that is not that organization's is
answered as not found. A status is changed only by `move`: the order workflow (the shared
`workflows` runtime, through `StatusFlow`; `MOVES` when none is wired) decides whether the
move may be made and records it, asking back for the `ReopenGuard` before a completed order
is reopened and for the checks the move names (an error blocks it); orders stamps the
status before and the server's time with its own history line. Nothing is deleted.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from uuid import UUID, uuid4

from connect.modules.orders.application.desk_ports import EditLocks, LinePricing
from connect.modules.orders.application.ports import (
    AllowReopen,
    ApprovalSetup,
    Branches,
    CheckRunRecorder,
    CheckSources,
    ListSource,
    Members,
    MoveOrigin,
    NewOrders,
    OrderFilter,
    OrderStore,
    ReopenGuard,
    StatusFlow,
    StatusWatcher,
    Stock,
    TableFlow,
)
from connect.modules.orders.application.type_ports import OrderEvents
from connect.modules.orders.domain.actions import approval_refusal
from connect.modules.orders.domain.checks import (
    ANY_TYPE,
    MEDICAL_ONLY,
    NO_SOURCE,
    REGISTRY,
    SETUP_CHECK,
    SETUP_SOURCE,
    TODAY,
    ChecklistFacts,
    CheckSetting,
    CheckSettings,
    Choice,
    Chosen,
    DiagnosisFacts,
    Facts,
    Outcome,
    Override,
    Result,
    SafetySwitches,
    choose,
    clean_settings,
    evaluate,
    settings_for,
    settings_with_source,
    wanted,
)
from connect.modules.orders.domain.entry import (
    ENTRY_KEYS,
    HISTORY_KEYS,
    HOST_KEYS,
    ContractFacts,
    EarlierOrder,
    EntryFacts,
    EntrySwitches,
    needs_value_approval,
    order_day,
)
from connect.modules.orders.domain.orders import (
    MAX_NECESSITY,
    MAX_NOTES,
    Approval,
    Item,
    MedicalLine,
    MedicalPart,
    Order,
    OrderStatus,
    StatusMove,
    check_items,
    clean_date,
    clean_diagnoses,
    clean_item,
    clean_npi,
    clean_text,
    is_reopen,
    medical_after_items,
)
from connect.modules.reference.domain.icd import off_list
from connect.modules.reference.domain.lists import allows
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow
from connect.platform.messaging.business_events import BusinessEvents, actor_of
from connect.platform.messaging.contracts import CHECK_FAILED, CHECK_OVERRIDDEN, ORDER_MOVED

MAX_PAGE = 200


def _kept_text(value: str | None) -> str | None:
    return None if value is None else clean_text(value, 120)


def _or(value: str | None, kept: str) -> str:
    """A changed value, or what was kept when none was given."""
    return kept if value is None else value


_NO_CONTRACT = ContractFacts()


def _earlier(order: Order) -> EarlierOrder:
    """Another order of the contact, as the history checks read it. A completed order
    counts as delivered on the day it was completed."""
    delivered = (
        order.status_changed_at.date()
        if order.status == "done" and order.status_changed_at is not None
        else None
    )
    return EarlierOrder(
        id=order.id,
        number=order.number,
        status=order.status,
        source=order.source,
        codes=order.codes,
        day=order_day(order),
        delivered_on=delivered,
        deleted=order.deleted_at is not None,
    )


@dataclass(frozen=True, slots=True)
class OrderDraft:
    """What a person gives for an order. The status is never part of it."""

    contact_id: UUID
    order_type: str = ""
    branch_id: UUID | None = None
    order_date: str = ""
    needed_date: str = ""
    self_pay: bool = False
    prescriber_name: str = ""
    prescriber_npi: str = ""
    external_id: str = ""
    # Wave 3 H1 (t_0102). None on a change: kept as it is (a screen that does not show
    # them does not clear them).
    referring_name: str | None = None
    referring_npi: str | None = None
    pcp_name: str | None = None
    pcp_npi: str | None = None


@dataclass(frozen=True, slots=True)
class ItemDraft:
    code: str
    quantity: int = 1
    charge_cents: int | None = None
    authorization_required: bool | None = None
    price_type: str = ""
    modifiers: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class LineDraft:
    item_id: UUID
    diagnoses: tuple[str, ...] = ()
    notes: str = ""


@dataclass(frozen=True, slots=True)
class Moved:
    order: Order
    outcome: Outcome


class _MoveChecks:
    """What orders runs when the workflow asks before a status move: the reopen guard for a
    completed order, then the order checks the move names, at the severity its settings
    choose. The outcome is kept to answer the caller."""

    def __init__(
        self,
        order: Order,
        to: OrderStatus,
        *,
        reopen: ReopenGuard,
        chosen: Callable[[Order, OrderStatus], Awaitable[tuple[CheckSetting, ...]]],
        facts: Callable[[Order, frozenset[str]], Awaitable[Facts]],
        run_checks: bool,
        custom: Callable[[Order, OrderStatus], Awaitable[tuple[Result, ...]]] | None = None,
    ) -> None:
        self._order = order
        self._to: OrderStatus = to
        self._reopen = reopen
        self._chosen = chosen
        self._facts = facts
        self._run_checks = run_checks
        self._custom = custom
        self.outcome = Outcome(())

    async def refusal(self, names: tuple[str, ...]) -> str:
        order = self._order
        if is_reopen(order.status, self._to) and order.status == "done":
            refused = await self._reopen.refuses(order.tenant_id, order)
            if refused:
                return refused
        if not self._run_checks:
            return ""
        named = frozenset(names)
        chosen = tuple(s for s in await self._chosen(order, self._to) if s.key in named)
        self.outcome = evaluate(order, chosen, await self._facts(order, wanted(order, chosen)))
        if self._custom is not None and named and not self.outcome.frozen:
            # The organization's approved custom checks that name this move (wave 2).
            extra = await self._custom(order, self._to)
            if extra:
                self.outcome = Outcome((*self.outcome.results, *extra))
        if self.outcome.blocked:
            missing = "; ".join(f"{r.label} ({r.detail})" for r in self.outcome.errors)
            return f"the order cannot move yet: {missing}"
        return ""


class OrderService:
    def __init__(
        self,
        store: OrderStore,
        lists: ListSource,
        *,
        sources: CheckSources | None = None,
        branches: Branches | None = None,
        reopen: ReopenGuard | None = None,
        flow: StatusFlow | None = None,
        stock: Stock | None = None,
        watchers: Sequence[StatusWatcher] = (),
        approvals: ApprovalSetup | None = None,
        members: Members | None = None,
        new_orders: Sequence[NewOrders] = (),
        locks: EditLocks | None = None,
        pricing: LinePricing | None = None,
        events: OrderEvents | None = None,
        business: BusinessEvents | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
        recorder: CheckRunRecorder | None = None,
    ) -> None:
        self._store = store
        # Keeps a check run of each move with the versions in force (wave 3). None: none.
        self._recorder = recorder
        # Connect Intelligence is told of each status move and of each check that failed
        # on it (ids and codes only), on the tenant's outbox in the same transaction. None:
        # nobody is told.
        self._business = business
        # Told when an order is made, its type changes or its status moves (the tenant's
        # outbox, the type's default lines and messages). None: nobody is told.
        self._events = events
        # Who is editing an order now (the platform's edit locks): a person's change is
        # refused while someone else holds the order. None: no locks.
        self._locks = locks
        # A line added without a charge takes billing's fee schedule price. None: none.
        self._pricing = pricing
        # Which order types need an approval; None: none does.
        self._approvals = approvals
        # Whether an assignee is one of the organization's people; None: nobody can be
        # assigned.
        self._members = members
        # Told of each order a person makes (its insurance takes the contact's policies).
        self._new_orders = tuple(new_orders)
        self._watchers = tuple(watchers)
        self._lists = lists
        self._sources = sources or CheckSources()
        self._branches = branches
        self._reopen = reopen or AllowReopen()
        self._flow: StatusFlow = flow or TableFlow()
        # The stock held for the order's items, kept by `inventory`: given back when
        # the order is cancelled. None holds none.
        self._stock = stock
        self._now = now
        self._new_id = new_id

    # ---- what another module (Intake) uses ---------------------------------------------

    async def record(self, order: Order, *, by_module: str) -> None:
        """Keep an order a module made, with the number it was given, and the first line of
        its history. With the organization's order entry switches on (wave 3 H1), the order
        is validated as a person's is (`intake_validation`, C0206/C0211) and an order at or
        above the approval amount waits for a manager (`value_approval`, C0280)."""
        check_items(order.items)
        if self._sources.entry is not None:
            switches = await self.entry_switches(order.tenant_id)
            if switches.intake_validation and (refused := await self.entry_refusal(order)):
                raise ValidationError(refused)
            order = await self._value_approval(order)
        kept = replace(order, status_changed_at=order.created_at, updated_at=order.created_at)
        await self._store.add(kept)
        await self._store.add_move(
            StatusMove(
                id=self._new_id(),
                tenant_id=order.tenant_id,
                order_id=order.id,
                from_status=None,
                to_status=order.status,
                at=self._now(),
                by_user=order.created_by,
                by_module=by_module,
            )
        )
        await self._flow.start(order.tenant_id, kept, by=order.created_by, by_module=by_module)
        if self._events is not None:
            await self._events.created(kept, by=order.created_by, by_module=by_module)

    async def update(self, order: Order) -> None:
        """A module saves what it changed on its order. The status is kept as it is: a
        module moves it with `move`. Nothing is written when nothing changed."""
        found = await self.existing(order.tenant_id, order.id)
        changed = replace(
            order,
            number=found.number,
            status=found.status,
            status_changed_at=found.status_changed_at,
            created_at=found.created_at,
            created_by=found.created_by,
            source=found.source,
            legacy_id=found.legacy_id,
            updated_at=found.updated_at,
            # What a person keeps on the order, which a module does not change.
            assignee_id=found.assignee_id,
            purpose=found.purpose,
            from_order_id=found.from_order_id,
            made_from=found.made_from,
            split_count=found.split_count,
            approval=found.approval,
            approval_by=found.approval_by,
            approval_at=found.approval_at,
            approval_note=found.approval_note,
            owner_id=found.owner_id,
            warehouse_id=found.warehouse_id,
            deleted_at=found.deleted_at,
            deleted_by=found.deleted_by,
            delete_reason=found.delete_reason,
            referring_name=found.referring_name,
            referring_npi=found.referring_npi,
            pcp_name=found.pcp_name,
            pcp_npi=found.pcp_npi,
            contract_id=found.contract_id,
        )
        check_items(changed.items)
        if changed != found:
            await self._store.save(replace(changed, updated_at=self._now()))

    async def get(self, tenant_id: UUID, order_id: UUID) -> Order | None:
        return await self._store.get(tenant_id, order_id)

    async def get_many(self, tenant_id: UUID, order_ids: Sequence[UUID]) -> list[Order]:
        return await self._store.get_many(tenant_id, list(dict.fromkeys(order_ids)))

    async def of_contact(self, tenant_id: UUID, contact_id: UUID) -> list[Order]:
        return await self._store.of_contact(tenant_id, contact_id)

    async def not_cancelled(self, tenant_id: UUID) -> list[Order]:
        return await self._store.not_cancelled(tenant_id)

    async def next_number(self, tenant_id: UUID) -> str:
        return await self._store.next_number(tenant_id)

    # ---- what a person does -------------------------------------------------------------

    async def existing(self, tenant_id: UUID, order_id: UUID) -> Order:
        found = await self._store.get(tenant_id, order_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that order is not in your records")
        return found

    async def page(
        self,
        tenant_id: UUID,
        where: OrderFilter | None = None,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Order], int]:
        found = where or OrderFilter()
        return await self._store.page(
            tenant_id,
            replace(
                found,
                order_type=found.order_type.strip(),
                number=found.number.strip().upper(),
            ),
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def _checked(self, tenant_id: UUID, draft: OrderDraft) -> OrderDraft:
        order_type = draft.order_type.strip()
        if order_type and not allows(
            await self._lists.current(tenant_id), "order_type", order_type
        ):
            raise ValidationError("choose the order type from the list")
        contacts = self._sources.contacts
        if contacts is not None and await contacts.state(tenant_id, draft.contact_id) is None:
            raise ValidationError("that contact is not in your records")
        if draft.branch_id is not None and (
            self._branches is None or not await self._branches.exists(tenant_id, draft.branch_id)
        ):
            raise ValidationError("that branch is not one of your branches")
        return OrderDraft(
            contact_id=draft.contact_id,
            order_type=order_type,
            branch_id=draft.branch_id,
            order_date=clean_date(draft.order_date, "the order date"),
            needed_date=clean_date(draft.needed_date, "the date needed"),
            self_pay=draft.self_pay,
            prescriber_name=clean_text(draft.prescriber_name, 120),
            prescriber_npi=clean_npi(draft.prescriber_npi),
            external_id=clean_text(draft.external_id, 60),
            referring_name=_kept_text(draft.referring_name),
            referring_npi=None if draft.referring_npi is None else clean_npi(draft.referring_npi),
            pcp_name=_kept_text(draft.pcp_name),
            pcp_npi=None if draft.pcp_npi is None else clean_npi(draft.pcp_npi),
        )

    async def _items(self, tenant_id: UUID, drafts: Sequence[ItemDraft]) -> tuple[ItemDraft, ...]:
        lists = await self._lists.current(tenant_id)
        for draft in drafts:
            if draft.price_type.strip() and not allows(
                lists, "price_type", draft.price_type.strip()
            ):
                raise ValidationError(f"choose rental or purchase for {draft.code} from the list")
        return tuple(drafts)

    def _item(self, item_id: UUID, draft: ItemDraft) -> Item:
        return clean_item(
            item_id,
            code=draft.code,
            quantity=draft.quantity,
            charge_cents=draft.charge_cents,
            authorization_required=draft.authorization_required,
            price_type=draft.price_type,
            modifiers=draft.modifiers,
        )

    async def add(
        self,
        tenant_id: UUID,
        by: UUID,
        draft: OrderDraft,
        items: Sequence[ItemDraft] = (),
        *,
        legacy_id: str | None = None,
    ) -> Order:
        """A person adds an order. It starts open, with the next number. With a
        `legacy_id` the data loader added it: its source says so."""
        cleaned = await self._checked(tenant_id, draft)
        now = self._now()
        order = Order(
            id=self._new_id(),
            tenant_id=tenant_id,
            contact_id=cleaned.contact_id,
            number=await self._store.next_number(tenant_id),
            status="open",
            created_at=now,
            updated_at=now,
            items=check_items(
                [self._item(self._new_id(), d) for d in await self._items(tenant_id, items)]
            ),
            order_type=cleaned.order_type,
            branch_id=cleaned.branch_id,
            order_date=cleaned.order_date,
            needed_date=cleaned.needed_date,
            self_pay=cleaned.self_pay,
            prescriber_name=cleaned.prescriber_name,
            prescriber_npi=cleaned.prescriber_npi,
            external_id=cleaned.external_id,
            created_by=by,
            updated_by=by,
            source="legacy" if legacy_id else "person",
            legacy_id=legacy_id or None,
            approval=await self.approval_for(tenant_id, cleaned.order_type, legacy_id),
            referring_name=cleaned.referring_name or "",
            referring_npi=cleaned.referring_npi or "",
            pcp_name=cleaned.pcp_name or "",
            pcp_npi=cleaned.pcp_npi or "",
        )
        if not legacy_id:
            order = replace(order, items=await self._priced(order, order.items))
            order = await self._value_approval(order)
        return await self.start_made(order, by=by, reason="")

    # ---- wave 3 H1: order entry switches ---------------------------------------------------

    async def entry_switches(self, tenant_id: UUID) -> EntrySwitches:
        """The organization's order entry switches; every one off without a store."""
        store = self._sources.entry
        return await store.switches(tenant_id) if store is not None else EntrySwitches(tenant_id)

    async def _value_approval(self, order: Order) -> Order:
        """With the value approval switch on, an order at or above the amount that needs no
        approval yet waits for a manager's (C0280). Off: the order as it is."""
        if order.approval or self._sources.entry is None:
            return order
        if needs_value_approval(order, await self.entry_switches(order.tenant_id)):
            return replace(order, approval="pending")
        return order

    async def entry_refusal(self, order: Order) -> str:
        """Why an order a module made would be refused as a person's is: its type, its
        branch, or an item's rental or purchase not on the client's lists. Empty: none."""
        lists = await self._lists.current(order.tenant_id)
        if order.order_type and not allows(lists, "order_type", order.order_type):
            return f"the order type {order.order_type} is not on your list"
        if order.branch_id is not None and (
            self._branches is None
            or not await self._branches.exists(order.tenant_id, order.branch_id)
        ):
            return "the branch is not one of your branches"
        for item in order.items:
            if item.price_type and not allows(lists, "price_type", item.price_type):
                return f"the rental or purchase of {item.code} is not on your list"
        return ""

    async def set_contract(
        self, tenant_id: UUID, by: UUID, order_id: UUID, contract_id: UUID | None
    ) -> Order:
        """Link a payer contract to the order (checked by the caller), or unlink it."""
        found = await self._open_for_change(tenant_id, order_id)
        if found.contract_id == contract_id:
            return found
        return await self._save(replace(found, contract_id=contract_id), by)

    async def _priced(self, order: Order, items: Sequence[Item]) -> tuple[Item, ...]:
        """The order's items, with each of `items` that has no charge priced from billing's
        fee schedule when one has a line for it. A price that is not found leaves it
        empty."""
        wanted = [i for i in items if i.charge_cents is None]
        if self._pricing is None or not wanted:
            return order.items
        found = await self._pricing.prices(order, wanted)
        priced: list[Item] = []
        for item in order.items:
            price = found.get(item.id)
            if price is None or price.charge_cents is None or item.charge_cents is not None:
                priced.append(item)
                continue
            auth = item.authorization_required
            if auth is None:
                auth = price.authorization_required
            priced.append(
                replace(item, charge_cents=price.charge_cents, authorization_required=auth)
            )
        return tuple(priced)

    async def start_made(self, order: Order, *, by: UUID, reason: str) -> Order:
        """Keep an order a person made (added, copied, split or picked up): its first
        history line, its place in the workflow, and its insurance from the contact's
        policies. The order's status is open or on hold; `reason` is kept on the line."""
        now = self._now()
        kept = replace(order, status_changed_at=now, created_at=now, updated_at=now)
        await self._store.add(kept)
        await self._store.add_move(
            StatusMove(
                self._new_id(),
                order.tenant_id,
                order.id,
                None,
                order.status,
                now,
                by_user=by,
                reason=reason,
            )
        )
        await self._flow.start(order.tenant_id, kept, by=by, by_module="")
        for told in self._new_orders:
            await told.started(kept, by=by)
        if self._events is not None:
            await self._events.created(kept, by=by, by_module="")
            # Its type's default lines may have been added.
            return await self._store.get(kept.tenant_id, kept.id) or kept
        return kept

    async def approval_for(
        self, tenant_id: UUID, order_type: str, legacy_id: str | None = None
    ) -> Approval:
        """Pending when the order type needs an approval. A loaded order needs none."""
        if legacy_id or self._approvals is None or not order_type:
            return ""
        needs = order_type in await self._approvals.approval_types(tenant_id)
        return "pending" if needs else ""

    async def assign(
        self, tenant_id: UUID, by: UUID, order_id: UUID, assignee_id: UUID | None
    ) -> Order:
        """Choose who works the order, or nobody. Any status: it is not the order's
        content."""
        found = await self._store.lock(tenant_id, order_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that order is not in your records")
        if assignee_id is not None and (
            self._members is None or not await self._members.is_member(tenant_id, assignee_id)
        ):
            raise ValidationError("that person is not one of your organization's people")
        if found.assignee_id == assignee_id:
            return found
        return await self._save(replace(found, assignee_id=assignee_id), by)

    async def _open_for_change(self, tenant_id: UUID, order_id: UUID) -> Order:
        found = await self._store.lock(tenant_id, order_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that order is not in your records")
        if found.closed:
            raise ConflictError("a completed or cancelled order is changed only after reopening")
        return found

    async def refuse_if_locked(self, tenant_id: UUID, order_id: UUID, by: UUID) -> None:
        """A person's change waits while someone else is editing the order."""
        if self._locks is None:
            return
        holder = await self._locks.held_by_other(tenant_id, "order", order_id, by)
        if holder is not None:
            raise ConflictError(
                "someone else is editing this order now; it is read-only until they finish"
            )

    async def _save(self, order: Order, by: UUID) -> Order:
        await self.refuse_if_locked(order.tenant_id, order.id, by)
        saved = replace(order, updated_at=self._now(), updated_by=by)
        await self._store.save(saved)
        return saved

    async def change(self, tenant_id: UUID, by: UUID, order_id: UUID, draft: OrderDraft) -> Order:
        """A person changes the order's own fields. Its items, medical part and status are
        changed on their own routes."""
        found = await self._open_for_change(tenant_id, order_id)
        cleaned = await self._checked(tenant_id, draft)
        approval = found.approval
        if not approval and cleaned.order_type != found.order_type and found.source == "person":
            # A new type that needs an approval puts the order in front of an approver.
            approval = await self.approval_for(tenant_id, cleaned.order_type)
        saved = await self._save(
            replace(
                found,
                contact_id=cleaned.contact_id,
                order_type=cleaned.order_type,
                branch_id=cleaned.branch_id,
                order_date=cleaned.order_date,
                needed_date=cleaned.needed_date,
                self_pay=cleaned.self_pay,
                prescriber_name=cleaned.prescriber_name,
                prescriber_npi=cleaned.prescriber_npi,
                external_id=cleaned.external_id,
                approval=approval,
                referring_name=_or(cleaned.referring_name, found.referring_name),
                referring_npi=_or(cleaned.referring_npi, found.referring_npi),
                pcp_name=_or(cleaned.pcp_name, found.pcp_name),
                pcp_npi=_or(cleaned.pcp_npi, found.pcp_npi),
            ),
            by,
        )
        if saved.contact_id != found.contact_id:
            # The order is someone else's now: it bills their policies.
            for told in self._new_orders:
                await told.started(saved, by=by)
        if self._events is not None and saved.order_type != found.order_type:
            await self._events.type_changed(saved, found.order_type, by=by)
        return saved

    async def add_item(self, tenant_id: UUID, by: UUID, order_id: UUID, draft: ItemDraft) -> Order:
        found = await self._open_for_change(tenant_id, order_id)
        (checked,) = await self._items(tenant_id, [draft])
        added = self._item(self._new_id(), checked)
        items = check_items([*found.items, added])
        items = await self._priced(replace(found, items=items), [added])
        changed = replace(found, items=items)
        if found.source == "person":
            changed = await self._value_approval(changed)
        return await self._save(changed, by)

    async def change_item(
        self, tenant_id: UUID, by: UUID, order_id: UUID, item_id: UUID, draft: ItemDraft
    ) -> Order:
        found = await self._open_for_change(tenant_id, order_id)
        if not any(item.id == item_id for item in found.items):
            raise NotFoundError("that item is not on this order")
        (checked,) = await self._items(tenant_id, [draft])
        items = check_items(
            [self._item(item_id, checked) if i.id == item_id else i for i in found.items]
        )
        changed = replace(found, items=items)
        if found.source == "person":
            changed = await self._value_approval(changed)
        return await self._save(changed, by)

    async def remove_item(self, tenant_id: UUID, by: UUID, order_id: UUID, item_id: UUID) -> Order:
        """The item leaves the order, with its medical line."""
        found = await self._open_for_change(tenant_id, order_id)
        if not any(item.id == item_id for item in found.items):
            raise NotFoundError("that item is not on this order")
        items = tuple(item for item in found.items if item.id != item_id)
        return await self._save(
            replace(found, items=items, medical=medical_after_items(found.medical, items)), by
        )

    # ---- the medical part ----------------------------------------------------------------

    async def _limit_diagnoses(self, order: Order, lines: Sequence[MedicalLine]) -> None:
        """When the order's type limits its diagnoses to a list, a code off the list is
        refused. With the rule "warn" the order check `diagnoses_allowed` names it instead."""
        source = self._sources.diagnoses
        if source is None or not order.order_type:
            return
        rule, allowed = await source.rule(order.tenant_id, order.order_type)
        if rule != "limit" or not allowed:
            return
        off = off_list([code for line in lines for code in line.diagnoses], allowed)
        if off:
            raise ValidationError(
                f"not on this order type's list of diagnoses: {', '.join(dict.fromkeys(off))}"
            )

    async def medical(self, tenant_id: UUID, order_id: UUID) -> Order:
        """The order with its medical part, for a person allowed to see it."""
        return await self.existing(tenant_id, order_id)

    async def put_medical(
        self,
        tenant_id: UUID,
        by: UUID,
        order_id: UUID,
        lines: Sequence[LineDraft],
        necessity: str,
    ) -> Order:
        """Replace the diagnoses and notes of the items and the medical necessity. What the
        module that made the order keeps sealed with it stays as it was."""
        found = await self._open_for_change(tenant_id, order_id)
        by_id = {item.id: item for item in found.items}
        seen: set[UUID] = set()
        kept: list[MedicalLine] = []
        for line in lines:
            item = by_id.get(line.item_id)
            if item is None:
                raise NotFoundError("that item is not on this order")
            if line.item_id in seen:
                raise ValidationError(f"{item.code} is given twice")
            seen.add(line.item_id)
            kept.append(
                MedicalLine(
                    item_id=line.item_id,
                    diagnoses=clean_diagnoses(line.diagnoses, item.code),
                    notes=clean_text(line.notes, MAX_NOTES),
                )
            )
        text = " ".join(necessity.split())
        if len(text) > MAX_NECESSITY:
            raise ValidationError(
                f"the medical necessity can be at most {MAX_NECESSITY} characters"
            )
        order_lines = tuple(line for i in found.items for line in kept if line.item_id == i.id)
        await self._limit_diagnoses(found, kept)
        medical = MedicalPart(
            lines=order_lines,
            necessity=text,
            details=found.medical.details,
            papers=found.medical.papers,
        )
        return await self._save(replace(found, medical=medical), by)

    # ---- status moves --------------------------------------------------------------------

    async def move(
        self,
        tenant_id: UUID,
        order_id: UUID,
        to: OrderStatus,
        *,
        by: UUID | None = None,
        by_module: str = "",
        reason: str = "",
        run_checks: bool = True,
        origin: MoveOrigin | None = None,
        expected: OrderStatus | None = None,
    ) -> Moved:
        """The one place an order's status changes. The order workflow decides whether the
        move may be made (allowed, by whom, not frozen, the reason) and records it; the
        checks the move names, chosen for the order's type and the new status, run first and
        an error blocks it; a completed order is reopened only when nothing downstream
        refuses. `expected` refuses the move when the order left that status meanwhile (a
        timer's move)."""
        found = await self._store.lock(tenant_id, order_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that order is not in your records")
        if expected is not None and found.status != expected:
            raise ConflictError("the order moved meanwhile")
        if to == "done" and (refused := approval_refusal(found)):
            raise ConflictError(refused)
        checks = _MoveChecks(
            found,
            to,
            reopen=self._reopen,
            chosen=self._chosen,
            facts=self._facts,
            run_checks=run_checks,
            custom=self._custom_results if self._sources.custom is not None else None,
        )
        cleaned = await self._flow.move(
            tenant_id,
            found,
            to,
            by=by,
            by_module=by_module,
            origin=origin or ("person" if by is not None and not by_module else "employee"),
            reason=reason,
            checks=checks,
        )
        outcome = checks.outcome
        now = self._now()
        moved = replace(found, status=to, status_changed_at=now, updated_at=now)
        if by is not None:
            moved = replace(moved, updated_by=by)
        await self._store.save(moved)
        await self._store.add_move(
            StatusMove(
                id=self._new_id(),
                tenant_id=tenant_id,
                order_id=order_id,
                from_status=found.status,
                to_status=to,
                at=now,
                by_user=by,
                by_module=by_module,
                reason=cleaned,
            )
        )
        if to == "cancelled" and self._stock is not None:
            await self._stock.release(
                tenant_id, order_id, order_item_id=None, by=by, by_module=by_module or "orders"
            )
        for watcher in self._watchers:
            await watcher.order_moved(moved, found.status, to)
        if self._recorder is not None:
            await self._recorder.moved(moved, found.status, outcome, by=by)
        if self._events is not None:
            await self._events.status_changed(moved, found.status, to, by=by, by_module=by_module)
        self._tell_moved(
            moved,
            found.status,
            outcome,
            by=by,
            by_module=by_module,
            payer=await self._payer_of_failed(moved, outcome),
        )
        return Moved(moved, outcome)

    async def _payer_of_failed(self, order: Order, outcome: Outcome) -> str:
        """The primary payer's id, only to name it on a failed check's event (qualification
        intelligence); empty when nothing failed, the order is self-pay or none is wired."""
        coverage = self._sources.coverage
        if (
            self._business is None
            or coverage is None
            or order.self_pay
            or not any(r.state == "failed" for r in outcome.results)
        ):
            return ""
        try:
            return await coverage.primary_payer(
                order.tenant_id, order.contact_id, self._now().date()
            )
        except Exception:
            return ""

    def _tell_moved(
        self,
        order: Order,
        from_status: OrderStatus,
        outcome: Outcome,
        *,
        by: UUID | None,
        by_module: str,
        payer: str = "",
    ) -> None:
        """The move, and each check that failed on it without blocking it, and when a person
        made the move, that they moved on past it (a move an error blocks is not made, so
        nothing of it is kept)."""
        if self._business is None:
            return
        kind, ref = actor_of(by, by_module)
        self._business.emit(
            order.tenant_id,
            ORDER_MOVED,
            record_type="order",
            record_id=order.id,
            actor_kind=kind,
            actor_ref=ref,
            subject=f"order_type:{order.order_type}" if order.order_type else "",
            code=order.status,
            outcome="moved",
            attributes={
                "from_status": from_status,
                "to_status": order.status,
                "checks_run": len(outcome.results),
                "checks_failed": [r.key for r in outcome.results if r.state == "failed"],
            },
        )
        for result in outcome.results:
            if result.state != "failed":
                continue
            self._business.emit(
                order.tenant_id,
                CHECK_FAILED,
                record_type="order",
                record_id=order.id,
                actor_kind=kind,
                actor_ref=ref,
                subject=f"order_type:{order.order_type}" if order.order_type else "",
                code=result.key,
                outcome=result.severity,
                attributes={"to_status": order.status, **({"payer": payer} if payer else {})},
            )
            if kind == "person":
                # A person was told the check failed and moved the order on anyway.
                self._business.emit(
                    order.tenant_id,
                    CHECK_OVERRIDDEN,
                    record_type="order",
                    record_id=order.id,
                    actor_kind=kind,
                    actor_ref=ref,
                    subject=f"order_type:{order.order_type}" if order.order_type else "",
                    code=result.key,
                    outcome=result.severity,
                    attributes={"to_status": order.status, **({"payer": payer} if payer else {})},
                )

    async def history(self, tenant_id: UUID, order_id: UUID) -> list[StatusMove]:
        found = await self.existing(tenant_id, order_id)
        return await self._store.moves(tenant_id, found.id)

    # ---- checks --------------------------------------------------------------------------

    async def _chosen(self, order: Order, status: OrderStatus) -> tuple[CheckSetting, ...]:
        """The checks for the order moving to `status`: its primary payer's own, when a
        current rule set of that payer names the status, else its type's settings, else
        those for every type. A self-pay order has no payer. With the organization's safety
        switches on, a payer's list adds to the type's and mandatory checks are locked
        (`choose`)."""
        if (
            self._sources.safety is None
            and self._sources.studio is None
            and self._sources.setup is None
        ):
            # Today's behavior, read exactly as before the switches existed.
            sources = self._sources
            if not order.self_pay and sources.payer_checks is not None and sources.coverage:
                day = self._now().date()
                payer = await sources.coverage.primary_payer(order.tenant_id, order.contact_id, day)
                if payer:
                    own = await sources.payer_checks.checks(
                        order.tenant_id, payer, order.order_type, status, day
                    )
                    if own is not None:
                        return tuple(s for s in own if s.key not in MEDICAL_ONLY)
            kept = settings_for(order, status, await self._store.check_settings(order.tenant_id))
            return tuple(s for s in kept if s.key not in MEDICAL_ONLY)
        return (await self.explain_choice(order, status)).settings

    async def _hidden(self, tenant_id: UUID) -> frozenset[str]:
        """The checks for medical organizations only, outside healthcare (or with no
        Healthcare Core wired): never run, never shown."""
        setup = self._sources.setup
        if setup is None or not await setup.medical(tenant_id):
            return MEDICAL_ONLY
        return frozenset()

    async def _custom_results(self, order: Order, status: OrderStatus | None) -> tuple[Result, ...]:
        custom = self._sources.custom
        return await custom.results(order, status) if custom is not None else ()

    async def explain_choice(self, order: Order, status: OrderStatus) -> Choice:
        """The checks for the order moving to `status`, each with where it came from and
        what it replaced: what runs, and what the effective configuration shows."""
        sources = self._sources
        day = self._now().date()
        type_settings, type_source = settings_with_source(
            order, status, await self._store.check_settings(order.tenant_id)
        )
        payer_settings: tuple[CheckSetting, ...] | None = None
        if not order.self_pay and sources.payer_checks is not None and sources.coverage:
            payer = await sources.coverage.primary_payer(order.tenant_id, order.contact_id, day)
            if payer:
                payer_settings = await sources.payer_checks.checks(
                    order.tenant_id, payer, order.order_type, status, day
                )
        switches = (
            await sources.safety.switches(order.tenant_id) if sources.safety is not None else TODAY
        )
        extras = (
            await sources.studio.extra(order.tenant_id, order, status, day)
            if sources.studio is not None
            else ()
        )
        choice = choose(type_settings, type_source, payer_settings, status, switches, extras)
        hidden = await self._hidden(order.tenant_id)
        chosen = [c for c in choice.chosen if c.setting.key not in hidden]
        if SETUP_CHECK not in hidden and sources.setup is not None:
            default = await sources.setup.default(order.tenant_id)
            if default is not None and all(c.setting.key != SETUP_CHECK for c in chosen):
                chosen.append(
                    Chosen(
                        CheckSetting(SETUP_CHECK, default),
                        SETUP_SOURCE,
                        (Override(NO_SOURCE, "off"),),
                    )
                )
        return Choice(
            tuple(chosen), tuple(d for d in choice.dropped if d.setting.key not in hidden)
        )

    async def preview_choice(
        self,
        tenant_id: UUID,
        *,
        order_type: str,
        payer_id: str,
        codes: Sequence[str],
        status: OrderStatus = "done",
    ) -> Choice:
        """For the "what applies" preview (wave 3): the checks an order of this type, payer
        and item codes would run on moving to `status`, before any order exists. Reads only;
        the order is not kept."""
        sources = self._sources
        now = self._now()
        day = now.date()
        draft = Order(
            id=UUID(int=0),
            tenant_id=tenant_id,
            contact_id=UUID(int=0),
            number="",
            status="open",
            created_at=now,
            updated_at=now,
            items=tuple(Item(id=UUID(int=i + 1), code=c) for i, c in enumerate(codes)),
            order_type=order_type,
            self_pay=not payer_id,
        )
        type_settings, type_source = settings_with_source(
            draft, status, await self._store.check_settings(tenant_id)
        )
        payer_settings: tuple[CheckSetting, ...] | None = None
        if payer_id and sources.payer_checks is not None:
            payer_settings = await sources.payer_checks.checks(
                tenant_id, payer_id, order_type, status, day
            )
        switches = await sources.safety.switches(tenant_id) if sources.safety is not None else TODAY
        extras = (
            await sources.studio.extra(tenant_id, draft, status, day)
            if sources.studio is not None
            else ()
        )
        choice = choose(type_settings, type_source, payer_settings, status, switches, extras)
        hidden = await self._hidden(tenant_id)
        return Choice(
            tuple(c for c in choice.chosen if c.setting.key not in hidden),
            tuple(d for d in choice.dropped if d.setting.key not in hidden),
        )

    async def newly_blocking(
        self, order: Order, before: SafetySwitches, after: SafetySwitches
    ) -> tuple[str, ...]:
        """For the preview of a safety switch: the checks that would block the order's
        completion with `after` and do not with `before`. Reads only; nothing is moved."""
        if order.status in ("done", "cancelled"):
            return ()
        sources = self._sources
        day = self._now().date()
        type_settings, type_source = settings_with_source(
            order, "done", await self._store.check_settings(order.tenant_id)
        )
        payer_settings: tuple[CheckSetting, ...] | None = None
        if not order.self_pay and sources.payer_checks is not None and sources.coverage:
            payer = await sources.coverage.primary_payer(order.tenant_id, order.contact_id, day)
            if payer:
                payer_settings = await sources.payer_checks.checks(
                    order.tenant_id, payer, order.order_type, "done", day
                )
        extras = (
            await sources.studio.extra(order.tenant_id, order, "done", day)
            if sources.studio is not None
            else ()
        )
        old = choose(type_settings, type_source, payer_settings, "done", before, extras)
        new = choose(type_settings, type_source, payer_settings, "done", after, extras)
        old_errors = {s.key for s in old.settings if s.severity == "error"}
        added = tuple(s for s in new.settings if s.severity == "error" and s.key not in old_errors)
        if not added:
            return ()
        facts = await self._facts(order, wanted(order, added))
        return tuple(r.key for r in evaluate(order, added, facts).errors)

    async def explain_checks(
        self, tenant_id: UUID, order_id: UUID, *, status: OrderStatus | None = None
    ) -> Choice:
        """For the effective configuration: the checks of the order's next move (to done
        unless named), with their sources."""
        found = await self.existing(tenant_id, order_id)
        target: OrderStatus = status or ("done" if found.status != "done" else found.status)
        return await self.explain_choice(found, target)

    async def _facts(self, order: Order, keys: frozenset[str]) -> Facts:
        """What the checks in `keys` read, and nothing more."""
        day = self._now().date()
        sources = self._sources
        facts = Facts()
        if keys & {"contact_present", "contact_complete"} and sources.contacts is not None:
            facts = replace(
                facts,
                contact=await sources.contacts.state(order.tenant_id, order.contact_id),
                contact_asked=True,
            )
        if "policy_present" in keys and sources.coverage is not None:
            facts = replace(
                facts,
                has_policy=await sources.coverage.has_policy(
                    order.tenant_id, order.contact_id, day
                ),
            )
        if "authorization_dates" in keys and sources.coverage is not None:
            setup = order.needed_date or order.order_date
            facts = replace(
                facts,
                setup_authorized=await sources.coverage.setup_authorized(
                    order.tenant_id, order.id, date.fromisoformat(setup) if setup else day
                ),
            )
        if "authorization_present" in keys and sources.coverage is not None:
            facts = replace(
                facts,
                has_authorization=await sources.coverage.has_authorization(
                    order.tenant_id, order.id, day
                ),
            )
        if "documents_present" in keys and sources.documents is not None:
            facts = replace(
                facts, document_kinds=await sources.documents.kinds(order.tenant_id, order.id)
            )
        if "paperwork_valid" in keys and sources.paperwork is not None:
            facts = replace(facts, paperwork_missing=await sources.paperwork.missing(order, day))
        if "paperwork_expiring" in keys and sources.paperwork is not None:
            facts = replace(facts, paperwork_expiring=await sources.paperwork.expiring(order, day))
        if "delivery_scheduled" in keys and sources.schedule is not None:
            facts = replace(
                facts,
                delivery_booked=await sources.schedule.delivery_booked(order.tenant_id, order.id),
            )
        if "order_forms_present" in keys and sources.forms is not None:
            facts = replace(facts, forms_missing=await sources.forms.missing(order))
        if "appointment_present" in keys and sources.schedule is not None:
            facts = replace(
                facts,
                appointment_booked=await sources.schedule.appointment_booked(
                    order.tenant_id, order.id
                ),
            )
        if "prescriber_pecos" in keys and sources.enrollment is not None and order.prescriber_npi:
            facts = replace(
                facts, prescriber_enrolled=await sources.enrollment.enrolled(order.prescriber_npi)
            )
        if "recalls_clear" in keys and sources.recalls is not None:
            facts = replace(facts, recalls=await sources.recalls.recalled(order))
        if (
            keys & {"home_safety_checked", "setup_completed", "education_given"}
            and sources.checklist is not None
        ):
            kept = await sources.checklist.get(order.tenant_id, order.id)
            facts = replace(
                facts,
                checklist=ChecklistFacts(
                    home_safety_checked=kept.home_safety_checked,
                    setup_completed=kept.setup_completed,
                    education_given=kept.education_given,
                )
                if kept is not None
                else ChecklistFacts(),
            )
        if SETUP_CHECK in keys and sources.setup is not None:
            facts = replace(facts, setup_missing=await sources.setup.missing(order))
        found = sources.fulfilment
        if found is not None:
            if "stock_held" in keys:
                facts = replace(facts, stock_unheld=await found.stock_unheld(order))
            if "equipment_matches" in keys:
                facts = replace(facts, equipment_mismatch=await found.equipment_mismatch(order))
            if "address_complete" in keys:
                facts = replace(facts, address_gaps=await found.address_gaps(order))
            if "address_deliverable" in keys:
                facts = replace(facts, postal_gaps=await found.postal_gaps(order))
            if "appointment_confirmed" in keys:
                facts = replace(
                    facts, appointment_confirmed=await found.appointment_confirmed(order)
                )
            if "delivery_proof_present" in keys:
                facts = replace(facts, delivery_proof=await found.delivery_proof(order))
            if "continued_use_documented" in keys:
                facts = replace(
                    facts,
                    continued_use_received=await found.continued_use_received(order),
                    today=day,
                )
        if "diagnoses_allowed" in keys and sources.diagnoses is not None:
            rule, allowed = await sources.diagnoses.rule(order.tenant_id, order.order_type)
            listed = rule != "any" and bool(allowed)
            facts = replace(
                facts,
                diagnoses_allowed=DiagnosisFacts(
                    off_list=off_list(list(order.medical.diagnoses), allowed) if listed else (),
                    has_list=listed,
                ),
            )
        if keys & ENTRY_KEYS:
            facts = replace(facts, entry=await self._entry_facts(order, keys & ENTRY_KEYS, day))
        return facts

    async def _entry_facts(self, order: Order, keys: frozenset[str], day: date) -> EntryFacts:
        """What the order entry checks in `keys` read (wave 3 H1), and nothing more: the
        contact's other orders, the client's lists and branches, the order's clinical
        reviews, disclosures and switches (orders' own), the rest through the host."""
        sources = self._sources
        host = sources.entry_host
        entry = (
            await host.gather(order, keys & HOST_KEYS, day)
            if host is not None and keys & HOST_KEYS
            else EntryFacts()
        )
        entry = replace(entry, today=day)
        if keys & HISTORY_KEYS:
            others = await self._store.of_contact(order.tenant_id, order.contact_id)
            entry = replace(entry, earlier=tuple(_earlier(o) for o in others if o.id != order.id))
        if "order_type_known" in keys and order.order_type:
            entry = replace(
                entry,
                type_known=allows(
                    await self._lists.current(order.tenant_id), "order_type", order.order_type
                ),
            )
        if "branch_known" in keys and order.branch_id is not None and self._branches is not None:
            entry = replace(
                entry,
                branch_known=await self._branches.exists(order.tenant_id, order.branch_id),
            )
        store = sources.entry
        if keys & {"second_clinical_review", "disclosures_given"} and store is not None:
            entry = replace(
                entry,
                attestations=tuple(await store.attestations(order.tenant_id, order.id)),
            )
        if "value_approved" in keys and store is not None:
            entry = replace(entry, switches=await store.switches(order.tenant_id))
        if "auth_documents_present" in keys and sources.documents is not None:
            entry = replace(
                entry,
                document_kinds=await sources.documents.kinds(order.tenant_id, order.id),
            )
        if "contract_linked" in keys and order.contract_id is not None:
            # A contract already linked passes whatever the host says.
            entry = replace(entry, contract=replace(entry.contract or _NO_CONTRACT, linked=True))
        return entry

    async def run_checks(
        self, tenant_id: UUID, order_id: UUID, *, status: OrderStatus | None = None
    ) -> Outcome:
        """Every check, at the severity chosen for the order's type and this status (its next
        status when none is named, else its own), as information when none is chosen."""
        found = await self.existing(tenant_id, order_id)
        target: OrderStatus = status or ("done" if found.status != "done" else found.status)
        chosen = await self._chosen(found, target)
        hidden = await self._hidden(tenant_id)
        every = tuple(CheckSetting(c.key, "information") for c in REGISTRY if c.key not in hidden)
        merged = {s.key: s for s in every} | {s.key: s for s in chosen if s.key not in hidden}
        facts = await self._facts(found, wanted(found, tuple(merged.values())))
        outcome = evaluate(found, tuple(merged.values()), facts, every_check=True, hidden=hidden)
        if outcome.frozen or self._sources.custom is None:
            return outcome
        # Every approved custom check that applies, whatever move it names (wave 2).
        extra = await self._custom_results(found, None)
        return Outcome((*outcome.results, *extra)) if extra else outcome

    async def order_type_known(self, tenant_id: UUID, code: str) -> bool:
        """The code is one of the client's order types."""
        return allows(await self._lists.current(tenant_id), "order_type", code)

    async def check_settings(self, tenant_id: UUID) -> list[CheckSettings]:
        return await self._store.check_settings(tenant_id)

    async def save_check_settings(
        self,
        tenant_id: UUID,
        by: UUID,
        order_type: str,
        status: OrderStatus,
        rows: Sequence[tuple[str, str, Sequence[str]]],
    ) -> CheckSettings:
        """Choose the checks for an order type (or for every type, with an empty type) when
        its orders move to `status`. An empty list switches them all off."""
        code = order_type.strip()
        if code != ANY_TYPE and not allows(
            await self._lists.current(tenant_id), "order_type", code
        ):
            raise ValidationError("choose the order type from the list")
        checks = clean_settings(rows)
        settings = CheckSettings(
            tenant_id=tenant_id,
            order_type=code,
            status=status,
            checks=checks,
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save_check_settings(settings)
        return settings
