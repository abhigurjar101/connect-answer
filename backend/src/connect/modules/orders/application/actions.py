"""What a person does to whole orders: copy one, split items off into a child order, make
a pickup or exchange order from a completed one, approve or reject one, and move or assign
many at once.

Each new order is made through `OrderService.start_made`, so it has its first history line,
its place in the workflow and its insurance like any order a person adds. A bulk action
runs order by order, each in its own savepoint: an order that is refused is left as it was
and named with the reason, and the others are kept. Nothing here moves a status except
through `OrderService.move`.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID, uuid4

from connect.modules.orders.application.ports import (
    OrderStore,
    PaperworkStore,
    Savepoints,
    Stock,
)
from connect.modules.orders.application.service import OrderService
from connect.modules.orders.domain.actions import (
    Decision,
    PickupKind,
    bulk_ids,
    check_decision,
    child_number,
    clean_reason,
    family_root,
    items_to_pick_up,
    items_to_split,
    made_from_for,
    purpose_for,
)
from connect.modules.orders.domain.orders import (
    STATUS_LABEL,
    Approval,
    Item,
    MedicalLine,
    MedicalPart,
    Order,
    OrderStatus,
    medical_after_items,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.common.time import utcnow


@dataclass(frozen=True, slots=True)
class BulkResult:
    order_id: UUID
    number: str
    done: bool
    message: str = ""
    """Why the order was left as it was."""


class _NoSavepoints:
    """Without a database (tests): nothing to undo, as the memory store writes nothing
    before a refusal."""

    def nested(self) -> _Nothing:
        return _Nothing()


class _Nothing:
    async def __aenter__(self) -> object:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


class OrderActions:
    def __init__(
        self,
        orders: OrderService,
        store: OrderStore,
        *,
        savepoints: Savepoints | None = None,
        stock: Stock | None = None,
        papers: PaperworkStore | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._orders = orders
        self._store = store
        self._savepoints: Savepoints = savepoints or _NoSavepoints()
        # Stock held for an item, kept by `inventory`: an item with stock held does not
        # move to a child order. None: nothing is held.
        self._stock = stock
        # The paperwork of an item stays with its order: such an item is not split off.
        self._papers = papers
        self._now = now
        self._new_id = new_id

    def _copy_items(self, items: Sequence[Item], *, keep_charge: bool = True) -> list[Item]:
        return [
            replace(
                item, id=self._new_id(), charge_cents=item.charge_cents if keep_charge else None
            )
            for item in items
        ]

    @staticmethod
    def _medical_for(source: Order, pairs: Sequence[tuple[Item, Item]]) -> MedicalPart:
        """The diagnoses and notes of the source's items, on the new items. What the module
        that made the source keeps sealed and its papers' contents stay with the source."""
        lines = tuple(
            MedicalLine(
                new.id, source.medical.line(old.id).diagnoses, source.medical.line(old.id).notes
            )
            for old, new in pairs
            if source.medical.line(old.id).diagnoses or source.medical.line(old.id).notes
        )
        return MedicalPart(lines=lines, necessity=source.medical.necessity)

    def _new_order(
        self,
        source: Order,
        *,
        number: str,
        items: Sequence[Item],
        medical: MedicalPart,
        status: OrderStatus,
        by: UUID,
        **changes: object,
    ) -> Order:
        now = self._now()
        made = Order(
            id=self._new_id(),
            tenant_id=source.tenant_id,
            contact_id=source.contact_id,
            number=number,
            status=status,
            created_at=now,
            updated_at=now,
            items=tuple(items),
            order_type=source.order_type,
            branch_id=source.branch_id,
            order_date=source.order_date,
            needed_date=source.needed_date,
            self_pay=source.self_pay,
            prescriber_name=source.prescriber_name,
            prescriber_npi=source.prescriber_npi,
            created_by=by,
            updated_by=by,
            source="person",
            medical=medical,
            assignee_id=source.assignee_id,
            purpose=source.purpose,
        )
        return replace(made, **changes)  # pyright: ignore[reportArgumentType]

    # ---- copy ------------------------------------------------------------------------------

    async def copy(
        self,
        tenant_id: UUID,
        by: UUID,
        order_id: UUID,
        *,
        status: OrderStatus = "open",
        with_items: bool = True,
        reason: str = "",
    ) -> Order:
        """A new order like this one, with the next number, open or on hold: its fields,
        and its items with their diagnoses unless told not to. Stock, paperwork, forms and
        the history stay with the source. A cancelled order can be copied."""
        source = await self._orders.existing(tenant_id, order_id)
        if status not in ("open", "on_hold"):
            raise ValidationError("a copy starts open or on hold")
        note = clean_reason(reason)
        if status == "on_hold" and not note:
            raise ValidationError("say why the copy is on hold")
        items = list(source.items) if with_items else []
        copies = self._copy_items(items)
        made = self._new_order(
            source,
            number=await self._store.next_number(tenant_id),
            items=copies,
            medical=self._medical_for(source, list(zip(items, copies, strict=True))),
            status=status,
            by=by,
            from_order_id=source.id,
            made_from="copy",
            approval=await self._approval(tenant_id, source),
        )
        return await self._orders.start_made(
            made, by=by, reason=note or f"Copied from {source.number}"
        )

    async def _approval(self, tenant_id: UUID, source: Order) -> Approval:
        # Same rule as an order a person adds: pending when its type needs one.
        return await self._orders.approval_for(tenant_id, source.order_type)

    # ---- split -----------------------------------------------------------------------------

    async def split(
        self, tenant_id: UUID, by: UUID, order_id: UUID, item_ids: Sequence[UUID]
    ) -> tuple[Order, Order]:
        """The chosen items leave the order for a new child order, numbered from the first
        order of the family (`ORD-000042-1`). The child keeps the order's fields, status
        and approval; the items take their diagnoses with them. An item with stock held or
        paperwork of its own stays: release or settle it first. Returns the order as it is
        now and the child."""
        found = await self._store.lock(tenant_id, order_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that order is not in your records")
        moving = items_to_split(found, item_ids)
        await self._check_free(found, moving)
        root_id = family_root(found)
        root = found if root_id == found.id else await self._store.lock(tenant_id, root_id)
        if root is None:
            raise NotFoundError("the first order of this family is not in your records")
        count = root.split_count + 1
        now = self._now()
        if root.id == found.id:
            found = replace(found, split_count=count)
        else:
            await self._store.save(replace(root, split_count=count, updated_at=now, updated_by=by))
        moving_ids = {item.id for item in moving}
        staying = tuple(item for item in found.items if item.id not in moving_ids)
        child = self._new_order(
            found,
            number=child_number(root.number, count),
            items=moving,
            medical=MedicalPart(
                lines=tuple(found.medical.line(item.id) for item in moving),
                necessity=found.medical.necessity,
            ),
            status=found.status,
            by=by,
            from_order_id=root.id,
            made_from="split",
            approval=found.approval,
            approval_by=found.approval_by,
            approval_at=found.approval_at,
            approval_note=found.approval_note,
            external_id="",
        )
        kept = replace(
            found,
            items=staying,
            medical=medical_after_items(found.medical, staying),
            updated_at=now,
            updated_by=by,
        )
        await self._store.save(kept)
        made = await self._orders.start_made(child, by=by, reason=f"Split from {found.number}")
        return kept, made

    async def _check_free(self, order: Order, items: Sequence[Item]) -> None:
        ids = {item.id for item in items}
        if self._stock is not None:
            holds = await self._stock.holds(order.tenant_id, order.id)
            held = {h.order_item_id for h in holds if h.status == "held" and h.order_item_id in ids}
            if held:
                codes = ", ".join(i.code for i in items if i.id in held)
                raise ConflictError(f"stock is held for {codes}: release it before splitting")
        if self._papers is not None:
            papers = await self._papers.of_order(order.tenant_id, order.id)
            own = {p.item_id for p in papers if p.item_id in ids}
            if own:
                codes = ", ".join(i.code for i in items if i.id in own)
                raise ConflictError(f"{codes} has paperwork of its own: it stays on this order")

    # ---- pickup and exchange ----------------------------------------------------------------

    async def pickup(
        self,
        tenant_id: UUID,
        by: UUID,
        order_id: UUID,
        kind: PickupKind,
        item_ids: Sequence[UUID] = (),
        reason: str = "",
    ) -> Order:
        """A new open order that picks up the chosen items (all when none is chosen) of a
        completed order, or exchanges them for the same items. A pickup charges nothing;
        an exchange keeps the prices. The new order names the one it came from."""
        source = await self._orders.existing(tenant_id, order_id)
        items = items_to_pick_up(source, item_ids)
        copies = self._copy_items(items, keep_charge=kind == "exchange")
        made = self._new_order(
            source,
            number=await self._store.next_number(tenant_id),
            items=copies,
            medical=self._medical_for(source, list(zip(items, copies, strict=True))),
            status="open",
            by=by,
            purpose=purpose_for(kind),
            from_order_id=source.id,
            made_from=made_from_for(kind),
            needed_date="",
            order_date=self._now().date().isoformat(),
            approval=await self._approval(tenant_id, source),
        )
        word = "Pickup" if kind == "pickup" else "Exchange"
        note = clean_reason(reason)
        return await self._orders.start_made(
            made, by=by, reason=f"{word} of {source.number}" + (f": {note}" if note else "")
        )

    # ---- approval ----------------------------------------------------------------------------

    async def decide(
        self, tenant_id: UUID, by: UUID, order_id: UUID, decision: Decision, note: str
    ) -> Order:
        """An approver approves or rejects an order that waits for it. The person who made
        the order does not approve it themselves."""
        found = await self._store.lock(tenant_id, order_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that order is not in your records")
        cleaned = check_decision(found, decision, note)
        if decision == "approve" and found.created_by == by:
            raise PermissionDeniedError(
                "someone other than the person who made the order approves it"
            )
        now = self._now()
        decided = replace(
            found,
            approval="approved" if decision == "approve" else "rejected",
            approval_by=by,
            approval_at=now,
            approval_note=cleaned,
            updated_at=now,
            updated_by=by,
        )
        await self._store.save(decided)
        return decided

    # ---- bulk ----------------------------------------------------------------------------------

    async def bulk_move(
        self,
        tenant_id: UUID,
        by: UUID,
        order_ids: Sequence[UUID],
        to: OrderStatus,
        reason: str,
    ) -> list[BulkResult]:
        """Move each order, one by one, with the same reason and the same checks as one
        move. An order refused is left as it was, with the reason."""
        results: list[BulkResult] = []
        for order_id in bulk_ids(order_ids):
            found = await self._store.get(tenant_id, order_id)
            if found is None:
                results.append(BulkResult(order_id, "", False, "not in your records"))
                continue
            try:
                async with self._savepoints.nested():
                    await self._orders.move(tenant_id, order_id, to, by=by, reason=reason)
            except (ConflictError, ValidationError, NotFoundError, PermissionDeniedError) as error:
                results.append(BulkResult(order_id, found.number, False, str(error)))
                continue
            results.append(BulkResult(order_id, found.number, True, f"moved to {STATUS_LABEL[to]}"))
        return results

    async def bulk_assign(
        self, tenant_id: UUID, by: UUID, order_ids: Sequence[UUID], assignee_id: UUID | None
    ) -> list[BulkResult]:
        results: list[BulkResult] = []
        for order_id in bulk_ids(order_ids):
            found = await self._store.get(tenant_id, order_id)
            if found is None:
                results.append(BulkResult(order_id, "", False, "not in your records"))
                continue
            try:
                async with self._savepoints.nested():
                    await self._orders.assign(tenant_id, by, order_id, assignee_id)
            except (ConflictError, ValidationError, NotFoundError) as error:
                results.append(BulkResult(order_id, found.number, False, str(error)))
                continue
            results.append(
                BulkResult(
                    order_id, found.number, True, "assigned" if assignee_id else "unassigned"
                )
            )
        return results
