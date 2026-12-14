"""The order desk (t_0079), and the wiring from its ports to the modules around orders.

Kept apart from `composition/orders/wiring.py` because `composition/billing/wiring.py` imports that
file: the order service asks these adapters lazily, from inside its builders.

- Edit locks are the platform's (`connect.platform.locks`).
- Line prices, the claim of a completed order and the patient's share are `billing`'s:
  its fee schedules through `pricing_service`, its charges and draft claims through
  `claim_service`. Nothing is sent to a payer here: a person submits a claim.
- Notes are `workqueue`'s, on record type `order`.
- Confirmations go through `messaging`, which asks the contact's consent and keeps the
  quiet hours; the words are those of `composition/orders/templates.py`.
- A warehouse is one of `inventory`'s locations of kind warehouse.
- The contact's addresses are `contacts`'.
- The AI summary is asked of our own Azure deployment through the usage meter; a person
  reads it and nothing acts on it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import date
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.ai.wiring import azure_model
from connect.composition.billing.wiring import (
    BillingContacts,
    billing_order,
    claim_service,
    pricing_service,
)
from connect.composition.inventory.wiring import OrderStock
from connect.composition.messaging.wiring import ContactReach, messaging_services
from connect.composition.orders.grid import OrderGridAdapter
from connect.composition.orders.templates import KINDS as CONFIRMATION_KINDS
from connect.composition.orders.templates import OWNER as TEMPLATE_OWNER
from connect.composition.orders.templates import confirmation_template
from connect.composition.workqueue.wiring import workqueue_service
from connect.integrations.ports import OutsideSystemError
from connect.modules.billing.domain.pricing import (
    PriceAsk,
    ShareEstimate,
    clean_code,
    clean_modifiers,
    clean_price_type,
    clean_region,
)
from connect.modules.billing.infrastructure.claims_repository import SqlClaimStore
from connect.modules.contacts.domain.people import Address
from connect.modules.contacts.infrastructure.repository import SqlContactStore
from connect.modules.documents.infrastructure.repository import SqlDocumentStore
from connect.modules.inventory.infrastructure.repository import SqlInventoryStore
from connect.modules.messaging.application.service import MessagingService
from connect.modules.messaging.domain.messages import Channel, Outgoing
from connect.modules.messaging.domain.templates import render
from connect.modules.orders.api.desk_dependencies import OrderDeskRuntime
from connect.modules.orders.application.desk import DraftCheck, OrderDeskService, OrderMoveFollower
from connect.modules.orders.application.desk_ports import (
    AddressOption,
    ClaimStart,
    LinePrice,
    OrderNote,
    Sent,
    ShareLine,
    ShareView,
)
from connect.modules.orders.domain.desk import ORDER_RECORD, DraftFacts
from connect.modules.orders.domain.orders import Item, Order
from connect.modules.orders.infrastructure.desk import AuditedOrderStore, SqlDeskStore
from connect.modules.orders.infrastructure.desk_ai import ModelOrderSummarizer
from connect.modules.orders.infrastructure.forms import SqlFormStore
from connect.modules.orders.infrastructure.paperwork import SqlPaperworkStore
from connect.modules.workqueue.domain.work import Note as WorkNote
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
)
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.locks.locks import EditLocks
from connect.platform.locks.store import SqlLockStore

NOBODY = UUID(int=0)
"""Who wrote a note orders wrote itself with no person behind it."""

ORDER_DOCUMENTS = "order"
"""How documents name an order as the record a document belongs to."""


def edit_locks(session: AsyncSession) -> EditLocks:
    return EditLocks(SqlLockStore(session))


def _day(text: str) -> date:
    try:
        return date.fromisoformat(text) if text else utcnow().date()
    except ValueError:
        return utcnow().date()


class BillingLinePrices:
    """An order's line prices from `billing`'s fee schedules: for the payer of the
    contact's primary policy on the order date, the order's branch and the contact's state.
    When `automatic`, the organization's desk setting `price_new_lines` decides whether a
    new line is priced at all; a person's own "Price lines" always asks."""

    def __init__(self, session: AsyncSession, *, automatic: bool = False) -> None:
        self._session = session
        self._automatic = automatic

    async def prices(self, order: Order, items: Sequence[Item]) -> dict[UUID, LinePrice]:
        if not items:
            return {}
        if (
            self._automatic
            and not (await SqlDeskStore(self._session).settings(order.tenant_id)).price_new_lines
        ):
            return {}
        pricing = pricing_service(self._session)
        day = _day(order.order_date)
        payer = await pricing.payer_of(order.tenant_id, billing_order(order, None), day)
        region = await BillingContacts(self._session).region(order.tenant_id, order.contact_id)
        asks: list[tuple[UUID, PriceAsk]] = []
        for item in items:
            try:
                asks.append(
                    (
                        item.id,
                        PriceAsk(
                            code=clean_code(item.code),
                            day=day,
                            price_type=clean_price_type(item.price_type),
                            modifiers=clean_modifiers(item.modifiers, item.code),
                            quantity=max(1, item.quantity),
                        ),
                    )
                )
            except ValidationError:
                continue  # A code billing cannot price keeps what it has.
        if not asks:
            return {}
        quotes = await pricing.price(
            order.tenant_id,
            [ask for _id, ask in asks],
            payer_id=payer,
            branch_id=order.branch_id,
            region=clean_region(region) if len(region.strip()) == 2 else "",
            self_pay=order.self_pay,
        )
        return {
            item_id: LinePrice(
                charge_cents=found.charge_cents,
                authorization_required=found.authorization_required,
                why=found.why,
            )
            for (item_id, _ask), found in zip(asks, quotes, strict=True)
        }


class BillingClaimStart:
    """Starts the claim of a completed order in `billing`: its charges (a delivered order
    only), then draft claims to the primary payer. In a savepoint: billing's refusal undoes
    only its own part and is answered in words for the order's note."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def start(self, order: Order, *, by: UUID | None) -> ClaimStart:
        claims = claim_service(self._session)
        try:
            async with self._session.begin_nested():
                run = await claims.charge_order(
                    order.tenant_id, order.id, by=by, by_module="orders"
                )
                made = await claims.create_claims(
                    order.tenant_id, order.id, by=by, by_module="orders"
                )
        except (ConflictError, ValidationError, NotFoundError) as error:
            return ClaimStart(message=f"No claim was started: {error}.")
        ids = tuple(claim.id for claim in made)
        charges = len(run.made)
        if ids:
            plural = "s" if len(ids) != 1 else ""
            message = (
                f"Order completed: {charges} charge(s) made and {len(ids)} draft claim{plural}"
                " started. A person checks and submits them in Billing."
            )
        elif charges:
            message = (
                f"Order completed: {charges} charge(s) made. No claim was started: no policy"
                " is in force for the service day, or the charges are billed already."
            )
        else:
            message = "Order completed: billing found nothing new to charge or claim."
        return ClaimStart(claim_ids=ids, message=message)


def _cents_text(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def share_view(estimate: ShareEstimate) -> ShareView:
    lines = (
        tuple(ShareLine(s.code, s.allowed_cents, s.patient_cents) for s in estimate.line_shares)
        if estimate.line_shares
        else tuple(ShareLine(q.code, q.allowed_total_cents, None) for q in estimate.lines)
    )
    return ShareView(
        id=estimate.id,
        made_at=estimate.created_at,
        allowed_cents=estimate.inputs.allowed_cents,
        patient_cents=estimate.result.patient_cents,
        payer_cents=estimate.result.payer_cents,
        payer_id=estimate.payer_id,
        lines=lines,
        steps=tuple(
            f"{step.detail or step.what}: {_cents_text(step.cents)}"
            for step in estimate.result.steps
        ),
    )


class BillingShareEstimates:
    """The patient responsibility estimate of an order, made and kept by `billing`."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def latest(self, order: Order) -> ShareView | None:
        found, _total = await pricing_service(self._session).estimates(
            order.tenant_id, contact_id=order.contact_id, limit=200
        )
        mine = [e for e in found if e.order_id == order.id]
        if not mine:
            return None
        newest = max(mine, key=lambda e: e.created_at)
        # An unknown share (billing's `deductible_unknown` switch) has no figure to show.
        return None if newest.result.unknown else share_view(newest)

    async def estimate(self, order: Order, *, by: UUID) -> ShareView:
        made = await pricing_service(self._session).estimate_share(
            order.tenant_id,
            by,
            contact_id=order.contact_id,
            order_id=order.id,
            by_module="orders",
        )
        if made.result.unknown:
            # Billing's `deductible_unknown` switch: no figure, never zero.
            raise ValidationError(f"No estimate: {made.result.unknown}")
        return share_view(made)


def _note(note: WorkNote) -> OrderNote:
    return OrderNote(
        id=note.id,
        kind=note.kind,
        reason=note.reason,
        severity=note.severity,
        text=note.text,
        state=note.state,
        created_by=note.created_by,
        created_at=note.created_at,
        closed_at=note.closed_at,
        closed_by=note.closed_by,
        source=note.source,
    )


class WorkqueueOrderNotes:
    """The order's notes, kept by `workqueue` on record type `order`. A note orders writes
    itself is kept closed: it records what happened and asks nothing of a person."""

    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> list[OrderNote]:
        found, _total = await self._work.notes_of(tenant_id, ORDER_RECORD, order_id, limit=200)
        return [_note(n) for n in found]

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
    ) -> OrderNote:
        made = await self._work.add_note(
            tenant_id,
            by,
            record_type=ORDER_RECORD,
            record_id=order_id,
            text=text,
            kind=kind,
            reason=reason,
            severity=severity,
        )
        return _note(made)

    async def system(
        self, tenant_id: UUID, order_id: UUID, *, by: UUID | None, kind: str, text: str
    ) -> None:
        now = utcnow()
        who = by or NOBODY
        await self._work.record_note(
            WorkNote(
                id=uuid4(),
                tenant_id=tenant_id,
                record_type=ORDER_RECORD,
                record_id=order_id,
                kind=kind,
                reason="",
                severity="",
                text=text,
                created_by=who,
                created_at=now,
                state="closed",
                closed_at=now,
                closed_by=who,
                source="orders",
            )
        )

    async def close(self, tenant_id: UUID, order_id: UUID, note_id: UUID, *, by: UUID) -> None:
        found = await self._work.get_note(tenant_id, note_id)
        if (
            found is None
            or found.tenant_id != tenant_id
            or found.record_type != ORDER_RECORD
            or found.record_id != order_id
        ):
            raise NotFoundError("that note is not on this order")
        await self._work.close_note(tenant_id, by, note_id)


class MessagingConfirmations:
    """A confirmation to the order's contact through `messaging`: by the channel a person
    chose, else by text where the contact agreed to texts, else by email. Messaging asks
    the consent and keeps the quiet hours; a refusal is kept as blocked with its reason."""

    def __init__(self, session: AsyncSession, messaging: MessagingService) -> None:
        self._reach = ContactReach(SqlContactStore(session))
        self._messaging = messaging

    def kinds(self) -> list[tuple[str, str]]:
        return list(CONFIRMATION_KINDS.items())

    async def send(
        self, order: Order, kind: str, *, channel: str, by: UUID, values: Mapping[str, str]
    ) -> Sent:
        reach = await self._reach.reach(order.tenant_id, order.contact_id)
        chosen: Channel = "text"
        address = reach.phone or reach.phone_on_file
        if channel == "email" or (not channel and not (reach.text and reach.phone) and reach.email):
            chosen, address = "email", reach.email_address or reach.email_on_file
        definition = confirmation_template(kind, chosen)
        saved = await self._messaging.saved_template(order.tenant_id, TEMPLATE_OWNER, kind, chosen)
        body = render(
            definition, saved.body if saved else "", {k: v for k, v in values.items() if v}
        )
        stamp = uuid4()
        try:
            message = await self._messaging.send(
                Outgoing(
                    tenant_id=order.tenant_id,
                    channel=chosen,
                    contact_id=order.contact_id,
                    address=address,
                    body=body,
                    purpose=definition.purpose,
                    module=TEMPLATE_OWNER,
                    idempotency_key=f"orders:{kind}:{order.id}:{stamp}",
                    record_type=ORDER_RECORD,
                    record_id=order.id,
                    template_key=kind,
                    template_version=saved.version if saved else 0,
                    audience="contact",
                    sent_by=by,
                    key=f"{kind}:{order.id}:{stamp}",
                )
            )
        except OutsideSystemError:
            return Sent(None, "failed", "the text or email service did not take it", chosen)
        return Sent(message.id, message.status, message.problem, chosen)

    async def words(self, tenant_id: UUID, message_id: UUID) -> str:
        found = await self._messaging.get(tenant_id, message_id)
        return found.body if found is not None and found.tenant_id == tenant_id else ""


class InventoryWarehouses:
    """Whether a location is one of the organization's active warehouses, asked of
    `inventory`."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def exists(self, tenant_id: UUID, location_id: UUID) -> bool:
        found = await SqlInventoryStore(self._session).get_location(tenant_id, location_id)
        return (
            found is not None
            and found.tenant_id == tenant_id
            and found.active
            and found.kind == "warehouse"
        )


def _address_text(line1: str, line2: str, city: str, state: str, postal: str) -> str:
    town = " ".join(part for part in (f"{city}," if city else "", state, postal) if part)
    return ", ".join(part for part in (line1, line2, town.strip(" ,")) if part)


class ContactAddressOptions:
    """The contact's addresses in use, asked of `contacts`: the main one first, then the
    others in the order kept."""

    def __init__(self, session: AsyncSession) -> None:
        self._contacts = SqlContactStore(session)

    async def options(self, tenant_id: UUID, contact_id: UUID) -> list[AddressOption]:
        person = await self._contacts.get(tenant_id, contact_id)
        if person is None or person.tenant_id != tenant_id:
            return []
        found: list[AddressOption] = []
        main = _address_text(person.address, person.address2, person.city, person.state, person.zip)
        if main:
            found.append(AddressOption("main", "Main address", main))
        extra: tuple[Address, ...] = person.addresses
        for index, where in enumerate(extra):
            if not where.active or not where.started:
                continue
            text = _address_text(where.line1, where.line2, where.city, where.state, where.zip)
            if text and text != main:
                label = (where.kind or "Other").replace("_", " ").capitalize()
                found.append(AddressOption(f"extra-{index}", f"{label} address", text))
        return found


class OrderDraftFacts(DraftCheck):
    """What a delete asks besides the order: its documents (`documents`), paperwork and
    forms (orders' own), stock held (`inventory`) and claims that still bill it
    (`billing`)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def facts(self, order: Order) -> DraftFacts:
        tenant_id = order.tenant_id
        _docs, documents = await SqlDocumentStore(self._session).of_owner(
            tenant_id, ORDER_DOCUMENTS, order.id, include_inactive=False, limit=1, offset=0
        )
        papers = await SqlPaperworkStore(self._session).of_order(tenant_id, order.id)
        forms = await SqlFormStore(self._session).of_order(tenant_id, order.id)
        holds = await OrderStock(self._session).holds(tenant_id, order.id)
        claims = await SqlClaimStore(self._session).live_claims_of_order(tenant_id, order.id)
        return DraftFacts(
            documents=documents,
            papers=len(papers),
            forms=len(forms),
            stock_held=sum(1 for h in holds if h.status == "held"),
            claims=claims,
        )


def move_follower(session: AsyncSession) -> OrderMoveFollower:
    """Told of each status move: completing starts the claim, cancelling writes a note."""
    return OrderMoveFollower(
        SqlDeskStore(session),
        notes=WorkqueueOrderNotes(session),
        claims=BillingClaimStart(session),
    )


def order_desk_services(settings: Settings) -> Callable[[AsyncSession], OrderDeskService]:
    """The order desk on a tenant's session, with this environment's messaging provider
    and AI model (none on a machine without one: the summary says it is not switched on)."""
    messaging = messaging_services(settings)
    summarizer = ModelOrderSummarizer(
        azure_model(settings, employee="orders", feature="order_summary")
    )

    def build(session: AsyncSession) -> OrderDeskService:
        # Imported here: `hosts.orders` imports this module from inside its builders.
        from connect.composition.orders.wiring import (
            SessionSavepoints,
            TenantBranches,
            TenantPeople,
            order_service,
        )

        return OrderDeskService(
            SqlDeskStore(session),
            order_service(session),
            AuditedOrderStore(session),
            members=TenantPeople(session),
            branches=TenantBranches(session),
            warehouses=InventoryWarehouses(session),
            notes=WorkqueueOrderNotes(session),
            confirmations=MessagingConfirmations(session, messaging(session)),
            addresses=ContactAddressOptions(session),
            estimates=BillingShareEstimates(session),
            summarizer=summarizer,
            drafts=OrderDraftFacts(session),
            savepoints=SessionSavepoints(session),
            pricing=BillingLinePrices(session),
            grid=OrderGridAdapter(session),
        )

    return build


def build_order_desk_runtime(settings: Settings) -> OrderDeskRuntime:
    return OrderDeskRuntime(desk=order_desk_services(settings))
