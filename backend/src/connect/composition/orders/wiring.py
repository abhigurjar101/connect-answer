"""Orders, and the wiring from a module's port to it.

`orders` imports no other module but `reference`'s types. Its lists are added to the
reference registry in `composition/reference/wiring.py`; an item's rental or purchase is still
checked against Intake's `price_type` list, so orders reads its own lists and Intake's. The order
checks read the contact from `contacts`, the contact's policies and the order's authorizations from
`coverage`, and the order's documents from `documents`; a branch is asked of `tenants`. Each is
wired here on the tenant's session, as no database key joins the modules' tables. A payer's own
checks are rule sets kept by `rules`, asked through `OrderPayerChecks` (see
`composition/rules/wiring.py`) for the payer of the contact's primary policy. An order's
appointments are asked of `scheduling` (`OrderSchedule`) for the delivery and appointment checks. An
order's paperwork (`PaperworkService`) asks `documents` whether a received document is the
organization's, `rules` for a payer's own paperwork (`OrderPaperworkRules`), and raises a "Needs
you" item in `workqueue` for a paper about to expire; the order checks read it. The stock held for
an order's items is kept by `inventory`, reached through orders' `Stock` port (`OrderStock`, see
`composition/inventory/wiring.py`): cancelling gives it back, delivering consumes it. An order's
shipments use the carrier and the fulfilment partner of `composition/orders/shipping.py` (local
fakes only), keep their label in `documents`, and a delivered one marks the order's delivery. When
contacts merges two people, their orders follow (see `composition/contacts/wiring.py`). Status moves
are decided and recorded by the order workflow in `workflows`, through `OrderStatusFlow` (see
`composition/workflows/wiring.py`).

An order's status change is queued for an outside system that asked for it and sent the
order in (`OrderPartnerStatus`, through `integrations`; sent by its job).

A completed order is not reopened while a claim of `billing` still bills it
(`BillingReopenGuard`, asked of billing's claims on the tenant's session).
"""

from __future__ import annotations

from collections.abc import Callable, Generator
from contextlib import AbstractAsyncContextManager, contextmanager
from contextvars import ContextVar
from datetime import date
from functools import cache
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.checks.delivery import OrderFulfilmentFacts
from connect.composition.checks.entry import OrderEntryHost
from connect.composition.checks.sources import OrderRecalls, OrderSetup
from connect.composition.directory.wiring import OrderingEnrollment
from connect.composition.documents.wiring import document_service, object_store
from connect.composition.inventory.wiring import OrderStock
from connect.composition.orders.fulfilment import fulfilment_gate
from connect.composition.orders.shipping import (
    BranchShipFrom,
    LabelDocuments,
    ShipmentNeedsYou,
    build_address_check,
    build_shipping,
)
from connect.composition.reference.wiring import owner_lists
from connect.composition.rules.wiring import (
    OrderCheckSafety,
    OrderPaperworkRules,
    OrderPayerChecks,
    OrderStudioChecks,
    rule_service,
)
from connect.composition.scheduling.wiring import OrderSchedule
from connect.composition.workflows.wiring import order_status_flow
from connect.composition.workqueue.wiring import workqueue_service
from connect.integrations.ports import AddressCheck
from connect.modules.billing.infrastructure.claims_repository import SqlClaimStore
from connect.modules.contacts.application.contacts import ContactService
from connect.modules.contacts.domain.people import Person
from connect.modules.contacts.infrastructure.repository import SqlContactStore
from connect.modules.coverage.application.authorizations import AuthorizationService
from connect.modules.coverage.domain.policies import coverage_on
from connect.modules.coverage.infrastructure.records import SqlAuthorizationStore, SqlPolicyStore
from connect.modules.coverage.infrastructure.repository import SqlPayerStore
from connect.modules.documents.application.service import DocumentService
from connect.modules.documents.infrastructure.repository import SqlDocumentStore
from connect.modules.intake.domain.lists import OWNER as INTAKE_LISTS
from connect.modules.integrations.application.service import IntegrationService
from connect.modules.integrations.infrastructure.repository import SqlIntegrationStore
from connect.modules.orders.api.dependencies import OrderExtras, OrdersRuntime
from connect.modules.orders.application.actions import OrderActions
from connect.modules.orders.application.addresses import AddressChecks
from connect.modules.orders.application.cmn import CmnPaperLinks
from connect.modules.orders.application.delivery import DeliveryService
from connect.modules.orders.application.entry import OrderEntryService
from connect.modules.orders.application.forms import OrderFormService
from connect.modules.orders.application.insurance import InsuranceService
from connect.modules.orders.application.order_events import OrderEventFanout
from connect.modules.orders.application.order_types import OrderTypeService
from connect.modules.orders.application.paperwork import PaperworkService
from connect.modules.orders.application.ports import CheckSources, StatusWatcher
from connect.modules.orders.application.safety import SafetyChecklistService
from connect.modules.orders.application.service import OrderService
from connect.modules.orders.application.shipments import ShipmentService
from connect.modules.orders.domain.checks import ContactState, Outcome
from connect.modules.orders.domain.forms import Organization, required_kinds
from connect.modules.orders.domain.forms import Person as FormPerson
from connect.modules.orders.domain.forms import missing as forms_missing
from connect.modules.orders.domain.insurance import PolicyOption
from connect.modules.orders.domain.lists import OWNER as ORDERS_LISTS
from connect.modules.orders.domain.orders import Order, OrderStatus
from connect.modules.orders.domain.paperwork import Paper
from connect.modules.orders.infrastructure.cmn import SqlCmnStore
from connect.modules.orders.infrastructure.delivery import SqlDeliveryStore
from connect.modules.orders.infrastructure.desk import AuditedOrderStore
from connect.modules.orders.infrastructure.entry import SqlEntryStore
from connect.modules.orders.infrastructure.form_pdf import PillowFormPrinter
from connect.modules.orders.infrastructure.forms import SqlFormStore, SqlTypeSettings
from connect.modules.orders.infrastructure.insurance import SqlInsuranceStore
from connect.modules.orders.infrastructure.order_types import SqlOrderTypeStore
from connect.modules.orders.infrastructure.paperwork import SqlPaperworkStore
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.modules.orders.infrastructure.safety import SqlChecklistStore
from connect.modules.orders.infrastructure.shipments import (
    SqlShipmentStore,
    SqlShippingDefaultsStore,
)
from connect.modules.tenants.infrastructure.setup_repository import (
    SqlBranchStore,
    SqlMemberStore,
    SqlProfileStore,
)
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.errors import ValidationError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings, load_settings
from connect.platform.messaging.business_events import OutboxBusinessEvents
from connect.platform.messaging.outbox import SqlOutbox
from connect.platform.persistence.audit_log import SqlAuditLog

order_lists = owner_lists(ORDERS_LISTS, INTAKE_LISTS)

ORDER_OWNER = "order"
"""How documents name an order as the record a document belongs to."""


def complete(person: Person) -> bool:
    """Name, date of birth, a phone number and a whole address."""
    return all(
        (
            person.first_name.strip(),
            person.last_name.strip(),
            person.dob,
            person.phone or person.mobile or person.work_phone,
            person.address.strip(),
            person.city.strip(),
            person.state.strip(),
            person.zip.strip(),
        )
    )


class ContactFacts:
    """The contact as the order checks see it, asked of `contacts`."""

    def __init__(self, session: AsyncSession) -> None:
        # Only reads: no merge is made here, so no module needs telling.
        self._contacts = ContactService(SqlContactStore(session), _NoLists())

    async def state(self, tenant_id: UUID, contact_id: UUID) -> ContactState | None:
        person = await self._contacts.get(tenant_id, contact_id)
        if person is None or person.tenant_id != tenant_id:
            return None
        return ContactState(active=person.active, complete=complete(person))


_CASE_PAYER: ContextVar[tuple[UUID, str] | None] = ContextVar("case_payer", default=None)
"""GF11's known gap: (contact, payer id) while Intake's Configured checks stage runs the
checks of an order whose patient has no policy on file. Unset everywhere else."""


@contextmanager
def case_payer_fallback(contact_id: UUID, payer_id: str) -> Generator[None]:
    """Within the block, a contact with no policy on file at all reads `payer_id` (the
    payer Intake matched on its case) as its primary payer. Only Intake's Configured checks
    stage opens it, read only; nothing is written to coverage, and a contact with any
    policy on file reads its policies as before."""
    token = _CASE_PAYER.set((contact_id, payer_id))
    try:
        yield
    finally:
        _CASE_PAYER.reset(token)


class CoverageFacts:
    """A contact's policies and an order's authorizations, asked of `coverage`."""

    def __init__(self, session: AsyncSession) -> None:
        self._policies = SqlPolicyStore(session)
        self._authorizations = AuthorizationService(
            SqlAuthorizationStore(session), SqlPayerStore(session)
        )

    async def has_policy(self, tenant_id: UUID, contact_id: UUID, day: date) -> bool:
        policies = await self._policies.of_contact(tenant_id, contact_id)
        return any(policy.active and policy.in_force(day) for policy in policies)

    async def has_authorization(self, tenant_id: UUID, order_id: UUID, day: date) -> bool:
        found, _total = await self._authorizations.page(tenant_id, order_id=order_id, limit=200)
        today = day.isoformat()
        return any(
            auth.status == "approved" and (not auth.ends or auth.ends >= today) for auth in found
        )

    async def setup_authorized(self, tenant_id: UUID, order_id: UUID, day: date) -> bool:
        return (await self._authorizations.setup_check(tenant_id, order_id, day)).ok

    async def primary_payer(self, tenant_id: UUID, contact_id: UUID, day: date) -> str:
        policies = await self._policies.of_contact(tenant_id, contact_id)
        primary = coverage_on(policies, day).primary
        if primary is not None:
            return primary.payer_id
        fallback = _CASE_PAYER.get()
        if fallback is not None and fallback[0] == contact_id and not policies:
            # GF11: no policy on file; the payer Intake matched on the case is read instead.
            return fallback[1]
        return ""


class DocumentFacts:
    """The kinds of an order's active documents, asked of `documents`."""

    def __init__(self, session: AsyncSession) -> None:
        self._documents = SqlDocumentStore(session)

    async def kinds(self, tenant_id: UUID, order_id: UUID) -> frozenset[str]:
        found, _total = await self._documents.of_owner(
            tenant_id, ORDER_OWNER, order_id, include_inactive=False, limit=500, offset=0
        )
        return frozenset(document.kind for document in found)


class TenantBranches:
    """Whether a branch is one of the organization's, asked of `tenants`."""

    def __init__(self, session: AsyncSession) -> None:
        self._branches = SqlBranchStore(session)

    async def exists(self, tenant_id: UUID, branch_id: UUID) -> bool:
        return await self._branches.get(tenant_id, branch_id) is not None


class DocumentKnown:
    """Whether a document is one of the organization's, asked of `documents`."""

    def __init__(self, session: AsyncSession) -> None:
        self._documents = SqlDocumentStore(session)

    async def exists(self, tenant_id: UUID, document_id: UUID) -> bool:
        found = await self._documents.get(tenant_id, document_id)
        return found is not None and found.tenant_id == tenant_id


PAPERWORK_EXPIRING = "paperwork_expiring"
"""The kind of "Needs you" item orders raises for a paper about to expire."""


class PaperworkNeedsYou:
    """A "Needs you" item on the order for a paper about to expire, kept by `workqueue`.
    Orders does not settle it itself: a person closes it once the paper is recertified."""

    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def raise_expiring(
        self, tenant_id: UUID, order: Order, paper: Paper, summary: str
    ) -> None:
        await self._work.raise_item(
            WorkItem(
                id=uuid4(),
                tenant_id=tenant_id,
                kind=PAPERWORK_EXPIRING,
                record_type=ORDER_OWNER,
                record_id=order.id,
                summary=summary,
                raised_by="paperwork",
                raised_by_module="orders",
                opened_at=utcnow(),
                details={"paper_id": str(paper.id), "kind": paper.kind},
                source="orders",
            )
        )


class BillingReopenGuard:
    """Billing's word on reopening a completed order: not while a claim still bills it.
    The claim is voided or corrected first."""

    def __init__(self, session: AsyncSession) -> None:
        self._claims = SqlClaimStore(session)

    async def refuses(self, tenant_id: UUID, order: Order) -> str:
        live = await self._claims.live_claims_of_order(tenant_id, order.id)
        if not live:
            return ""
        plural = "s" if live != 1 else ""
        return f"the order has {live} claim{plural} that still bill it: void or correct them first"


class OrderPartnerStatus:
    """An order's status change, queued by `integrations` for each active connection that
    asked for order status changes and sent the order in. Sending is the job's."""

    def __init__(self, session: AsyncSession) -> None:
        self._integrations = IntegrationService(SqlIntegrationStore(session))

    async def order_moved(
        self, order: Order, from_status: OrderStatus, to_status: OrderStatus
    ) -> None:
        await self._integrations.order_moved(
            order.tenant_id,
            order_id=order.id,
            number=order.number,
            from_status=from_status,
            to_status=to_status,
            at=order.status_changed_at or utcnow(),
        )


class _NoLists:
    async def current(self, tenant_id: UUID) -> tuple[()]:
        return ()


class CoveragePolicies:
    """The contact's policies in force on a day, in benefit order, asked of `coverage`,
    with the payer's name from the client's payer list when the policy names none."""

    def __init__(self, session: AsyncSession) -> None:
        self._policies = SqlPolicyStore(session)
        self._payers = SqlPayerStore(session)

    async def options(self, tenant_id: UUID, contact_id: UUID, day: date) -> list[PolicyOption]:
        found = coverage_on(await self._policies.of_contact(tenant_id, contact_id), day)
        options: list[PolicyOption] = []
        for policy in found.policies:
            name = policy.payer_name
            if not name and policy.payer_id:
                payer = await self._payers.get(tenant_id, policy.payer_id)
                name = payer.name if payer is not None else ""
            options.append(
                PolicyOption(
                    policy_id=policy.id,
                    level=policy.level,
                    payer_id=policy.payer_id,
                    payer_name=name,
                    plan_name=policy.plan_name,
                    starts=policy.starts,
                    ends=policy.ends,
                )
            )
        return options


class TenantPeople:
    """Whether a person is one of the organization's people, asked of `tenants`."""

    def __init__(self, session: AsyncSession) -> None:
        self._members = SqlMemberStore(session)

    async def is_member(self, tenant_id: UUID, user_id: UUID) -> bool:
        return await self._members.get(tenant_id, user_id) is not None


class SessionSavepoints:
    """A savepoint on the tenant's session, for one order of a bulk action."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def nested(self) -> AbstractAsyncContextManager[object]:
        return self._session.begin_nested()


def _address_lines(line1: str, line2: str, city: str, state: str, postal: str) -> tuple[str, ...]:
    town = " ".join(part for part in (f"{city}," if city else "", state, postal) if part)
    return tuple(part for part in (line1, line2, town.strip(" ,")) if part)


class FormPeople:
    """What a form prints about the contact (from `contacts`) and the organization: its
    legal name and the order's branch, else the default billing branch (from `tenants`)."""

    def __init__(self, session: AsyncSession) -> None:
        self._contacts = ContactService(SqlContactStore(session), _NoLists())
        self._branches = SqlBranchStore(session)
        self._profiles = SqlProfileStore(session)

    async def person(self, tenant_id: UUID, contact_id: UUID) -> FormPerson | None:
        found = await self._contacts.get(tenant_id, contact_id)
        if found is None or found.tenant_id != tenant_id:
            return None
        return FormPerson(
            name=" ".join(p for p in (found.first_name, found.last_name) if p),
            birth_date=found.dob,
            phone=found.phone or found.mobile or found.work_phone,
            address=_address_lines(
                found.address, found.address2, found.city, found.state, found.zip
            ),
        )

    async def organization(self, tenant_id: UUID, branch_id: UUID | None) -> Organization:
        branch = await self._branches.get(tenant_id, branch_id) if branch_id else None
        if branch is None:
            branch = await self._branches.default_billing(tenant_id)
        profile = await self._profiles.get(tenant_id)
        name = (profile.legal_name if profile is not None else "") or (
            branch.name if branch is not None else ""
        )
        if branch is not None:
            where = branch.address
            lines = _address_lines(
                where.line1, where.line2, where.city, where.state, where.postal_code
            )
            if profile is not None and profile.legal_name and branch.name != profile.legal_name:
                lines = (branch.name, *lines)
            return Organization(name=name, phone=branch.phone, address=lines)
        where = profile.address if profile is not None else None
        lines = (
            _address_lines(where.line1, where.line2, where.city, where.state, where.postal_code)
            if where is not None
            else ()
        )
        return Organization(name=name, address=lines)


class FormDocuments:
    """Printed forms kept as documents of the order, by `documents`."""

    def __init__(self, documents: DocumentService) -> None:
        self._documents = documents

    async def keep(
        self, tenant_id: UUID, order_id: UUID, kind: str, title: str, data: bytes, *, by: UUID
    ) -> UUID:
        try:
            document = await self._documents.upload(
                tenant_id,
                by,
                owner_type=ORDER_OWNER,
                owner_id=order_id,
                kind=kind,
                title=title,
                data=data,
                content_type="application/pdf",
                page_count=0,
            )
        except ValidationError as error:
            raise ValidationError(
                f"the form could not be filed as document kind {kind}: add it to your document"
                " types or choose another kind in the form's wording settings"
            ) from error
        return document.id

    async def read(self, tenant_id: UUID, document_id: UUID) -> bytes:
        return (await self._documents.download(tenant_id, document_id)).data

    async def retire(self, tenant_id: UUID, document_id: UUID) -> None:
        found = await self._documents.get(tenant_id, document_id)
        if found is not None and found.active:
            await self._documents.set_active(tenant_id, document_id, False)


def insurance_service(session: AsyncSession) -> InsuranceService:
    """An order's insurance on a tenant's session, with `coverage` wired."""
    return InsuranceService(
        SqlInsuranceStore(session),
        SqlOrderStore(session),
        CoveragePolicies(session),
        addresses=OrderDeliveryAddress(session),
    )


class OrderDeliveryAddress:
    """Where an order goes, frozen at completion: the address of its latest delivery
    appointment (`scheduling`), else the address a person chose on the order (the order
    desk), else its contact's address (`contacts`)."""

    def __init__(self, session: AsyncSession) -> None:
        self._schedule = OrderSchedule(session)
        self._people = FormPeople(session)
        self._session = session

    async def delivery_address(self, order: Order) -> str:
        booked = await self._schedule.delivery_address(order)
        if booked:
            return booked
        from connect.modules.orders.infrastructure.desk import SqlDeskStore

        chosen = await SqlDeskStore(self._session).delivery_choice(order.tenant_id, order.id)
        if chosen is not None and chosen.address:
            return chosen.address
        person = await self._people.person(order.tenant_id, order.contact_id)
        return ", ".join(person.address) if person is not None else ""


def form_services(settings: Settings) -> Callable[[AsyncSession], OrderFormService]:
    files = object_store(settings)

    def build(session: AsyncSession) -> OrderFormService:
        return OrderFormService(
            SqlFormStore(session),
            SqlOrderStore(session),
            order_lists(session),
            printer=PillowFormPrinter(),
            files=FormDocuments(document_service(session, files)),
            facts=FormPeople(session),
            insurance=SqlInsuranceStore(session),
        )

    return build


def paperwork_service(session: AsyncSession) -> PaperworkService:
    """An order's paperwork on a tenant's session: what a module's own port is wired to."""
    return PaperworkService(
        SqlPaperworkStore(session),
        SqlOrderStore(session),
        order_lists(session),
        documents=DocumentKnown(session),
        coverage=CoverageFacts(session),
        rules=OrderPaperworkRules(rule_service(session)),
        queue=PaperworkNeedsYou(session),
        links=CmnPaperLinks(SqlCmnStore(session), SqlPaperworkStore(session)),
    )


def order_type_basics(session: AsyncSession) -> OrderTypeService:
    """An order's type setup as the order service reads it (default lines, allowed
    diagnoses), with nothing that needs this process's settings. The full setup, with
    documents, printing and messaging, is `composition/orders/order_types.py`."""
    return OrderTypeService(
        SqlOrderTypeStore(session),
        SqlOrderStore(session),
        order_lists(session),
        approvals=SqlTypeSettings(session),
        branches=TenantBranches(session),
    )


class FormsOnOrder:
    """What the order forms check reads: the forms the order's type requires and those
    printed and signed, from orders' own tables."""

    def __init__(self, session: AsyncSession) -> None:
        self._store = SqlFormStore(session)

    async def missing(self, order: Order) -> tuple[str, ...]:
        templates = await self._store.templates(order.tenant_id)
        if not required_kinds(order, templates):
            return ()
        return forms_missing(
            order, templates, await self._store.of_order(order.tenant_id, order.id)
        )


def _cancellation_fees(session: AsyncSession) -> StatusWatcher:
    """Billing's cancellation fee (`composition/billing/wiring.py` imports this host, so it is
    reached when an order service is built)."""
    from connect.composition.billing.wiring import BillingCancellationFees

    return BillingCancellationFees(session)


class _OrderCheckRuns:
    """orders' `CheckRunRecorder`, wired to `hosts.check_runs` (imported when used: it
    imports this module). Wave 3."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def moved(
        self, order: Order, from_status: OrderStatus, outcome: Outcome, *, by: UUID | None
    ) -> None:
        from connect.composition.checks.runs import OrderMoveRuns

        await OrderMoveRuns(self._session).moved(order, from_status, outcome, by=by)


@cache
def _postal_check() -> AddressCheck | None:
    """The postal address check for the `address_deliverable` order check, from this
    process's settings (the USPS account of `composition/orders/shipping.py`); None: not set up."""
    return build_address_check(load_settings())


def order_service(session: AsyncSession) -> OrderService:
    """The orders on a tenant's session: what a module's own port is wired to. Each
    completion freezes the order's insurance and prices; each order a person makes takes
    the contact's policies. Every save writes its field changes (the order desk's audit);
    a person's change waits for the order's edit lock; a new line takes billing's price;
    completing starts the claim and cancelling writes a note (`composition/orders/desk.py`)."""
    # Imported here: `hosts.orderdesk` imports billing, which imports this module.
    from connect.composition.checks.lists import OrderCustomAndListChecks
    from connect.composition.orders.desk import BillingLinePrices, edit_locks, move_follower

    insurance = insurance_service(session)
    types = order_type_basics(session)
    return OrderService(
        AuditedOrderStore(session),
        order_lists(session),
        sources=CheckSources(
            contacts=ContactFacts(session),
            coverage=CoverageFacts(session),
            documents=DocumentFacts(session),
            payer_checks=OrderPayerChecks(rule_service(session)),
            paperwork=paperwork_service(session),
            schedule=OrderSchedule(session),
            forms=FormsOnOrder(session),
            enrollment=OrderingEnrollment(),
            diagnoses=types,
            safety=OrderCheckSafety(session),
            studio=OrderStudioChecks(session),
            # Wave 2 checks (master prompt v4, workstream 15).
            recalls=OrderRecalls(session),
            checklist=SqlChecklistStore(session),
            setup=OrderSetup(session),
            # Wave 3 H1: order entry to qualification.
            entry=SqlEntryStore(session),
            entry_host=OrderEntryHost(session),
            # Wave 3 fulfilment and delivery checks.
            fulfilment=OrderFulfilmentFacts(session, _postal_check()),
            # Wave 3: the knowledge library's lists, off until a person sets a level.
            custom=OrderCustomAndListChecks(session),
        ),
        branches=TenantBranches(session),
        reopen=BillingReopenGuard(session),
        flow=order_status_flow(session),
        stock=OrderStock(session),
        watchers=(
            OrderPartnerStatus(session),
            insurance,
            move_follower(session),
            _cancellation_fees(session),
        ),
        approvals=SqlTypeSettings(session),
        members=TenantPeople(session),
        new_orders=(insurance,),
        events=OrderEventFanout(SqlOutbox(session), types),
        locks=edit_locks(session),
        pricing=BillingLinePrices(session, automatic=True),
        business=OutboxBusinessEvents(SqlOutbox(session)),
        recorder=_OrderCheckRuns(session),
    )


def order_extras(settings: Settings) -> Callable[[AsyncSession], OrderExtras]:
    """An order's forms, insurance, actions and approval settings on a tenant's session."""
    forms = form_services(settings)

    def build(session: AsyncSession) -> OrderExtras:
        orders = order_service(session)
        return OrderExtras(
            forms=forms(session),
            insurance=insurance_service(session),
            actions=OrderActions(
                orders,
                AuditedOrderStore(session),
                savepoints=SessionSavepoints(session),
                stock=OrderStock(session),
                papers=SqlPaperworkStore(session),
            ),
            approvals=SqlTypeSettings(session),
        )

    return build


def delivery_service(session: AsyncSession) -> DeliveryService:
    """An order's stock and delivery on a tenant's session, with `inventory` wired, and
    the scans a stock item requires before delivery (`hosts.fulfilment`)."""
    return DeliveryService(
        SqlDeliveryStore(session),
        SqlOrderStore(session),
        stock=OrderStock(session),
        scans=fulfilment_gate(session),
    )


def shipment_services(settings: Settings) -> Callable[[AsyncSession], ShipmentService]:
    """An order's shipments on a tenant's session, with this environment's carriers and
    partner (the local fakes on a developer's machine; elsewhere those whose accounts are
    set up, `composition/orders/shipping.py`), labels kept by `documents`, the ship-from address of
    `tenants`, the appointments of `scheduling`, the shipping defaults per order type and
    "Needs you" items through `workqueue`."""
    shipper, partner = build_shipping(settings)
    files = object_store(settings)

    def build(session: AsyncSession) -> ShipmentService:
        return ShipmentService(
            SqlShipmentStore(session),
            SqlOrderStore(session),
            delivery_service(session),
            shipper=shipper,
            fulfilment=partner,
            labels=LabelDocuments(document_service(session, files)),
            ship_from=BranchShipFrom(session),
            documents=DocumentKnown(session),
            schedule=OrderSchedule(session),
            defaults=SqlShippingDefaultsStore(session),
            queue=ShipmentNeedsYou(session),
        )

    return build


def safety_checklist_service(session: AsyncSession) -> SafetyChecklistService:
    """An order's safety checklist (wave 2), kept by orders itself."""
    return SafetyChecklistService(SqlOrderStore(session), SqlChecklistStore(session))


def order_entry_service(session: AsyncSession) -> OrderEntryService:
    """The order entry switches, clinical reviews, disclosures and contract link (wave 3
    H1), audited."""
    return OrderEntryService(
        order_service(session),
        SqlEntryStore(session),
        host=OrderEntryHost(session),
        audit=SqlAuditLog(session),
    )


def build_orders_runtime(settings: Settings) -> OrdersRuntime:
    return OrdersRuntime(
        entry=order_entry_service,
        safety=safety_checklist_service,
        service=order_service,
        paperwork=paperwork_service,
        delivery=delivery_service,
        shipments=shipment_services(settings),
        extras=order_extras(settings),
        addresses=AddressChecks(build_address_check(settings)),
    )
