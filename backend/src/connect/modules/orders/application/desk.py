"""The order desk (t_0079): what a person uses around an order besides its own fields.

Buckets of orders with counts, the duplicate warning, the owner and the warehouse, bulk
field changes, the soft delete of a draft, the field-level change history, the call timer,
confirmations to the contact, the order's notes with the rules per type, custom fields,
the delivery address chosen from the contact's addresses, the patient responsibility
estimate, the AI summary, and the desk settings. It is also told of every status move:
completing an order starts its claim in billing and writes a system note; cancelling one
writes a system note.

Each call names the organization; an order of another is not found. A person's change is
refused while someone else holds the order's edit lock. Nothing here sends a claim, acts
on the AI summary, or removes an order.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID, uuid4

from connect.modules.orders.application.actions import BulkResult
from connect.modules.orders.application.desk_ports import (
    AddressOption,
    ClaimStarter,
    Confirmations,
    ContactAddresses,
    DeliveryChoice,
    DeskStore,
    LinePricing,
    OrderNote,
    OrderNotes,
    OrderSummarizer,
    ShareEstimates,
    ShareView,
    SummaryFacts,
    Warehouses,
)
from connect.modules.orders.application.grid import OrderGridFacts, grid_facts
from connect.modules.orders.application.ports import (
    Branches,
    Members,
    OrderFilter,
    OrderStore,
    Savepoints,
)
from connect.modules.orders.application.service import OrderService
from connect.modules.orders.domain.actions import bulk_ids
from connect.modules.orders.domain.desk import (
    MAX_BUCKETS,
    MAX_FIELDS,
    Bucket,
    BucketFilter,
    BulkFields,
    Call,
    Confirmation,
    CustomField,
    DeskSettings,
    DraftFacts,
    FieldChange,
    NoteRule,
    check_note,
    clean_bucket_name,
    clean_choices,
    clean_delete_reason,
    clean_key,
    clean_note_rules,
    clean_value,
    delete_refusal,
    direction_of,
    duplicates,
    kind_of,
    missing_required,
    rules_for,
    stopped,
)
from connect.modules.orders.domain.details import (
    OrderDetails,
    changed_labels,
    merge_details,
)
from connect.modules.orders.domain.grid import GridFacts
from connect.modules.orders.domain.orders import (
    STATUS_LABEL,
    Order,
    OrderStatus,
    clean_date,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.time import utcnow

MAX_PAGE = 200
CANCELLED_NOTE = "ORN0004"
"""The note type of the starting `note_type` list for an order cancelled."""
SYSTEM_NOTE = "GEN"


class DraftCheck:
    """What a delete asks besides the order: documents, paperwork, forms, stock, claims.
    The host answers from those modules; without one, an order counts as having none."""

    async def facts(self, order: Order) -> DraftFacts:
        return DraftFacts()


class _NoSavepoints:
    def nested(self) -> _Nothing:
        return _Nothing()


class _Nothing:
    async def __aenter__(self) -> object:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


@dataclass(frozen=True, slots=True)
class CountedBucket:
    bucket: Bucket
    count: int


@dataclass(frozen=True, slots=True)
class CallLog:
    calls: list[Call]
    total_seconds: int
    running: Call | None
    """The person's own call still running on any order, if one is."""


@dataclass(frozen=True, slots=True)
class CustomFieldValues:
    fields: list[CustomField]
    values: dict[str, str]
    missing: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DeliveryAddress:
    options: list[AddressOption]
    chosen: DeliveryChoice | None


@dataclass(frozen=True, slots=True)
class NotesView:
    open: list[OrderNote]
    closed: list[OrderNote]
    rules: tuple[NoteRule, ...]


class OrderDeskService:
    def __init__(
        self,
        store: DeskStore,
        orders: OrderService,
        order_store: OrderStore,
        *,
        members: Members | None = None,
        branches: Branches | None = None,
        warehouses: Warehouses | None = None,
        notes: OrderNotes | None = None,
        confirmations: Confirmations | None = None,
        addresses: ContactAddresses | None = None,
        estimates: ShareEstimates | None = None,
        summarizer: OrderSummarizer | None = None,
        drafts: DraftCheck | None = None,
        savepoints: Savepoints | None = None,
        pricing: LinePricing | None = None,
        grid: OrderGridFacts | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._pricing = pricing
        # The order grid's extra columns (insurance, referral source, last comment).
        self._grid = grid
        self._orders = orders
        self._order_store = order_store
        self._members = members
        self._branches = branches
        self._warehouses = warehouses
        self._notes = notes
        self._confirmations = confirmations
        self._addresses = addresses
        self._estimates = estimates
        self._summarizer = summarizer
        self._drafts = drafts or DraftCheck()
        self._savepoints: Savepoints = savepoints or _NoSavepoints()
        self._now = now
        self._new_id = new_id

    async def _order(self, tenant_id: UUID, order_id: UUID) -> Order:
        return await self._orders.existing(tenant_id, order_id)

    async def grid_facts(self, tenant_id: UUID, order_ids: Sequence[UUID]) -> list[GridFacts]:
        """The bucket grid's extra columns for a page of orders, one row per order."""
        return await grid_facts(self._grid, tenant_id, order_ids)

    async def _locked(self, tenant_id: UUID, order_id: UUID, by: UUID) -> Order:
        found = await self._order_store.lock(tenant_id, order_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that order is not in your records")
        await self._orders.refuse_if_locked(tenant_id, order_id, by)
        return found

    async def _save(self, order: Order, by: UUID) -> Order:
        saved = replace(order, updated_at=self._now(), updated_by=by)
        await self._order_store.save(saved)
        return saved

    # ---- buckets -------------------------------------------------------------------------

    @staticmethod
    def filter_of(where: BucketFilter) -> OrderFilter:
        return OrderFilter(
            branch_id=where.branch_id,
            assignee_id=where.assignee_id,
            unassigned=where.unassigned,
            approval=where.approval,
            purpose=where.purpose,
            owner_id=where.owner_id,
            warehouse_id=where.warehouse_id,
            statuses=where.statuses,
            order_types=where.order_types,
        )

    async def buckets(self, tenant_id: UUID) -> list[CountedBucket]:
        """Every bucket with how many orders are in it now."""
        found: list[CountedBucket] = []
        for bucket in await self._store.buckets(tenant_id):
            _rows, total = await self._orders.page(
                tenant_id, self.filter_of(bucket.filters), limit=1
            )
            found.append(CountedBucket(bucket, total))
        return found

    async def bucket(self, tenant_id: UUID, bucket_id: UUID) -> Bucket:
        found = await self._store.bucket(tenant_id, bucket_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that bucket is not one of yours")
        return found

    async def bucket_orders(
        self, tenant_id: UUID, bucket_id: UUID, *, limit: int = 50, offset: int = 0
    ) -> tuple[Bucket, list[Order], int]:
        bucket = await self.bucket(tenant_id, bucket_id)
        rows, total = await self._orders.page(
            tenant_id, self.filter_of(bucket.filters), limit=limit, offset=offset
        )
        return bucket, rows, total

    async def save_bucket(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        name: str,
        filters: BucketFilter,
        position: int | None = None,
        bucket_id: UUID | None = None,
    ) -> Bucket:
        cleaned = clean_bucket_name(name)
        existing = await self._store.buckets(tenant_id)
        if any(b.name.lower() == cleaned.lower() and b.id != bucket_id for b in existing):
            raise ConflictError(f"a bucket is already called {cleaned}")
        for value in (filters.assignee_id, filters.owner_id):
            if value is not None and (
                self._members is None or not await self._members.is_member(tenant_id, value)
            ):
                raise ValidationError("that person is not one of your organization's people")
        if filters.branch_id is not None and (
            self._branches is None or not await self._branches.exists(tenant_id, filters.branch_id)
        ):
            raise ValidationError("that branch is not one of your branches")
        now = self._now()
        if bucket_id is None:
            if len(existing) >= MAX_BUCKETS:
                raise ConflictError(f"an organization keeps at most {MAX_BUCKETS} buckets")
            made = Bucket(
                id=self._new_id(),
                tenant_id=tenant_id,
                name=cleaned,
                filters=filters,
                position=position if position is not None else len(existing),
                created_at=now,
                updated_at=now,
                created_by=by,
                updated_by=by,
            )
        else:
            found = await self.bucket(tenant_id, bucket_id)
            made = replace(
                found,
                name=cleaned,
                filters=filters,
                position=found.position if position is None else position,
                updated_at=now,
                updated_by=by,
            )
        await self._store.save_bucket(made)
        return made

    async def remove_bucket(self, tenant_id: UUID, bucket_id: UUID) -> None:
        """A bucket is a saved filter: removing it changes no order."""
        await self.bucket(tenant_id, bucket_id)
        await self._store.remove_bucket(tenant_id, bucket_id)

    # ---- duplicates ----------------------------------------------------------------------

    async def duplicates(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        order_type: str,
        *,
        leave_out: UUID | None = None,
    ) -> list[Order]:
        """The contact's open or on-hold orders of the same type: a person confirms before
        another is made."""
        return duplicates(
            order_type.strip(),
            await self._orders.of_contact(tenant_id, contact_id),
            leave_out=leave_out,
        )

    # ---- owner, warehouse, bulk ----------------------------------------------------------

    async def _member(self, tenant_id: UUID, user_id: UUID | None) -> None:
        if user_id is not None and (
            self._members is None or not await self._members.is_member(tenant_id, user_id)
        ):
            raise ValidationError("that person is not one of your organization's people")

    async def _warehouse(self, tenant_id: UUID, location_id: UUID | None) -> None:
        if location_id is not None and (
            self._warehouses is None or not await self._warehouses.exists(tenant_id, location_id)
        ):
            raise ValidationError("that warehouse is not one of your stock locations")

    async def set_owner(
        self, tenant_id: UUID, by: UUID, order_id: UUID, owner_id: UUID | None
    ) -> Order:
        """Who answers for the order, or nobody. Any status: it is not the order's content."""
        found = await self._locked(tenant_id, order_id, by)
        await self._member(tenant_id, owner_id)
        if found.owner_id == owner_id:
            return found
        return await self._save(replace(found, owner_id=owner_id), by)

    async def set_warehouse(
        self, tenant_id: UUID, by: UUID, order_id: UUID, warehouse_id: UUID | None
    ) -> Order:
        """The stock location that fills the order. Not on a completed or cancelled order."""
        found = await self._locked(tenant_id, order_id, by)
        if found.closed:
            raise ConflictError("a completed or cancelled order is changed only after reopening")
        await self._warehouse(tenant_id, warehouse_id)
        if found.warehouse_id == warehouse_id:
            return found
        return await self._save(replace(found, warehouse_id=warehouse_id), by)

    async def bulk_fields(
        self, tenant_id: UUID, by: UUID, order_ids: Sequence[UUID], change: BulkFields
    ) -> list[BulkResult]:
        """The same fields set on many orders, each in its own savepoint. An order that is
        refused is named with the reason and left as it was."""
        chosen = change.chosen()
        if not chosen:
            raise ValidationError("choose at least one field to change")
        await self._member(tenant_id, change.assignee_id if "assignee_id" in chosen else None)
        await self._member(tenant_id, change.owner_id if "owner_id" in chosen else None)
        await self._warehouse(tenant_id, change.warehouse_id if "warehouse_id" in chosen else None)
        if (
            "branch_id" in chosen
            and change.branch_id is not None
            and (
                self._branches is None
                or not await self._branches.exists(tenant_id, change.branch_id)
            )
        ):
            raise ValidationError("that branch is not one of your branches")
        needed = clean_date(change.needed_date, "the date needed")
        content = chosen & {"branch_id", "needed_date", "warehouse_id"}
        results: list[BulkResult] = []
        for order_id in bulk_ids(order_ids):
            found = await self._order_store.get(tenant_id, order_id)
            if found is None or found.tenant_id != tenant_id:
                results.append(BulkResult(order_id, "", False, "not in your records"))
                continue
            try:
                async with self._savepoints.nested():
                    locked = await self._locked(tenant_id, order_id, by)
                    if content and locked.closed:
                        raise ConflictError(
                            "a completed or cancelled order is changed only after reopening"
                        )
                    changed = locked
                    if "assignee_id" in chosen:
                        changed = replace(changed, assignee_id=change.assignee_id)
                    if "owner_id" in chosen:
                        changed = replace(changed, owner_id=change.owner_id)
                    if "warehouse_id" in chosen:
                        changed = replace(changed, warehouse_id=change.warehouse_id)
                    if "branch_id" in chosen:
                        changed = replace(changed, branch_id=change.branch_id)
                    if "needed_date" in chosen:
                        changed = replace(changed, needed_date=needed)
                    if changed != locked:
                        await self._save(changed, by)
            except (ConflictError, ValidationError, NotFoundError, PermissionDeniedError) as error:
                results.append(BulkResult(order_id, found.number, False, str(error)))
                continue
            results.append(BulkResult(order_id, found.number, True, "changed"))
        return results

    # ---- delete ----------------------------------------------------------------------------

    async def delete(self, tenant_id: UUID, by: UUID, order_id: UUID, reason: str) -> Order:
        """Delete a draft: cancel it with the reason and leave it out of the lists. Any
        other order is refused with what it holds; cancel it instead."""
        cleaned = clean_delete_reason(reason)
        found = await self._locked(tenant_id, order_id, by)
        refused = delete_refusal(found, await self._drafts.facts(found))
        if refused:
            raise ConflictError(refused)
        moved = await self._orders.move(
            tenant_id, order_id, "cancelled", by=by, reason=f"Deleted: {cleaned}", run_checks=False
        )
        now = self._now()
        deleted = replace(
            moved.order, deleted_at=now, deleted_by=by, delete_reason=cleaned, updated_at=now
        )
        await self._order_store.save(deleted)
        await self._system_note(tenant_id, order_id, by, f"Order deleted as a draft: {cleaned}")
        return deleted

    # ---- line prices -------------------------------------------------------------------------

    async def price_lines(
        self, tenant_id: UUID, by: UUID, order_id: UUID, *, again: bool = False
    ) -> Order:
        """Price the order's lines from billing's fee schedules: those with no charge, or
        every line when `again`. A line no schedule has keeps what it had."""
        if self._pricing is None:
            raise ServiceUnavailableError("line pricing is not set up")
        found = await self._locked(tenant_id, order_id, by)
        if found.closed:
            raise ConflictError("a completed or cancelled order is changed only after reopening")
        wanted = [i for i in found.items if again or i.charge_cents is None]
        if not wanted:
            return found
        prices = await self._pricing.prices(found, wanted)
        items = tuple(
            replace(item, charge_cents=prices[item.id].charge_cents)
            if item.id in prices and prices[item.id].charge_cents is not None
            else item
            for item in found.items
        )
        if items == found.items:
            return found
        return await self._save(replace(found, items=items), by)

    # ---- change history ------------------------------------------------------------------

    async def changes(
        self, tenant_id: UUID, order_id: UUID, *, limit: int = 100, offset: int = 0
    ) -> tuple[list[FieldChange], int]:
        await self._order(tenant_id, order_id)
        return await self._store.changes(
            tenant_id, order_id, limit=max(1, min(limit, MAX_PAGE)), offset=max(0, offset)
        )

    # ---- calls -----------------------------------------------------------------------------

    async def calls(self, tenant_id: UUID, by: UUID, order_id: UUID) -> CallLog:
        await self._order(tenant_id, order_id)
        found = await self._store.calls(tenant_id, order_id)
        return CallLog(
            calls=found,
            total_seconds=sum(c.seconds or 0 for c in found),
            running=await self._store.running_call(tenant_id, by),
        )

    async def start_call(
        self, tenant_id: UUID, by: UUID, order_id: UUID, *, direction: str = "out", note: str = ""
    ) -> Call:
        """Start timing a call on the order. A call still running on another order is
        stopped first: one call at a time."""
        await self._order(tenant_id, order_id)
        running = await self._store.running_call(tenant_id, by)
        now = self._now()
        if running is not None:
            if running.order_id == order_id:
                raise ConflictError("a call is already being timed on this order")
            await self._store.save_call(stopped(running, now))
        call = Call(
            id=self._new_id(),
            tenant_id=tenant_id,
            order_id=order_id,
            user_id=by,
            started_at=now,
            direction=direction_of(direction),
            note=" ".join(note.split())[:500],
        )
        await self._store.save_call(call)
        return call

    async def stop_call(self, tenant_id: UUID, by: UUID, order_id: UUID, note: str = "") -> Call:
        running = await self._store.running_call(tenant_id, by)
        if running is None or running.order_id != order_id:
            raise ConflictError("no call of yours is being timed on this order")
        ended = stopped(running, self._now(), note)
        await self._store.save_call(ended)
        return ended

    # ---- confirmations -------------------------------------------------------------------

    def _need_confirmations(self) -> Confirmations:
        if self._confirmations is None:
            raise ServiceUnavailableError("confirmations are not set up")
        return self._confirmations

    def confirmation_kinds(self) -> list[tuple[str, str]]:
        return self._confirmations.kinds() if self._confirmations is not None else []

    async def confirmations(self, tenant_id: UUID, order_id: UUID) -> list[Confirmation]:
        await self._order(tenant_id, order_id)
        return await self._store.confirmations(tenant_id, order_id)

    async def send_confirmation(
        self, tenant_id: UUID, by: UUID, order_id: UUID, kind: str, channel: str = ""
    ) -> Confirmation:
        """Send the contact a confirmation of the order from the template of `kind`, and
        log it on the order whatever happened: sent, waiting for the quiet hours, or
        blocked with the reason."""
        confirmations = self._need_confirmations()
        if kind not in {k for k, _label in confirmations.kinds()}:
            raise ValidationError("choose a confirmation from the list")
        if channel not in ("", "text", "email"):
            raise ValidationError("a confirmation goes by text or email")
        order = await self._order(tenant_id, order_id)
        if order.deleted_at is not None:
            raise ConflictError("a deleted order is not confirmed")
        values = {
            "order_number": order.number,
            "needed_date": order.needed_date,
            "order_date": order.order_date,
        }
        sent = await confirmations.send(order, kind, channel=channel, by=by, values=values)
        made = Confirmation(
            id=self._new_id(),
            tenant_id=tenant_id,
            order_id=order_id,
            kind=kind,
            channel=sent.channel,
            status=sent.status,
            sent_at=self._now(),
            message_id=sent.message_id,
            problem=sent.problem,
            sent_by=by,
        )
        await self._store.add_confirmation(made)
        return made

    async def confirmation_words(
        self, tenant_id: UUID, order_id: UUID, confirmation_id: UUID
    ) -> tuple[Confirmation, str]:
        found = next(
            (c for c in await self.confirmations(tenant_id, order_id) if c.id == confirmation_id),
            None,
        )
        if found is None:
            raise NotFoundError("that confirmation is not on this order")
        words = ""
        if found.message_id is not None:
            words = await self._need_confirmations().words(tenant_id, found.message_id)
        return found, words

    # ---- notes ---------------------------------------------------------------------------

    def _need_notes(self) -> OrderNotes:
        if self._notes is None:
            raise ServiceUnavailableError("order notes are not set up")
        return self._notes

    async def notes(self, tenant_id: UUID, order_id: UUID) -> NotesView:
        order = await self._order(tenant_id, order_id)
        found = await self._need_notes().of_order(tenant_id, order_id)
        return NotesView(
            open=[n for n in found if n.state == "open"],
            closed=[n for n in found if n.state != "open"],
            rules=rules_for(order.order_type, await self._store.note_rules(tenant_id)),
        )

    async def add_note(
        self,
        tenant_id: UUID,
        by: UUID,
        order_id: UUID,
        *,
        kind: str,
        reason: str,
        text: str,
        severity: str = "",
    ) -> OrderNote:
        order = await self._order(tenant_id, order_id)
        check_note(order.order_type, await self._store.note_rules(tenant_id), kind, reason)
        return await self._need_notes().add(
            tenant_id, order_id, by=by, kind=kind, reason=reason, text=text, severity=severity
        )

    async def close_note(self, tenant_id: UUID, by: UUID, order_id: UUID, note_id: UUID) -> None:
        await self._order(tenant_id, order_id)
        await self._need_notes().close(tenant_id, order_id, note_id, by=by)

    async def note_rules(self, tenant_id: UUID) -> list[NoteRule]:
        return await self._store.note_rules(tenant_id)

    async def save_note_rules(
        self,
        tenant_id: UUID,
        by: UUID,
        order_type: str,
        rows: Sequence[tuple[str, Sequence[str], bool]],
    ) -> list[NoteRule]:
        """The note types (with their reasons) an order of the type allows. An empty list
        leaves the type with the rules for every type."""
        code = order_type.strip()
        if code and not await self._orders.order_type_known(tenant_id, code):
            raise ValidationError("choose the order type from the list")
        rules = clean_note_rules(tenant_id, code, rows, at=self._now(), by=by)
        await self._store.replace_note_rules(tenant_id, code, rules)
        return await self._store.note_rules(tenant_id)

    async def _system_note(
        self, tenant_id: UUID, order_id: UUID, by: UUID | None, text: str, kind: str = SYSTEM_NOTE
    ) -> None:
        if self._notes is None or not (await self._store.settings(tenant_id)).system_notes:
            return
        await self._notes.system(tenant_id, order_id, by=by, kind=kind, text=text)

    # ---- custom fields -------------------------------------------------------------------

    async def custom_fields(self, tenant_id: UUID) -> list[CustomField]:
        return await self._store.custom_fields(tenant_id)

    async def save_custom_field(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        key: str,
        label: str,
        kind: str,
        choices: Sequence[str] = (),
        order_type: str = "",
        required: bool = False,
        position: int = 0,
        active: bool = True,
    ) -> CustomField:
        """Add a field, or change the one with this key (its key and kind stay)."""
        cleaned_key = clean_key(key)
        name = " ".join(label.split())
        if not name or len(name) > 60:
            raise ValidationError("a field's name is 1 to 60 characters")
        code = order_type.strip()
        if code and not await self._orders.order_type_known(tenant_id, code):
            raise ValidationError("choose the order type from the list")
        existing = await self._store.custom_fields(tenant_id)
        found = next((f for f in existing if f.key == cleaned_key), None)
        field_kind = found.kind if found is not None else kind_of(kind)
        now = self._now()
        if found is None:
            if len(existing) >= MAX_FIELDS:
                raise ConflictError(f"an organization keeps at most {MAX_FIELDS} order fields")
            made = CustomField(
                id=self._new_id(),
                tenant_id=tenant_id,
                key=cleaned_key,
                label=name,
                kind=field_kind,
                created_at=now,
                updated_at=now,
                choices=clean_choices(field_kind, choices),
                order_type=code,
                required=required,
                position=position,
                active=active,
                updated_by=by,
            )
        else:
            made = replace(
                found,
                label=name,
                choices=clean_choices(field_kind, choices),
                order_type=code,
                required=required,
                position=position,
                active=active,
                updated_at=now,
                updated_by=by,
            )
        await self._store.save_custom_field(made)
        return made

    async def custom_values(self, tenant_id: UUID, order_id: UUID) -> CustomFieldValues:
        order = await self._order(tenant_id, order_id)
        defs = [
            d for d in await self._store.custom_fields(tenant_id) if d.applies(order.order_type)
        ]
        values = await self._store.custom_values(tenant_id, order_id)
        return CustomFieldValues(defs, values, missing_required(order, defs, values))

    async def save_custom_values(
        self, tenant_id: UUID, by: UUID, order_id: UUID, values: Mapping[str, str]
    ) -> CustomFieldValues:
        """Save the order's field values. A required field may not be left empty; a field
        that is not the order's is refused."""
        order = await self._locked(tenant_id, order_id, by)
        if order.closed:
            raise ConflictError("a completed or cancelled order is changed only after reopening")
        defs = {
            d.key: d
            for d in await self._store.custom_fields(tenant_id)
            if d.applies(order.order_type)
        }
        cleaned: dict[str, str] = {}
        for key, value in values.items():
            definition = defs.get(key)
            if definition is None:
                raise ValidationError(f"{key} is not a field of this order")
            cleaned[key] = clean_value(definition, value)
        kept = {**await self._store.custom_values(tenant_id, order_id), **cleaned}
        missing = missing_required(order, list(defs.values()), kept)
        if missing:
            raise ValidationError(f"fill in {', '.join(missing)}")
        await self._store.save_custom_values(tenant_id, order_id, cleaned, by=by)
        return await self.custom_values(tenant_id, order_id)

    # ---- delivery address ------------------------------------------------------------------

    async def delivery_address(self, tenant_id: UUID, order_id: UUID) -> DeliveryAddress:
        order = await self._order(tenant_id, order_id)
        options = (
            await self._addresses.options(tenant_id, order.contact_id)
            if self._addresses is not None
            else []
        )
        return DeliveryAddress(options, await self._store.delivery_choice(tenant_id, order_id))

    async def choose_delivery_address(
        self, tenant_id: UUID, by: UUID, order_id: UUID, key: str
    ) -> DeliveryAddress:
        """Where the order goes, picked from the contact's addresses. Completion freezes
        it (unless a delivery appointment booked another)."""
        order = await self._locked(tenant_id, order_id, by)
        if order.closed:
            raise ConflictError("a completed or cancelled order is changed only after reopening")
        found = await self.delivery_address(tenant_id, order_id)
        option = next((o for o in found.options if o.key == key), None)
        if option is None:
            raise ValidationError("choose one of the contact's addresses")
        await self._store.save_delivery_choice(
            tenant_id,
            DeliveryChoice(order_id, option.label, option.text, by, self._now()),
        )
        return await self.delivery_address(tenant_id, order_id)

    # ---- working details ---------------------------------------------------------------------

    async def details(self, tenant_id: UUID, order_id: UUID) -> OrderDetails:
        order = await self._order(tenant_id, order_id)
        found = await self._store.details(tenant_id, order_id)
        known = {str(item.id) for item in order.items}
        return replace(found, items={k: v for k, v in found.items.items() if k in known})

    async def save_details(
        self,
        tenant_id: UUID,
        by: UUID,
        order_id: UUID,
        values: Mapping[str, object],
        items: Mapping[str, Mapping[str, object]],
    ) -> OrderDetails:
        """Change the order's working details and its items' details. Only the fields
        named change; an empty value removes one. A change line names the fields."""
        order = await self._locked(tenant_id, order_id, by)
        if order.closed:
            raise ConflictError("a completed or cancelled order is changed only after reopening")
        kept = await self._store.details(tenant_id, order_id)
        new_values, new_items = merge_details(
            kept, values, items, frozenset(item.id for item in order.items)
        )
        labels = changed_labels(kept, new_values, new_items)
        if not labels:
            return await self.details(tenant_id, order_id)
        now = self._now()
        await self._store.save_details(
            OrderDetails(tenant_id, order_id, new_values, new_items, now, by)
        )
        await self._store.add_changes(
            [
                FieldChange(
                    self._new_id(),
                    tenant_id,
                    order_id,
                    now,
                    "details",
                    after=", ".join(labels)[:500],
                    by_user=by,
                )
            ]
        )
        return await self.details(tenant_id, order_id)

    # ---- patient responsibility ----------------------------------------------------------------

    async def estimate(self, tenant_id: UUID, order_id: UUID) -> ShareView | None:
        order = await self._order(tenant_id, order_id)
        if self._estimates is None:
            return None
        return await self._estimates.latest(order)

    async def make_estimate(self, tenant_id: UUID, by: UUID, order_id: UUID) -> ShareView:
        order = await self._order(tenant_id, order_id)
        if self._estimates is None:
            raise ServiceUnavailableError("estimates are not set up")
        if order.self_pay:
            raise ConflictError("a self-pay order has no insurance share to estimate")
        if not order.items:
            raise ConflictError("add the order's items first")
        return await self._estimates.estimate(order, by=by)

    # ---- AI summary --------------------------------------------------------------------------

    async def summary(self, tenant_id: UUID, order_id: UUID, type_label: str = "") -> str:
        """A short summary written by the AI for a person to read. Nothing is kept and
        nothing acts on it."""
        if self._summarizer is None or not self._summarizer.configured:
            raise ServiceUnavailableError("the AI summary is not switched on")
        order = await self._order(tenant_id, order_id)
        history = await self._orders.history(tenant_id, order_id)
        outcome = await self._orders.run_checks(tenant_id, order_id)
        failing = tuple(f"{r.label}: {r.detail}" for r in outcome.results if r.state == "failed")
        notes: tuple[str, ...] = ()
        if self._notes is not None:
            notes = tuple(
                " ".join(p for p in (n.kind, n.reason, n.text) if p)
                for n in await self._notes.of_order(tenant_id, order_id)
                if n.state == "open"
            )[:20]
        values = await self._store.custom_values(tenant_id, order_id)
        labels = {d.key: d.label for d in await self._store.custom_fields(tenant_id)}
        facts = SummaryFacts(
            order=order,
            type_label=type_label or order.order_type,
            history=tuple(history[-20:]),
            failing_checks=failing,
            open_notes=notes,
            custom=tuple((labels.get(k, k), v) for k, v in values.items() if v),
        )
        return await self._summarizer.summarize(facts)

    # ---- settings ----------------------------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> DeskSettings:
        return await self._store.settings(tenant_id)

    async def save_settings(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        start_claim_on_completion: bool,
        price_new_lines: bool,
        system_notes: bool,
    ) -> DeskSettings:
        settings = DeskSettings(
            start_claim_on_completion=start_claim_on_completion,
            price_new_lines=price_new_lines,
            system_notes=system_notes,
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save_settings(tenant_id, settings)
        return settings


class OrderMoveFollower:
    """Told of every status move of an order (a `StatusWatcher`), in the same transaction.
    Completion starts the claim in billing when the desk settings say so, and notes what
    billing did; cancelling writes a system note. Billing's refusal never blocks the move:
    it is written on the order for a person. A draft being deleted gets its own note."""

    def __init__(
        self,
        store: DeskStore,
        *,
        notes: OrderNotes | None = None,
        claims: ClaimStarter | None = None,
    ) -> None:
        self._store = store
        self._notes = notes
        self._claims = claims

    async def _note(self, order: Order, text: str, kind: str = SYSTEM_NOTE) -> None:
        if self._notes is None or not (await self._store.settings(order.tenant_id)).system_notes:
            return
        await self._notes.system(
            order.tenant_id, order.id, by=order.updated_by, kind=kind, text=text
        )

    async def order_moved(
        self, order: Order, from_status: OrderStatus, to_status: OrderStatus
    ) -> None:
        if to_status == "cancelled":
            await self._note(
                order,
                f"Order cancelled (was {STATUS_LABEL[from_status].lower()}).",
                kind=CANCELLED_NOTE,
            )
            return
        if to_status != "done":
            return
        settings = await self._store.settings(order.tenant_id)
        if self._claims is None or not settings.start_claim_on_completion or order.self_pay:
            return
        started = await self._claims.start(order, by=order.updated_by)
        if started.message:
            await self._note(order, started.message)
