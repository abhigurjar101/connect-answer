"""What the order use cases need from storage and from the modules around them.

The checks read the contact, the contact's policies and the order's authorizations and
documents. Those records belong to `contacts`, `coverage` and `documents`; the host wires
each port here, so orders imports no other module but `reference`'s types. A payer's own
checks are rule sets kept by `rules`, reached through `PayerChecks`. Status moves are
decided and recorded by the shared `workflows` runtime, reached through `StatusFlow`.
"""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, Protocol
from uuid import UUID

from connect.integrations.ports import ShipAddress
from connect.modules.orders.application.entry_ports import EntryHost, EntryStore
from connect.modules.orders.domain.checks import (
    REGISTRY,
    CheckSetting,
    CheckSettings,
    ContactState,
    Outcome,
    Result,
    SafetySwitches,
    Severity,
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
from connect.modules.orders.domain.orders import (
    Approval,
    Order,
    OrderPurpose,
    OrderStatus,
    StatusMove,
    check_move,
)
from connect.modules.orders.domain.paperwork import (
    Paper,
    PaperMove,
    PaperworkSettings,
    PayerPaperwork,
)
from connect.modules.orders.domain.safety import SafetyChecklist
from connect.modules.orders.domain.shipments import Shipment, ShipmentMove, ShippingDefaults
from connect.modules.reference.domain.lists import ListDef
from connect.platform.common.errors import ConflictError


@dataclass(frozen=True, slots=True)
class OrderFilter:
    """The list filters a person may combine. Empty or None: not filtered."""

    status: OrderStatus | None = None
    order_type: str = ""
    contact_id: UUID | None = None
    branch_id: UUID | None = None
    number: str = ""
    assignee_id: UUID | None = None
    unassigned: bool = False
    approval: Approval | None = None
    purpose: OrderPurpose | None = None
    from_order_id: UUID | None = None
    """Orders made from this one: copies, split children, pickups and exchanges."""
    owner_id: UUID | None = None
    warehouse_id: UUID | None = None
    statuses: tuple[OrderStatus, ...] = ()
    """Any of these statuses (a bucket's), besides `status`."""
    order_types: tuple[str, ...] = ()
    """Any of these order types (a bucket's), besides `order_type`."""
    deleted: bool = False
    """Only deleted drafts. Without it, deleted drafts are left out."""
    prescriber: str = ""
    """Part of the ordering doctor's name, or their NPI."""
    needed_from: str = ""
    needed_to: str = ""
    """The date needed (year-month-day) on or after, and on or before."""
    payer_id: str = ""
    """Orders that bill this payer, at any rank."""


class OrderStore(Protocol):
    async def get(self, tenant_id: UUID, order_id: UUID) -> Order | None:
        """The order with its items and its medical part, opened."""
        ...

    async def lock(self, tenant_id: UUID, order_id: UUID) -> Order | None:
        """The order read fresh, its row held until the transaction ends, so two moves of
        one order are made one after the other."""
        ...

    async def get_many(self, tenant_id: UUID, order_ids: Sequence[UUID]) -> builtins.list[Order]:
        """Ids not found are left out."""
        ...

    async def page(
        self, tenant_id: UUID, where: OrderFilter, *, limit: int, offset: int
    ) -> tuple[builtins.list[Order], int]:
        """Newest first, and how many fit in all."""
        ...

    async def of_contact(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[Order]:
        """Oldest first."""
        ...

    async def not_cancelled(self, tenant_id: UUID) -> builtins.list[Order]:
        """Every order that is not cancelled, oldest first."""
        ...

    async def add(self, order: Order) -> None: ...

    async def save(self, order: Order) -> None:
        """Writes every field, the status among them: only `OrderService` calls it, after
        checking a move."""
        ...

    async def add_move(self, move: StatusMove) -> None: ...

    async def moves(self, tenant_id: UUID, order_id: UUID) -> builtins.list[StatusMove]:
        """Oldest first."""
        ...

    async def next_number(self, tenant_id: UUID) -> str:
        """The next order number, such as `ORD-000042`."""
        ...

    async def repoint(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        """Every order of contact `from_id` now names `to_id`."""
        ...

    async def check_settings(self, tenant_id: UUID) -> builtins.list[CheckSettings]: ...

    async def save_check_settings(self, settings: CheckSettings) -> None: ...


class ListSource(Protocol):
    """The client's lists, for the order type."""

    async def current(self, tenant_id: UUID) -> tuple[ListDef, ...]: ...


class Contacts(Protocol):
    async def state(self, tenant_id: UUID, contact_id: UUID) -> ContactState | None:
        """Whether the contact is there and active, and whether its details are complete.
        None when the organization has no such contact."""
        ...


class Coverage(Protocol):
    async def has_policy(self, tenant_id: UUID, contact_id: UUID, day: date) -> bool:
        """The contact has an insurance policy in force on that day."""
        ...

    async def has_authorization(self, tenant_id: UUID, order_id: UUID, day: date) -> bool:
        """The order has an approved authorization in force on that day."""
        ...

    async def setup_authorized(self, tenant_id: UUID, order_id: UUID, day: date) -> bool:
        """An approved authorization of the order (its own or one linked to it) starts on or
        before the setup day and has not ended by it."""
        ...

    async def primary_payer(self, tenant_id: UUID, contact_id: UUID, day: date) -> str:
        """The payer id of the contact's primary policy in force on that day, or empty."""
        ...


class PayerChecks(Protocol):
    """A payer's own order checks: the current rule set of the kind `payer_checks` (owner
    orders) for the payer and order type, kept by the shared `rules` module."""

    async def checks(
        self, tenant_id: UUID, payer_id: str, order_type: str, status: OrderStatus, day: date
    ) -> tuple[CheckSetting, ...] | None:
        """The checks for orders moving to `status`, or None when no current rule set of
        the payer names that status: then the order type's settings apply."""
        ...


class CheckSafety(Protocol):
    """The organization's two safety switches (locked mandatory checks; payer checks add
    to the type's), kept by the shared `rules` module."""

    async def switches(self, tenant_id: UUID) -> SafetySwitches: ...


class StudioChecks(Protocol):
    """The checks the Check Studio switches on for an order's item codes (HCPCS), kept by
    the shared `rules` module. They add to the order's checks, or raise one's severity."""

    async def extra(
        self, tenant_id: UUID, order: Order, status: OrderStatus, day: date
    ) -> tuple[CheckSetting, ...]: ...


class Documents(Protocol):
    async def kinds(self, tenant_id: UUID, order_id: UUID) -> frozenset[str]:
        """The kinds of the active documents the order owns or is linked to."""
        ...


class PaperworkFacts(Protocol):
    """What the paperwork checks read: orders' own `PaperworkService`."""

    async def missing(self, order: Order, day: date) -> tuple[str, ...]: ...

    async def expiring(self, order: Order, day: date) -> tuple[str, ...]: ...


class PaperworkStore(Protocol):
    async def of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[Paper]:
        """Oldest first, replaced papers included."""
        ...

    async def get(self, tenant_id: UUID, paper_id: UUID) -> Paper | None: ...

    async def lock(self, tenant_id: UUID, paper_id: UUID) -> Paper | None:
        """The paper read fresh, its row held until the transaction ends."""
        ...

    async def add(self, paper: Paper) -> None: ...

    async def save(self, paper: Paper) -> None: ...

    async def add_move(self, move: PaperMove) -> None: ...

    async def moves(self, tenant_id: UUID, paper_id: UUID) -> builtins.list[PaperMove]:
        """Oldest first."""
        ...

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
        """Valid papers, not replaced, whose last day is from `day` to `until`, of orders
        that are not cancelled; the soonest first, and how many in all."""
        ...

    async def past_due(self, tenant_id: UUID, day: date) -> builtins.list[Paper]:
        """Papers kept as valid whose last day is before `day`."""
        ...

    async def settings(self, tenant_id: UUID) -> PaperworkSettings | None: ...

    async def save_settings(self, settings: PaperworkSettings) -> None: ...


class PaperDocuments(Protocol):
    async def exists(self, tenant_id: UUID, document_id: UUID) -> bool:
        """The document is one of the organization's, kept by `documents`."""
        ...


class PaperworkRules(Protocol):
    """A payer's own paperwork: the current rule set of the kind `paperwork_required`
    (owner orders) for the payer and order type, kept by the shared `rules` module."""

    async def paperwork(
        self, tenant_id: UUID, payer_id: str, order_type: str, day: date
    ) -> PayerPaperwork | None: ...


class PaperworkQueue(Protocol):
    """A "Needs you" item for a paper about to expire, kept by the shared `workqueue`."""

    async def raise_expiring(
        self, tenant_id: UUID, order: Order, paper: Paper, summary: str
    ) -> None: ...


class Schedule(Protocol):
    """An order's appointments, kept by the shared `scheduling` module: booked and not
    given up (booked, confirmed, on the way or done)."""

    async def appointment_booked(self, tenant_id: UUID, order_id: UUID) -> bool: ...

    async def delivery_booked(self, tenant_id: UUID, order_id: UUID) -> bool:
        """An appointment of the mode `delivery`."""
        ...

    async def delivery_appointment(
        self, tenant_id: UUID, order_id: UUID, appointment_id: UUID
    ) -> bool:
        """This appointment is a delivery of the order, booked and not given up."""
        ...


class CheckRunRecorder(Protocol):
    """Told of each move with what its checks said (wave 3): `rules` keeps a check run with
    the versions in force. It reads only and changes nothing on the order. The host wires
    it; None keeps nothing."""

    async def moved(
        self,
        order: Order,
        from_status: OrderStatus,
        outcome: Outcome,
        *,
        by: UUID | None,
    ) -> None: ...


class StatusWatcher(Protocol):
    """Told of every status move of an order, in the same transaction, after it is kept
    (wave 7: integrations queues it for an outside system that asked). Orders does not know
    who watches; the host wires them."""

    async def order_moved(
        self, order: Order, from_status: OrderStatus, to_status: OrderStatus
    ) -> None: ...


class Stock(Protocol):
    """Stock for an order's items, kept by the shared `inventory` module (wave 3, step 2).
    Orders never reads inventory's tables, and inventory never imports orders."""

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
        """Hold stock of the inventory item for the order item, or refuse
        (`ConflictError`) when not enough is available."""
        ...

    async def holds(self, tenant_id: UUID, order_id: UUID) -> builtins.list[StockHold]:
        """Everything held for the order, consumed or released, oldest first."""
        ...

    async def release(
        self,
        tenant_id: UUID,
        order_id: UUID,
        *,
        order_item_id: UUID | None,
        by: UUID | None,
        by_module: str,
    ) -> int:
        """Give back what is held (for one item, or all). Returns how many units."""
        ...

    async def consume(
        self, tenant_id: UUID, order_id: UUID, *, by: UUID | None, by_module: str
    ) -> int:
        """The order is delivered: what is held leaves stock. Returns how many units."""
        ...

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
        """Serial units delivered on the order come back into stock, each (serial id,
        location id) at that location. A unit no longer out on the order is left as it is.
        Returns how many came back."""
        ...


class DeliveryAddresses(Protocol):
    """Where an order goes, on one line: its courier delivery's address, else its
    contact's address ("" when none is known)."""

    async def delivery_address(self, order: Order) -> str: ...


class ScanGate(Protocol):
    """What delivery waits for at fulfilment: order items whose stock item has "serial
    required" (or "lot required") switched on and not every unit scanned. Without any
    switch on, nothing (`application/fulfilment.py`)."""

    async def missing(self, order: Order) -> builtins.list[str]:
        """A short line per order item still waiting for a scan."""
        ...


class DeliveryStore(Protocol):
    async def get(self, tenant_id: UUID, order_id: UUID) -> Delivery | None: ...

    async def save(self, delivery: Delivery) -> None: ...


class ShipmentStore(Protocol):
    async def add(self, shipment: Shipment) -> None:
        """A second live shipment for the order, or a tracking number used twice, is
        refused (`ConflictError`)."""
        ...

    async def get(self, tenant_id: UUID, shipment_id: UUID) -> Shipment | None: ...

    async def lock(self, tenant_id: UUID, shipment_id: UUID) -> Shipment | None: ...

    async def save(self, shipment: Shipment) -> None: ...

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[Shipment]:
        """Oldest first."""
        ...

    async def live_for_order(self, tenant_id: UUID, order_id: UUID) -> Shipment | None: ...

    async def to_track(
        self, tenant_id: UUID, asked_before: datetime, max_failures: int
    ) -> builtins.list[Shipment]:
        """Live shipments not asked about since `asked_before`, failing fewer times."""
        ...

    async def add_move(self, move: ShipmentMove) -> None: ...

    async def moves(self, tenant_id: UUID, shipment_id: UUID) -> builtins.list[ShipmentMove]:
        """Oldest first."""
        ...


class LabelFiles(Protocol):
    """A shipping label kept as a document of the order, by the shared `documents`."""

    async def keep(
        self, tenant_id: UUID, order_id: UUID, title: str, data: bytes, *, by: UUID
    ) -> UUID: ...


class ShipFrom(Protocol):
    """Where the organization ships from, kept by `tenants`: the named branch when it has
    a whole address, else the organization's default."""

    async def address(
        self, tenant_id: UUID, branch_id: UUID | None = None
    ) -> ShipAddress | None: ...


class ShippingDefaultsStore(Protocol):
    async def list(self, tenant_id: UUID) -> builtins.list[ShippingDefaults]: ...

    async def save(self, defaults: ShippingDefaults) -> None:
        """Adds or replaces the defaults of the order type."""
        ...

    async def remove(self, tenant_id: UUID, order_type: str) -> bool: ...


class ShipmentQueue(Protocol):
    """A "Needs you" item on the order for a shipment that needs a person (a backorder or
    a hold at the partner, a carrier's exception), kept by the shared `workqueue`."""

    async def raise_exception(self, tenant_id: UUID, shipment: Shipment, summary: str) -> None: ...


class Branches(Protocol):
    async def exists(self, tenant_id: UUID, branch_id: UUID) -> bool: ...


class Members(Protocol):
    """Whether a person is one of the organization's people, asked of `tenants`."""

    async def is_member(self, tenant_id: UUID, user_id: UUID) -> bool: ...


class Savepoints(Protocol):
    """A savepoint in the tenant's transaction: what one order of a bulk action changed is
    undone when that order is refused, and the others are kept."""

    def nested(self) -> AbstractAsyncContextManager[object]: ...


class ApprovalSetup(Protocol):
    """Which order types need an approval before their orders are completed: orders' own
    type settings."""

    async def approval_types(self, tenant_id: UUID) -> frozenset[str]: ...

    async def save_approval(
        self, tenant_id: UUID, order_type: str, required: bool, *, by: UUID, at: datetime
    ) -> None: ...


class NewOrders(Protocol):
    """Told when a person makes an order, or changes whose it is, in the same transaction:
    the order's insurance takes the contact's policies."""

    async def started(self, order: Order, *, by: UUID | None) -> None: ...


# ---- insurance ---------------------------------------------------------------------------


class OrderPolicies(Protocol):
    """The contact's insurance policies, kept by `coverage`."""

    async def options(
        self, tenant_id: UUID, contact_id: UUID, day: date
    ) -> builtins.list[PolicyOption]:
        """The contact's policies in force on that day, in benefit order."""
        ...


class InsuranceStore(Protocol):
    async def of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[OrderPolicy]:
        """By rank."""
        ...

    async def replace(
        self, tenant_id: UUID, order_id: UUID, policies: Sequence[OrderPolicy]
    ) -> None: ...

    async def add_completion(self, completion: Completion) -> None: ...

    async def completions(self, tenant_id: UUID, order_id: UUID) -> builtins.list[Completion]:
        """Newest first."""
        ...


# ---- forms ---------------------------------------------------------------------------------


class FormStore(Protocol):
    async def templates(self, tenant_id: UUID) -> builtins.list[FormTemplate]: ...

    async def save_template(self, template: FormTemplate) -> None: ...

    async def remove_template(self, tenant_id: UUID, order_type: str, kind: str) -> bool:
        """False when there was none."""
        ...

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[OrderForm]:
        """Oldest first, void ones included."""
        ...

    async def lock(self, tenant_id: UUID, form_id: UUID) -> OrderForm | None: ...

    async def add(self, form: OrderForm) -> None: ...

    async def save(self, form: OrderForm) -> None: ...


class FormFacts(Protocol):
    """What a form prints about the contact (from `contacts`) and the organization or the
    order's branch (from `tenants`)."""

    async def person(self, tenant_id: UUID, contact_id: UUID) -> Person | None: ...

    async def organization(self, tenant_id: UUID, branch_id: UUID | None) -> Organization: ...


class FormPrinter(Protocol):
    def pdf(self, sheet: Sheet) -> bytes:
        """The form as a PDF."""
        ...

    def signed(self, printed: bytes, page: SignaturePage) -> bytes:
        """The printed form with the signature page added at the end. Refuses
        (`ValidationError`) a drawing that is not a picture."""
        ...


class FormFiles(Protocol):
    """Printed forms kept as documents of the order, by `documents`."""

    async def keep(
        self, tenant_id: UUID, order_id: UUID, kind: str, title: str, data: bytes, *, by: UUID
    ) -> UUID: ...

    async def read(self, tenant_id: UUID, document_id: UUID) -> bytes: ...

    async def retire(self, tenant_id: UUID, document_id: UUID) -> None:
        """Deactivate the document: it is kept, and no longer counts."""
        ...


class FormsFacts(Protocol):
    """What the order forms check reads: orders' own `OrderFormService`."""

    async def missing(self, order: Order) -> tuple[str, ...]: ...


class DiagnosisRules(Protocol):
    """An order type's diagnosis rule (any, warn or limit) and the codes it allows,
    compared without the dot; orders' own type setup."""

    async def rule(self, tenant_id: UUID, order_type: str) -> tuple[str, frozenset[str]]: ...


class Enrollment(Protocol):
    """What the PECOS check reads: whether CMS's Order and Referring data lists an NPI for
    equipment. The host wires the public data; only the NPI goes out."""

    async def enrolled(self, npi: str) -> bool | None:
        """None when the data is switched off or could not be reached."""
        ...


class Recalls(Protocol):
    """What the recall check reads: the possible FDA recalls of the units held for or
    delivered on the order. The host matches inventory's units against the knowledge
    library's recall list (`domain.safety.match_recalls`)."""

    async def recalled(self, order: Order) -> tuple[str, ...] | None:
        """Plain words per possible recall (empty: none). None when the recall list could
        not be read."""
        ...


class ChecklistStore(Protocol):
    """The orders' safety checklists, kept by orders itself."""

    async def get(self, tenant_id: UUID, order_id: UUID) -> SafetyChecklist | None: ...

    async def save(self, checklist: SafetyChecklist) -> None: ...


class SetupFacts(Protocol):
    """Healthcare Core readiness for "setup missing", kept by `tenants`. The host says
    whether the organization is medical; outside healthcare the check is never shown."""

    async def default(self, tenant_id: UUID) -> Severity | None:
        """The severity `healthcare_setup` runs at when no setting names it: warning by
        default for a medical organization (or what the Check Studio set), None outside
        healthcare or when switched off."""
        ...

    async def medical(self, tenant_id: UUID) -> bool: ...

    async def missing(self, order: Order) -> tuple[str, ...]:
        """The setup the order needs that is missing, in words (empty: none)."""
        ...


class FulfilmentFacts(Protocol):
    """What the wave 3 fulfilment and delivery checks read of an order, gathered by the
    host from `inventory`, `scheduling`, `documents`, `contacts` and orders' own delivery.
    Ids and words only."""

    async def stock_unheld(self, order: Order) -> tuple[str, ...]: ...

    async def equipment_mismatch(self, order: Order) -> tuple[str, ...]: ...

    async def address_gaps(self, order: Order) -> tuple[str, ...]: ...

    async def postal_gaps(self, order: Order) -> tuple[str, ...] | None:
        """What the postal service says is wrong with the delivery address (empty:
        confirmed). None when no postal account is set up."""
        ...

    async def appointment_confirmed(self, order: Order) -> bool: ...

    async def delivery_proof(self, order: Order) -> bool: ...

    async def continued_use_received(self, order: Order) -> Mapping[str, date]:
        """The latest day a document of each kind arrived on the order."""
        ...


class CustomChecks(Protocol):
    """The organization's approved custom checks (kept by `rules`), as order check
    results. `status` names the move: only the checks that name it as theirs run (None:
    every check that applies, for showing)."""

    async def results(self, order: Order, status: OrderStatus | None) -> tuple[Result, ...]: ...


@dataclass(frozen=True, slots=True)
class CheckSources:
    """Where the checks read from. One that is None makes its checks fail with "not
    connected", never pass."""

    contacts: Contacts | None = None
    coverage: Coverage | None = None
    documents: Documents | None = None
    payer_checks: PayerChecks | None = None
    """None: every order uses its type's settings."""
    paperwork: PaperworkFacts | None = None
    schedule: Schedule | None = None
    forms: FormsFacts | None = None
    enrollment: Enrollment | None = None
    """For the PECOS check."""
    diagnoses: DiagnosisRules | None = None
    """The order type's allowed diagnoses, for `diagnoses_allowed` and the limit on saving
    the medical part."""
    safety: CheckSafety | None = None
    """None: today's behavior (no lock; a payer's list replaces the type's)."""
    studio: StudioChecks | None = None
    """None: no Check Studio choices by item code."""
    recalls: Recalls | None = None
    checklist: ChecklistStore | None = None
    """For the home safety, setup and education checks."""
    setup: SetupFacts | None = None
    """None: `healthcare_setup` is never shown (as outside healthcare)."""
    custom: CustomChecks | None = None
    """None: approved custom checks are shown in the effective configuration only."""
    # Wave 3 H1: order entry to qualification (`entry_ports.py`).
    entry: EntryStore | None = None
    """The order entry switches, clinical reviews and disclosures. None: every switch off,
    and the checks that read them are "not connected"."""
    entry_host: EntryHost | None = None
    """What the order entry checks read from other modules. None: "not connected"."""
    fulfilment: FulfilmentFacts | None = None
    """For the wave 3 fulfilment and delivery checks; None: they fail "not connected"."""


class ReopenGuard(Protocol):
    """Asked before a completed order is reopened. The host wires billing's guard, which
    says no while a claim still bills the order; without one nothing forbids it."""

    async def refuses(self, tenant_id: UUID, order: Order) -> str:
        """Why the order may not be reopened, or empty when it may."""
        ...


class AllowReopen:
    async def refuses(self, tenant_id: UUID, order: Order) -> str:
        return ""


MoveOrigin = Literal["person", "employee", "timer"]
"""Who moves an order: a person, an AI employee (the module that runs it), or a timer."""

CHECK_NAMES: tuple[str, ...] = tuple(check.key for check in REGISTRY)
"""Every order check, by name: what a status move may name."""


class StatusChecks(Protocol):
    """What orders runs before a status move: the reopen guard, then the order checks the
    move names."""

    async def refusal(self, names: tuple[str, ...]) -> str:
        """Why the move may not be made, or empty when it may."""
        ...


class StatusFlow(Protocol):
    """Where an order's status moves are decided and recorded: the shared `workflows`
    runtime, wired by the host. It checks the move against the order workflow (allowed,
    who may make it, not frozen, the reason), runs the checks through `checks`, and writes
    its own history line."""

    async def start(
        self, tenant_id: UUID, order: Order, *, by: UUID | None, by_module: str
    ) -> None:
        """The order's place in the workflow, at its status, when the order is made."""
        ...

    async def move(
        self,
        tenant_id: UUID,
        order: Order,
        to: OrderStatus,
        *,
        by: UUID | None,
        by_module: str,
        origin: MoveOrigin,
        reason: str,
        checks: StatusChecks,
    ) -> str:
        """The reason, cleaned, when the move may be made; otherwise a `ConflictError` or
        `ValidationError` that says why."""
        ...


class TableFlow:
    """Without the runtime (a module's own tests), the table in `MOVES` decides, as before
    wave 2, step 4, and every check may run."""

    async def start(
        self, tenant_id: UUID, order: Order, *, by: UUID | None, by_module: str
    ) -> None:
        return None

    async def move(
        self,
        tenant_id: UUID,
        order: Order,
        to: OrderStatus,
        *,
        by: UUID | None,
        by_module: str,
        origin: MoveOrigin,
        reason: str,
        checks: StatusChecks,
    ) -> str:
        cleaned = check_move(order.status, to, reason)
        refused = await checks.refusal(CHECK_NAMES)
        if refused:
            raise ConflictError(refused)
        return cleaned
