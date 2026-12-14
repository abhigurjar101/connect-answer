"""What the intake use cases need from storage and from the outside world."""

from __future__ import annotations

import builtins
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal, Protocol, runtime_checkable
from uuid import UUID

from connect.integrations.ports import (
    DeliveryState,
    DmeSystem,
    DocumentReader,
    EligibilityAnswer,
    EligibilityCheck,
    EmailSender,
    EmailWithAttachment,
    FaxSender,
    FieldReader,
    NpiRegistry,
    OutboundVoice,
    PageEditor,
    PageImages,
    PageSorter,
    PaymentPort,
    PractitionerEnrollment,
    PriorAuthorization,
    SameOrSimilarCheck,
    UsageData,
)
from connect.modules.contacts.domain.people import ChannelConsent, PatientProfile, Person
from connect.modules.coverage.domain.eligibility import EligibilityResult
from connect.modules.coverage.domain.policies import ListSaved, Policy
from connect.modules.documents.domain.documents import Document as FileDocument
from connect.modules.documents.domain.documents import Version
from connect.modules.intake.domain.accuracy import AccuracySettings
from connect.modules.intake.domain.authorization import AuthLogLine, Authorization, PacketCover
from connect.modules.intake.domain.branch_choice import BranchOffice
from connect.modules.intake.domain.calls import (
    CallPurpose,
    Delivered,
    FieldDef,
    Proposed,
    Turn,
)
from connect.modules.intake.domain.card_payments import CardArrangement, CardStart
from connect.modules.intake.domain.case import (
    Activity,
    Case,
    Fax,
    NeedsYou,
    Note,
    OutsideAction,
)
from connect.modules.intake.domain.catalogue import CatalogueItem
from connect.modules.intake.domain.configured_checks import ConfiguredResults
from connect.modules.intake.domain.connections import Connections
from connect.modules.intake.domain.directory import Doctor, Facility
from connect.modules.intake.domain.forms import OrderStatusForm
from connect.modules.intake.domain.lcd import Lcd
from connect.modules.intake.domain.lists import Option
from connect.modules.intake.domain.messages import SentMessage
from connect.modules.intake.domain.orders import Order
from connect.modules.intake.domain.pages import FaxVersion
from connect.modules.intake.domain.paperwork import Signature
from connect.modules.intake.domain.process import AgentStanding
from connect.modules.intake.domain.rules import Branch, FeeLine, Payer, RuleSet
from connect.modules.intake.domain.setup import Appointment, Payment
from connect.modules.intake.domain.templates import MessageKind, Template
from connect.modules.intake.domain.workflow import Settings, Stage
from connect.modules.messaging.domain.messages import Message as SharedMessage
from connect.modules.messaging.domain.messages import Outgoing
from connect.modules.messaging.domain.templates import Template as SharedTemplate
from connect.modules.orders.domain.orders import Order as SharedOrder
from connect.modules.orders.domain.orders import OrderStatus
from connect.modules.reference.domain.hcpcs import HcpcsCode
from connect.modules.rules.domain.rules import Actor as RuleActor
from connect.modules.rules.domain.rules import RuleSet as SharedRuleSet
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.modules.workqueue.domain.work import Note as WorkNote


@dataclass(frozen=True, slots=True)
class IntakeAgent:
    """The Intake employee for one tenant."""

    tenant_id: UUID
    hired_at: datetime
    hired_by: UUID
    settings: Settings
    branch: Branch
    inbox_checked_at: datetime | None = None
    """Email up to this time has been looked at for faxes."""


@dataclass(frozen=True, slots=True)
class LinkGuard:
    """What the patient links of one order have been used for: the wrong dates of birth
    given, and whether the feedback was sent."""

    tenant_id: UUID
    case_id: UUID
    wrong: int = 0
    """Wrong tries since the last right one or the last timed lock."""
    today: int = 0
    """Wrong tries in the day that began at `day_started`."""
    day_started: datetime | None = None
    locked_until: datetime | None = None
    """A timed lock after a few wrong tries in a row."""
    blocked: bool = False
    """Too many wrong tries in a day: locked until staff send a new link."""
    feedback_at: datetime | None = None
    """When the patient rated the setup. A rating is taken once."""


@dataclass(frozen=True, slots=True)
class OpportunityRule:
    """A diagnosis that suggests another product the patient may qualify for."""

    icd_prefix: str
    suggestion: str


@dataclass(frozen=True, slots=True)
class Opportunity:
    id: UUID
    tenant_id: UUID
    case_id: UUID
    patient_id: UUID
    suggestion: str
    created_at: datetime
    dismissed: bool = False


class RecipientCheck(Protocol):
    """The organization's recipient check before patient data leaves (kept by `messaging`,
    off for every organization until an administrator switches it on)."""

    async def strict(self, tenant_id: UUID) -> bool:
        """Whether the check is on: a number only read from a fax, even at high confidence,
        then waits for a person before patient data is faxed to it."""
        ...

    async def confirmed(self, tenant_id: UUID, channel: str, address: str) -> bool:
        """Whether a person of the organization confirmed this recipient."""
        ...


class AccuracyStore(Protocol):
    """An organization's accuracy switches (`intake_accuracy`, t_0088). None: no row kept,
    so today's behavior applies."""

    async def get(self, tenant_id: UUID) -> AccuracySettings | None: ...

    async def save(
        self, tenant_id: UUID, settings: AccuracySettings, *, at: datetime, by: UUID | None
    ) -> None: ...


class RxRequirements(Protocol):
    """The payer's approved prescription rules (`rules`' `rx_requirements`, wave 3): each
    checklist item's level, `required` or `warn`. None when the organization's switch is off
    or no rule set fits: the fixed checklist applies."""

    async def levels(
        self, tenant_id: UUID, payer_id: str, patient_id: UUID | None
    ) -> Mapping[str, str] | None: ...


class PayerClasses(Protocol):
    """GF1: the class of a payer as rules read it, kept by `coverage`: the class of the
    payer's plan the policy names first, then the payer's own, then the default from the
    payer record. Empty: not known."""

    async def class_of(self, tenant_id: UUID, payer_id: str, plan_number: str) -> str: ...


@dataclass(frozen=True, slots=True)
class CasePayer:
    """The payer Intake matched on the case (its payer resolution), with the name and
    member id as read. A fallback for the configured checks when the patient has no policy
    on file. Patient data: never logged."""

    payer_id: str
    name: str = ""
    member_id: str = field(default="", repr=False)


class ConfiguredChecks(Protocol):
    """GF11: the checks the organization configures for its orders, run read only on one
    order as its next completion would run them: the order type's and the payer's order
    checks, the Check Studio's, the approved custom checks and the knowledge list checks,
    each with its severity, its source and the facts it read. Kept by `orders` and `rules`;
    nothing is written and the order is not moved. The host wires it
    (`composition/intake/configured_checks.py`).

    `payer`: the case's own payer. Used only when the patient has no insurance policy on
    file at all (a patient Intake just added from a fax): then the checks read it as the
    order's payer. A patient with a policy on file is read from the policy, as before;
    nothing is written to coverage."""

    async def run(
        self, tenant_id: UUID, order_id: UUID, *, payer: CasePayer | None = None
    ) -> ConfiguredResults: ...


HandoverState = Literal["done", "person", "off", "failed"]
"""GF15: what one order-system step came to. `person`: only a person can settle it (a
partial or several-patient match, a field the client's map needs and the record lacks);
`off`: switched off for the organization, not offered by its system, or no system
connected; `failed`: the system did not answer or refused."""


@dataclass(frozen=True, slots=True)
class HandoverPatient:
    """Our patient, to find or add in the client's order system. Patient data: never
    logged."""

    patient_id: UUID
    first_name: str = field(repr=False)
    last_name: str = field(repr=False)
    birth_date: str = field(repr=False)
    member_id: str = field(default="", repr=False)
    payer_id: str = ""
    values: Mapping[str, str] = field(default_factory=dict[str, str], repr=False)
    """Further neutral fields (`patient.phone`, `patient.zip`) the client's field map may
    send."""


@dataclass(frozen=True, slots=True)
class HandoverFile:
    """One of the order's documents, cut to this patient's pages."""

    document_id: UUID
    """Stable for the same document of the same case, so a re-run never files it twice."""
    name: str
    content_type: str
    data: bytes = field(repr=False)
    kind: str = ""
    folder: str = ""


@dataclass(frozen=True, slots=True)
class HandoverStep:
    state: HandoverState
    external_id: str = ""
    already: bool = False
    """Done before (the same key or a record already linked): nothing new was made."""
    created: bool = False
    """For a patient: added now, not found."""
    problem: str = ""
    """Why it did not go through, in our own words. No patient data."""


class OrderSystemSteps(Protocol):
    """GF15: the client's order system's patient and document steps, for a hand-over that
    gives the patient (and the documents) rather than the whole order. Kept by
    `integrations` (GF16's `EmrService`: per-organization switches, external ids, the
    history, a "Needs you" item of its own for a step a person must do); the host wires it
    (`composition/intake/order_system.py`). Each step is asked with a key built from the case, so
    asking again never adds a second patient or files a document twice."""

    async def ensure_patient(
        self, tenant_id: UUID, patient: HandoverPatient, *, key: str
    ) -> HandoverStep: ...

    async def upload_document(
        self, tenant_id: UUID, patient_id: UUID, file: HandoverFile, *, key: str
    ) -> HandoverStep: ...


class ListValues(Protocol):
    """A client's own values for Intake's dropdown lists. The shared `reference` module
    keeps them; the host wires it here with the owners "intake", "directory" and
    "coverage", whose doctor, facility and payer type lists Intake's screens still show."""

    async def overrides(self, tenant_id: UUID) -> dict[str, tuple[Option, ...]]:
        """The lists this client changed, by list key."""
        ...

    async def save(self, tenant_id: UUID, key: str, options: Sequence[Option]) -> None:
        """Replace a list's values. Refuses a list that does not exist and values that
        break the list rules (`ValidationError`)."""
        ...

    async def reset(self, tenant_id: UUID, key: str) -> None:
        """Go back to the values the list starts with."""
        ...


class BillingBranch(Protocol):
    """The organization's default branch for billing, kept by the `tenants` module. The
    host wires it here. A value the branch has is used in place of Intake's own setting;
    an empty one leaves Intake's setting as it is."""

    async def default_billing(self, tenant_id: UUID) -> Branch | None:
        """The active default branch for billing: its name, NPI and tax id (digits only),
        each empty when the branch has none. None when no branch is the default."""
        ...


@runtime_checkable
class BranchOffices(Protocol):
    """The organization's branches with their place, for choosing the branch nearest the
    patient, kept by `tenants`. The host's `BillingBranch` also implements this; one that
    does not leaves every order on the default branch."""

    async def offices(self, tenant_id: UUID) -> Sequence[BranchOffice]:
        """Every branch, active or not, with its zip code and state."""
        ...

    async def billing_for(self, tenant_id: UUID, branch_id: UUID) -> Branch | None:
        """One branch's billing identity, as `default_billing` gives the default one. None
        when the branch is not the organization's or is not active."""
        ...


class Catalogue(Protocol):
    """The client's item catalogue (the inventory items), kept by `inventory`. The host
    wires it; None means no catalogue, and lines show as not matched."""

    async def items_for(self, tenant_id: UUID, codes: Sequence[str]) -> Sequence[CatalogueItem]:
        """Every item, active or not, billed under one of these HCPCS codes."""
        ...

    async def search(self, tenant_id: UUID, text: str, *, limit: int) -> Sequence[CatalogueItem]:
        """Items whose code, name or billing code holds the text."""
        ...


class Directory(Protocol):
    """The client's doctors and facilities, kept by the shared `directory` module (a
    doctor is one of its people, a facility one of its places). The host wires its
    service here. Intake keeps an entry's id on its cases and orders (`doctor_id`,
    `facility_id`); no database key joins the two modules' tables."""

    async def people(
        self,
        tenant_id: UUID,
        *,
        query: str = "",
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Doctor], int]:
        """One page of the doctors that fit the search, by last name, and how many fit in
        all. Inactive doctors only when asked for."""
        ...

    async def person(self, tenant_id: UUID, person_id: UUID) -> Doctor | None: ...

    async def people_like(
        self, tenant_id: UUID, *, npi: str, phone: str, fax: str
    ) -> builtins.list[Doctor]:
        """Doctors, active or not, with this NPI, phone or fax. An empty value matches
        nothing."""
        ...

    async def add_person(self, tenant_id: UUID, by: UUID, person: Doctor) -> Doctor:
        """A person adds a doctor, checked against the lists and for a second entry."""
        ...

    async def change_person(
        self, tenant_id: UUID, by: UUID, person_id: UUID, person: Doctor
    ) -> Doctor: ...

    async def set_person_active(
        self, tenant_id: UUID, by: UUID, person_id: UUID, active: bool
    ) -> Doctor: ...

    async def record_person(self, person: Doctor) -> None:
        """Intake adds a doctor it found on a fax."""
        ...

    async def update_numbers(
        self, tenant_id: UUID, by: UUID, person_id: UUID, *, phone: str, fax: str
    ) -> Doctor:
        """A person confirmed the numbers on a fax. An empty number keeps the saved one."""
        ...

    async def places(
        self,
        tenant_id: UUID,
        *,
        query: str = "",
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Facility], int]: ...

    async def place(self, tenant_id: UUID, place_id: UUID) -> Facility | None: ...

    async def places_like(
        self, tenant_id: UUID, *, npi: str, name: str, fax: str
    ) -> builtins.list[Facility]:
        """Facilities, active or not, with this NPI, this name (any case) or this fax."""
        ...

    async def add_place(self, tenant_id: UUID, by: UUID, place: Facility) -> Facility: ...

    async def change_place(
        self, tenant_id: UUID, by: UUID, place_id: UUID, place: Facility
    ) -> Facility: ...

    async def set_place_active(
        self, tenant_id: UUID, by: UUID, place_id: UUID, active: bool
    ) -> Facility: ...

    async def record_place(self, place: Facility) -> None:
        """Intake adds a facility it found on a fax."""
        ...


class Payers(Protocol):
    """The client's payers, kept by the shared `coverage` module. The host wires its payer
    service here. Intake keeps a payer's id on its cases, orders and authorizations
    (`payer_id`); no database key joins the two modules' tables."""

    async def all(self, tenant_id: UUID) -> builtins.list[Payer]:
        """Every payer, active or not, by name. Only active ones are matched to a fax."""
        ...

    async def replace_all(self, tenant_id: UUID, payers: Sequence[Payer]) -> builtins.list[Payer]:
        """Save the whole list, as the settings page sends it, cleaned and checked. A payer
        ID listed twice, a bad number or route is refused (`ValidationError`)."""
        ...


class Contacts(Protocol):
    """The people a client serves, kept by the shared `contacts` module: a patient is a
    contact (decision W1). The host wires its contact service here. Intake keeps a contact's
    id on its cases, orders and opportunities (`patient_id`); no database key joins the two
    modules' tables. A merged contact's id reads as the one it was merged into."""

    async def candidates(
        self, tenant_id: UUID, *, names: Sequence[str], dob: str
    ) -> builtins.list[Person]:
        """Contacts born on `dob` with one of these names as first or last name."""
        ...

    async def search(
        self,
        tenant_id: UUID,
        *,
        query: str = "",
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Person], int]:
        """One page of contacts found by their sealed fingerprints: a date is a date of
        birth, each other word a first or last name. The order board's search uses it."""
        ...

    async def get(self, tenant_id: UUID, contact_id: UUID) -> Person | None: ...

    async def record(self, person: Person) -> None:
        """Intake adds a person it read from a fax, after matching found no one."""
        ...

    async def update(self, person: Person) -> None:
        """Intake saves a person it read and changed by its own rules."""
        ...

    async def consent(self, tenant_id: UUID, contact_id: UUID) -> ChannelConsent: ...

    async def save_consent(
        self, tenant_id: UUID, contact_id: UUID, consent: ChannelConsent
    ) -> None: ...


class PatientProfiles(Protocol):
    """The medical part of a patient, kept apart by `contacts` (its patient profile)."""

    async def get(self, tenant_id: UUID, contact_id: UUID) -> PatientProfile | None: ...

    async def save(self, profile: PatientProfile) -> None: ...

    async def with_member(self, tenant_id: UUID, member_id: str) -> builtins.list[UUID]:
        """The contacts whose profile carries this member id."""
        ...


class Policies(Protocol):
    """A patient's insurance policies, kept by the shared `coverage` module since wave 1,
    step 6. The host wires its policy service here. Self pay is not a policy: Intake keeps
    that choice in the patient profile, as before."""

    async def of_contact(
        self, tenant_id: UUID, contact_id: UUID, *, include_inactive: bool = False
    ) -> builtins.list[Policy]:
        """The person's active policies in benefit order."""
        ...

    async def replace_for_contact(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        policies: Sequence[Policy],
        *,
        by: UUID | None = None,
        moving: bool = False,
    ) -> ListSaved:
        """The person's whole list, as the patient screen saves it. Two policies of one
        order whose dates overlap are refused (`ConflictError`); with `moving`, policies
        moved from the patient record as they were are not checked."""
        ...

    async def with_member(self, tenant_id: UUID, member_id: str) -> builtins.list[UUID]:
        """The people with an active policy carrying this member id."""
        ...


class EligibilityResults(Protocol):
    """The stored results of eligibility checks, kept by `coverage` since wave 1, step 6.
    Intake makes the check itself through the `EligibilityCheck` port and keeps here what
    came back; a case points at its result."""

    async def record(self, result: EligibilityResult) -> None: ...

    async def get_many(
        self, tenant_id: UUID, result_ids: Sequence[UUID]
    ) -> builtins.list[EligibilityResult]: ...


@dataclass(frozen=True, slots=True)
class EligibilityAsk:
    """What Intake asks of an eligibility check for its case. Holds patient data."""

    payer_id: str
    """The client's payer."""
    member_id: str
    first_name: str
    last_name: str
    birth_date: str
    provider_npi: str
    case_id: UUID
    contact_id: UUID | None = None


OutcomeState = Literal["answered", "pending", "not_found", "failed", "needs_person", "rejected"]


@dataclass(frozen=True, slots=True)
class EligibilityOutcome:
    """How a check came out. `answered` carries the payer's answer and code's decision
    (`clear`, and the reasons that did not hold); `pending` is still with the payer or
    waits for the call budget; `needs_person` cannot be asked this way (`detail` says
    why); `rejected` was refused as sent (`detail` gives the payer's code in plain words),
    and is not asked again unchanged."""

    state: OutcomeState
    answer: EligibilityAnswer | None = None
    clear: bool = False
    reasons: tuple[str, ...] = ()
    check_id: UUID | None = None
    detail: str = ""
    facts: Mapping[str, object] = field(default_factory=dict[str, object])
    """Coverage's named eligibility facts for the check (`eligibility.covered`, ...), for
    Intake's own conditions. Empty when there is no answer."""


class EligibilityChecks(Protocol):
    """Eligibility checks kept by `coverage`, with its payer rules, call budget, meter and
    decision. The host wires coverage's checks here. When it is not wired, Intake asks
    the `EligibilityCheck` port in `Outside` as before. Raises `NotConnected` when no
    provider is connected."""

    async def check(self, tenant_id: UUID, ask: EligibilityAsk) -> EligibilityOutcome: ...


@runtime_checkable
class EligibilityNotes(Protocol):
    """The insurance verification note coverage writes from a check, by code. The host's
    eligibility checks give it; Intake saves it on the case at Automatic, or when a person
    approves the eligibility step at Suggest. Empty when the check has none."""

    async def verification_note(self, tenant_id: UUID, check_id: UUID) -> str: ...


class Authorizations(Protocol):
    """An order's prior authorizations and their log, kept by `coverage` since wave 1,
    step 6. The host wires its authorization service here. A status the move table does
    not allow from the kept one is refused on save (`ValidationError`)."""

    async def for_case(self, tenant_id: UUID, case_id: UUID) -> builtins.list[Authorization]:
        """Every authorization of an order's case, oldest first."""
        ...

    async def save(self, authorization: Authorization) -> None:
        """Add an authorization or change one already kept."""
        ...

    async def approved(self, tenant_id: UUID) -> builtins.list[Authorization]:
        """Every approved authorization with an end date, for the compliance monitor."""
        ...

    async def add_log(self, line: AuthLogLine) -> None: ...

    async def log_for_case(self, tenant_id: UUID, case_id: UUID) -> builtins.list[AuthLogLine]:
        """Every log line of an order's authorizations, newest first."""
        ...


class Documents(Protocol):
    """The file part of a fax, kept by the shared `documents` module since wave 1, step 7:
    each fax is a document with the fax's own id, and its page versions are the document's.
    The host wires the document service here. Intake still writes and reads the bytes in
    its file store; the document keeps their key."""

    async def record(self, document: FileDocument) -> None: ...

    async def get_many(
        self, tenant_id: UUID, document_ids: Sequence[UUID]
    ) -> builtins.list[FileDocument]: ...

    async def point_at(
        self,
        tenant_id: UUID,
        document_id: UUID,
        *,
        storage_key: str,
        content_type: str,
        page_count: int,
        version: int,
    ) -> None:
        """The document now uses another of its files."""
        ...

    async def versions(self, tenant_id: UUID, document_id: UUID) -> builtins.list[Version]:
        """Every recorded version, oldest first."""
        ...

    async def add_version(self, version: Version) -> None:
        """Versions are only added (`ConflictError` for a number already kept)."""
        ...

    async def open_version(
        self, tenant_id: UUID, document_id: UUID, number: int, *, by: UUID | None, via: str
    ) -> Version:
        """One version, to show its pages. A version from before a redaction needs
        `documents.originals.see` (`PermissionDeniedError` without it) and is audited."""
        ...

    async def index_words(
        self, tenant_id: UUID, document_id: UUID, version: int, pages: Sequence[str]
    ) -> None:
        """The words read on each page of the version in force, kept as the document's
        search index (3 December 2026). A later version replaces it."""
        ...


class FaxRotation(Protocol):
    """Automatic assignment by shift, kept by the work queue (3 December 2026): who a new
    fax goes to while a person has the rotation running, or None."""

    async def give_new(self, tenant_id: UUID, fax_id: UUID) -> UUID | None: ...


class Orders(Protocol):
    """A patient's orders and their items, kept by the shared `orders` module since wave 1,
    step 8. The host wires the order service here. Intake's store keeps, in its own
    `intake_order_facts`, what only Intake uses of an order (new setup or resupply, the
    signed date, the payer, the authorization number and end date, the Same or Similar
    finding); the rest, the sealed medical part included, is the shared order. A status is
    changed only through `move`, which keeps its history."""

    async def record(self, order: SharedOrder, *, by_module: str) -> None:
        """Keep a new order, with its number and the first line of its history."""
        ...

    async def update(self, order: SharedOrder) -> None:
        """Save what changed on the order. The status is kept as it is."""
        ...

    async def move(
        self,
        tenant_id: UUID,
        order_id: UUID,
        to: OrderStatus,
        *,
        by_module: str = "",
        reason: str = "",
        run_checks: bool = True,
    ) -> object:
        """Move the order's status, by the move table, with a history line."""
        ...

    async def get(self, tenant_id: UUID, order_id: UUID) -> SharedOrder | None: ...

    async def get_many(
        self, tenant_id: UUID, order_ids: Sequence[UUID]
    ) -> builtins.list[SharedOrder]: ...

    async def of_contact(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[SharedOrder]:
        """Oldest first."""
        ...

    async def not_cancelled(self, tenant_id: UUID) -> builtins.list[SharedOrder]:
        """Oldest first."""
        ...

    async def next_number(self, tenant_id: UUID) -> str:
        """The next order number. Orders own the series Intake used (`ORD-000042`)."""
        ...


class WorkQueue(Protocol):
    """Intake's "Needs you" items, its notes and the marks of what it took from the mailbox,
    kept by the shared `workqueue` module since wave 1, step 9. The host wires the work queue
    service here. An item names its case as the record (`intake_case`) and Intake as the
    module that raised it; Intake settles it itself. A note names its case the same way."""

    async def raise_item(self, item: WorkItem) -> None: ...

    async def get_item(self, tenant_id: UUID, item_id: UUID) -> WorkItem | None: ...

    async def update_item(self, item: WorkItem) -> None:
        """Save the item's state, assignee and resolution."""
        ...

    async def module_items(
        self,
        tenant_id: UUID,
        *,
        module: str,
        open_only: bool = True,
        record_type: str | None = None,
        record_id: UUID | None = None,
    ) -> builtins.list[WorkItem]:
        """The items a module raised, oldest first."""
        ...

    async def record_note(self, note: WorkNote) -> None: ...

    async def get_note(self, tenant_id: UUID, note_id: UUID) -> WorkNote | None: ...

    async def update_note(self, note: WorkNote) -> None:
        """Save the note's state, assignee and date needed. Its text is never changed."""
        ...

    async def module_notes(
        self,
        tenant_id: UUID,
        *,
        record_type: str,
        record_id: UUID | None = None,
        open_only: bool = False,
    ) -> builtins.list[WorkNote]:
        """Newest first."""
        ...

    async def seen(self, tenant_id: UUID, keys: Sequence[str]) -> bool: ...

    async def mark_seen(
        self,
        tenant_id: UUID,
        keys: Sequence[str],
        record_type: str,
        record_id: UUID,
        by: UUID | None = None,
    ) -> None: ...


class Rules(Protocol):
    """Intake's qualification rule sets, kept by the shared `rules` module since wave 2,
    step 2, as two kinds Intake registers (see `domain/rules.py`). The host wires the rule
    service here. Saving on Intake's Rules screen is a person approving a new version from
    today, as saving there always made it apply at once; a draft an AI employee proposes
    waits for a person on the rules routes."""

    async def current(
        self, tenant_id: UUID, owner: str, kind: str, on: date | None = None
    ) -> builtins.list[SharedRuleSet]:
        """Every scope's version that applies on that day (today by default)."""
        ...

    async def listed(self, tenant_id: UUID, owner: str, kind: str) -> builtins.list[SharedRuleSet]:
        """Every approved and retired version."""
        ...

    async def resolve(
        self,
        tenant_id: UUID,
        owner: str,
        kind: str,
        scope: Mapping[str, object],
        on: date | None = None,
    ) -> SharedRuleSet | None:
        """The most specific approved set that fits the scope on that day, or None. Intake
        asks it for the client's process (the kind `process`)."""
        ...

    async def get(self, tenant_id: UUID, rule_set_id: UUID) -> SharedRuleSet | None:
        """One version of any state, or None when it is not this organization's."""
        ...

    async def page(
        self,
        tenant_id: UUID,
        *,
        owner: str = "",
        kind: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[SharedRuleSet], int]:
        """Versions of every state, last changed first, and how many there are."""
        ...

    async def approve_now(
        self,
        tenant_id: UUID,
        actor: RuleActor,
        owner: str,
        kind: str,
        scope: Mapping[str, object],
        body: Mapping[str, Any],
        *,
        name: str = "",
        note: str = "",
    ) -> SharedRuleSet: ...

    async def draft(
        self,
        tenant_id: UUID,
        actor: RuleActor,
        owner: str,
        kind: str,
        scope: Mapping[str, object],
        body: Mapping[str, Any],
        *,
        name: str = "",
        effective_from: date | None = None,
        note: str = "",
    ) -> SharedRuleSet:
        """A new draft, the next version of its scope. It applies only once a person
        approves it on the rules screens."""
        ...


class CaseStages(Protocol):
    """Each case stage change, mirrored as a move in the shared `workflows` runtime, with
    its history. Intake's engine still decides its stages; the mirror only records them. A
    mirror that fails logs it and returns: it never stops Intake."""

    async def started(self, case: Case) -> None:
        """A new case, at its first stage."""
        ...

    async def moved(self, case: Case, from_stage: Stage) -> None:
        """The case left `from_stage` for `case.stage`."""
        ...


class OrderPaperwork(Protocol):
    """The paperwork of Intake's orders, kept by the shared `orders` module since wave 2,
    step 3. Intake records here each time it asks the doctor for a paper and each paper that
    came back, so the order's paperwork and Intake's requests never disagree. Intake names
    the paper by its own document kind; the host keeps only the kinds that are paperwork (a
    prescription, a certificate of medical necessity) and leaves the rest. Recording never
    stops Intake's work: a paper the orders rules refuse is left as it was."""

    async def asked(
        self,
        tenant_id: UUID,
        order_id: UUID,
        document: str,
        *,
        how: str,
        next_on: date,
        limit: int,
    ) -> None:
        """Intake asked the doctor for the paper, or asked again (`limit`: its own number of
        reminders; `next_on`: when it asks next)."""
        ...

    async def came_back(
        self,
        tenant_id: UUID,
        order_id: UUID,
        document: str,
        *,
        document_id: UUID,
        signed_on: str,
    ) -> None:
        """The paper is among the order's documents (`document_id`, a documents id), with
        the date the doctor signed it when Intake read one (ISO, or empty)."""
        ...


class Messaging(Protocol):
    """Intake's message wording and the record of its messages, kept by the shared
    `messaging` module since wave 2, step 1, and the one way a text or email to a patient
    leaves. The host wires the messaging service here. A message names its case as the
    record (`intake_case`) and Intake as the module that sent it; its words are not kept.
    `send` asks the patient's consent in `contacts` first (on file, active, not merged, not
    do-not-contact, consent for the channel at that address): a refusal comes back
    `blocked` with its reason, and a care message during the quiet hours comes back
    `scheduled` with the time they end."""

    def connected(self) -> bool:
        """Whether a text and email provider is connected."""
        ...

    def delivery_state(self, provider_ref: str) -> DeliveryState | None:
        """What the provider said about a message when it took it."""
        ...

    async def send(self, out: Outgoing) -> SharedMessage: ...

    async def saved_templates(
        self, tenant_id: UUID, owner: str
    ) -> builtins.list[SharedTemplate]: ...

    async def saved_template(
        self, tenant_id: UUID, owner: str, key: str, channel: str
    ) -> SharedTemplate | None: ...

    async def put_template(self, template: SharedTemplate) -> None: ...

    async def record(self, message: SharedMessage) -> None: ...

    async def update(self, message: SharedMessage) -> None:
        """Save the message's status, times, provider reference and problem."""
        ...

    async def get(self, tenant_id: UUID, message_id: UUID) -> SharedMessage | None: ...

    async def for_record(
        self, tenant_id: UUID, record_type: str, record_id: UUID, *, limit: int = 500
    ) -> builtins.list[SharedMessage]:
        """Newest first."""
        ...

    async def module_messages(
        self, tenant_id: UUID, module: str, template_key: str, *, limit: int = 5000
    ) -> builtins.list[SharedMessage]:
        """Newest first."""
        ...

    async def module_due(
        self, tenant_id: UUID, module: str, now: datetime
    ) -> builtins.list[SharedMessage]:
        """The module's scheduled messages whose time has come, the earliest first."""
        ...

    async def by_provider(self, tenant_id: UUID, provider_ref: str) -> SharedMessage | None: ...


class Appointments(Protocol):
    """Intake's setup times, kept by the shared `scheduling` module (wave 3, step 1). A
    request from the patient's link goes through scheduling's one booking path; a person's
    confirmation or a cancellation is a status move there, with history."""

    async def add(self, appointment: Appointment) -> None: ...

    async def save(self, appointment: Appointment) -> None:
        """Moves the status when it changed: requested to confirmed or to cancelled."""
        ...

    async def of_case(self, tenant_id: UUID, case_id: UUID) -> builtins.list[Appointment]:
        """Oldest asked for first."""
        ...

    async def taken(
        self, tenant_id: UUID, start: datetime, end: datetime
    ) -> builtins.list[datetime]:
        """The start of every setup time not cancelled between these times, one entry per
        appointment."""
        ...


class PatientPayments(Protocol):
    """Intake's payment link, kept by the shared `billing` module as a payment request on
    the case (wave 4, step 4). Billing records a payment only from the payment
    provider's own verified answer, whatever status Intake saves."""

    async def of_case(self, tenant_id: UUID, case_id: UUID) -> Payment | None: ...

    async def save(self, payment: Payment) -> None: ...


@runtime_checkable
class CardPayments(Protocol):
    """Optional beside `PatientPayments` (decision P22, changed 30 November 2026): a card
    saved on the payment provider's own page for a payment plan, a charge after setup or
    the monthly rental, kept by `billing` with the patient's agreement. Intake never sees
    the card."""

    def ready(self) -> bool:
        """A provider that keeps cards is configured."""
        ...

    async def arrangement(self, tenant_id: UUID, case_id: UUID) -> CardArrangement | None: ...

    async def start(self, start: CardStart) -> CardArrangement:
        """Keep the agreements, then make the provider's page where the card is saved."""
        ...

    async def settle(self, tenant_id: UUID, case_id: UUID) -> CardArrangement | None:
        """Ask the provider whether the card was saved; once it was, set up and charge
        what is due today."""
        ...

    async def stop(self, tenant_id: UUID, case_id: UUID) -> CardArrangement:
        """The patient stopped every future charge from the link (decision P31). Billing
        revokes the agreement, removes the card when nothing else uses it, asks a person to
        follow up and confirms to the patient."""
        ...


class FeeSchedule(Protocol):
    """Intake's fee schedule, kept by the shared `billing` module's pricing (wave 4, step
    1). Each payer's lines (and the default schedule's, with no payer) are the newest
    version of that payer's schedule there; saving the whole list makes a new version for
    each payer whose lines changed."""

    async def lines(self, tenant_id: UUID) -> builtins.list[FeeLine]: ...

    async def replace(self, tenant_id: UUID, lines: Sequence[FeeLine]) -> None: ...


class HcpcsCodes(Protocol):
    """CMS's HCPCS Level II codes, loaded as shared reference data by `reference` (P30).
    The host wires it; None means no file is loaded, so items are named only by the
    catalogue or the fax and rental months come from the fallback table."""

    async def codes(self, tenant_id: UUID, codes: Sequence[str]) -> Mapping[str, HcpcsCode]: ...


class Files(Protocol):
    """Where fax files are kept. The platform's object stores fit this as they are."""

    async def put(self, *, key: str, data: bytes, content_type: str) -> str: ...

    async def get(self, *, key: str) -> bytes: ...


class FormPrinter(Protocol):
    """Prints the order status form. What is on it is decided in the domain."""

    def pdf(self, form: OrderStatusForm) -> bytes: ...

    def pngs(self, form: OrderStatusForm, *, width: int = 850) -> list[bytes]:
        """Each page of the form (cover sheet, form, written order, CMN page) as a PNG, for
        the preview on the order's "Request to doctor" screen."""
        ...

    def signed(self, signature: Signature, *, client_name: str, time_zone: str) -> bytes:
        """The record of a signed document, as a PDF for staff to download."""
        ...

    def letter_page_count(self, letter: str) -> int:
        """How many pages an appeal letter takes in a packet. 0 for no letter."""
        ...

    def packet(self, cover: PacketCover, pages: Sequence[bytes | None]) -> bytes:
        """A packet for a payer as one PDF: the cover sheet, the appeal letter when there
        is one, then each page picture (PNG). A page that is None could not be drawn; its
        place says so."""
        ...


@dataclass(frozen=True, slots=True)
class Outside:
    """Everything outside Connect Answer. A system that is `None` is not connected yet; a
    step that needs it goes to a person instead of failing."""

    files: Files
    link: Callable[[UUID, UUID, str, datetime], str]
    """A link for a patient: tenant, case, what it is for (`register`, `schedule`,
    `feedback`), and when it stops working. The expiry is covered by the signature."""
    words: DocumentReader | None = None
    sorter: PageSorter | None = None
    check_sorter: PageSorter | None = None
    """A second way of sorting that cross-checks `sorter`, such as keywords beside the
    model. When they disagree, the fax goes to a person. None: no cross-check."""
    first: FieldReader | None = None
    second: FieldReader | None = None
    second_reads_words: bool = False
    """True when the second reader works by rules on the words already read."""
    eligibility: EligibilityCheck | None = None
    same_similar: SameOrSimilarCheck | None = None
    authorization: PriorAuthorization | None = None
    fax: FaxSender | None = None
    email: EmailSender | None = None
    """Plain email from the platform. Carries a doctor request to a client's
    email-to-fax service when the client has one."""
    dme: DmeSystem | None = None
    pages: PageImages | None = None
    """Pictures of fax pages, for the page tools and the reading from page images."""
    editor: PageEditor | None = None
    """Page edits: turn, delete, split, merge and redact."""
    forms: FormPrinter | None = None
    """Prints the order status form sent with a request to the doctor."""
    email_files: EmailWithAttachment | None = None
    """Email with a file attached, for the form sent through a client's email-to-fax
    service. Without it the request goes as plain email."""
    payments: PaymentPort | None = None
    """Takes the patient's payment on the provider's page. None: the office takes payment
    at the setup."""
    usage: UsageData | None = None
    """Device usage reports. No source exists yet."""
    voice: OutboundVoice | None = None
    """Voice AI calls to patients and payers (`application/calls.py`). None: not
    connected, and no call is offered."""
    call_reader: CallReader | None = None
    """Reads a finished call into proposed values with quotes. None: a person reads
    the transcript."""
    enrollment: PractitionerEnrollment | None = None
    """Medicare enrollment of the ordering practitioner (CMS's Order and Referring
    file). None: the Rx check shows "Not checked" for enrollment, never OK."""
    npi_registry: NpiRegistry | None = None
    """The public NPI registry (NPPES), to check the NPI names the doctor on the order.
    None (the default): not asked."""
    process_agents: ProcessAgents | None = None
    """Runs a client's approved browser agent for a process block. None: browser agents
    are not switched on here, so a block waits for a person to do it by hand."""


@dataclass(frozen=True, slots=True)
class AgentBlockRun:
    """What one run of a browser agent from a process block did. `outputs` may hold
    patient data: never log it."""

    outcome: Literal["done", "failed", "unknown"]
    """`unknown`: it stopped after a step that saves, so it may have saved."""
    run_id: str = ""
    version: int = 0
    problem: str = ""
    outputs: Mapping[str, str] = field(default_factory=dict[str, str])


class ProcessAgents(Protocol):
    """A client's browser agents, as a process block uses them."""

    async def standing(self, tenant_id: UUID, agent_id: UUID) -> AgentStanding:
        """The agent's approved version, if any, and whether it is switched on."""
        ...

    async def run(
        self, tenant_id: UUID, agent_id: UUID, *, case_id: UUID, inputs: Mapping[str, str]
    ) -> AgentBlockRun:
        """Run the agent's approved, switched-on version once, and keep the run. A version
        that is not runnable is a failed run with the reason; nothing else is tried."""
        ...


class CallReader(Protocol):
    """Proposes the values of a finished call from its transcript, each with the words
    that prove them. Only a proposal: code checks every value. Raises
    `OutsideSystemError`."""

    def extract(
        self, *, purpose: CallPurpose, lines: Sequence[Turn], fields: Sequence[FieldDef]
    ) -> list[Proposed]: ...


class Deliveries(Protocol):
    """A patient's delivered orders, kept by the shared `orders` module (one delivery per
    order, with the time it was delivered). The host wires it; None: no delivery is known,
    so Medicare's supplier call rule finds nothing delivered."""

    async def delivered(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[Delivered]:
        """The contact's orders marked delivered, not self pay and not cancelled, with the
        delivery time."""
        ...


class Store(Protocol):
    async def agent(self, tenant_id: UUID) -> IntakeAgent | None: ...

    async def save_agent(self, agent: IntakeAgent) -> None: ...

    async def add_fax(self, fax: Fax) -> None: ...

    async def get_fax(self, tenant_id: UUID, fax_id: UUID) -> Fax | None: ...

    async def lock_fax(self, tenant_id: UUID, fax_id: UUID) -> Fax | None:
        """The fax read fresh, its row held until the transaction ends. After a slow
        reading done with no transaction open, so two readings of one fax never both
        keep their result."""
        ...

    async def save_fax(self, fax: Fax) -> None: ...

    async def list_faxes(
        self, tenant_id: UUID, *, limit: int, since: datetime | None = None
    ) -> builtins.list[Fax]:
        """Newest first. With `since`, only those received from then on."""
        ...

    async def get_faxes(self, tenant_id: UUID, fax_ids: Sequence[UUID]) -> builtins.list[Fax]:
        """These faxes, in no particular order. An id not found is left out."""
        ...

    async def near_copies(
        self, tenant_id: UUID, *, sender: str, first_pages: str, since: datetime, exclude: UUID
    ) -> builtins.list[Fax]:
        """Faxes from this sender with this fingerprint of their first pages, received at or
        after `since`, other than `exclude`. Oldest first."""
        ...

    async def fax_versions(self, tenant_id: UUID, fax_id: UUID) -> builtins.list[FaxVersion]:
        """Every recorded version of a fax's file, oldest first. Empty for a fax whose
        pages were never changed."""
        ...

    async def add_fax_version(self, version: FaxVersion) -> None: ...

    async def index_fax_words(
        self, tenant_id: UUID, fax_id: UUID, version: int, pages: Sequence[str]
    ) -> None:
        """The words read on each page, as the search index of the fax's document."""
        ...

    async def open_fax_version(
        self, tenant_id: UUID, fax_id: UUID, number: int, *, by: UUID
    ) -> FaxVersion:
        """One version of a fax's file, to show a page of it. Documents decides who may
        open a version from before a redaction, and audits it."""
        ...

    async def next_number(self, tenant_id: UUID, prefix: str) -> str:
        """The next number in a series, such as `IN-000042`."""
        ...

    async def add_case(self, case: Case) -> None: ...

    async def get_case(self, tenant_id: UUID, case_id: UUID) -> Case | None: ...

    async def lock_case(self, tenant_id: UUID, case_id: UUID) -> Case | None:
        """The case read fresh, its row held until the transaction ends, so two people
        answering for one order are handled one after the other."""
        ...

    async def save_case(self, case: Case) -> None: ...

    async def list_cases(
        self, tenant_id: UUID, *, limit: int, since: datetime | None = None
    ) -> builtins.list[Case]:
        """Newest first."""
        ...

    async def work_cases(self, tenant_id: UUID, *, finished_limit: int) -> builtins.list[Case]:
        """Every case still being worked, however old, and the newest `finished_limit`
        finished or closed ones. Newest first."""
        ...

    async def get_cases(self, tenant_id: UUID, case_ids: Sequence[UUID]) -> builtins.list[Case]:
        """The cases with these ids, in one read. Ids not found are left out."""
        ...

    async def cases_of_faxes(self, tenant_id: UUID, fax_ids: Sequence[UUID]) -> builtins.list[Case]:
        """Every case made from these faxes, in one read."""
        ...

    async def compliance_cases(self, tenant_id: UUID) -> builtins.list[Case]:
        """What the compliance monitor reads: every case with an order that is not closed,
        and every case of a patient with chart notes. Newest first."""
        ...

    async def due_cases(self, tenant_id: UUID, now: datetime) -> builtins.list[Case]:
        """Cases that are running, and cases whose wait has run out."""
        ...

    async def case_for_order(self, tenant_id: UUID, order_id: UUID) -> Case | None: ...

    async def cases_of_patient(self, tenant_id: UUID, patient_id: UUID) -> builtins.list[Case]: ...

    async def repoint_patient(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        """Every case, order and opportunity of patient `from_id` now names `to_id`: the
        patient was merged into another."""
        ...

    async def orders_of(self, tenant_id: UUID, patient_id: UUID) -> builtins.list[Order]: ...

    async def add_order(self, order: Order) -> None: ...

    async def get_order(self, tenant_id: UUID, order_id: UUID) -> Order | None: ...

    async def get_orders(self, tenant_id: UUID, order_ids: Sequence[UUID]) -> builtins.list[Order]:
        """Many orders in one read, for the order board. A missing id is left out."""
        ...

    async def save_order(self, order: Order) -> None: ...

    async def expiring_orders(self, tenant_id: UUID, before: str) -> builtins.list[Order]:
        """Orders whose authorization runs out on or before this ISO date and that have not
        been flagged yet."""
        ...

    async def add_item(self, item: NeedsYou) -> None: ...

    async def get_item(self, tenant_id: UUID, item_id: UUID) -> NeedsYou | None: ...

    async def save_item(self, item: NeedsYou) -> None: ...

    async def items(
        self, tenant_id: UUID, *, open_only: bool = True, case_id: UUID | None = None
    ) -> builtins.list[NeedsYou]:
        """Oldest first."""
        ...

    async def add_activity(self, activity: Activity) -> None: ...

    async def activity(
        self, tenant_id: UUID, *, limit: int, case_id: UUID | None = None
    ) -> builtins.list[Activity]:
        """Newest first."""
        ...

    async def rule_sets(
        self, tenant_id: UUID, *, every_version: bool = False
    ) -> builtins.list[RuleSet]:
        """The qualification rule sets that apply today, or with `every_version` every
        version ever approved, each saying whether it applies today."""
        ...

    async def save_rule_set(
        self, tenant_id: UUID, rule_set: RuleSet, *, by: UUID | None = None
    ) -> RuleSet:
        """A person (`by`) saves the next version, which applies from today. Returns it as
        kept, with the version number it was given."""
        ...

    async def process(self, tenant_id: UUID, scope: Mapping[str, str]) -> SharedRuleSet | None:
        """The client's approved process that fits the scope today (`payer_id`,
        `order_type`; none before the order exists), or None for the built-in one."""
        ...

    async def processes(self, tenant_id: UUID) -> builtins.list[SharedRuleSet]:
        """Every version of the client's processes, drafts too, last changed first (at
        most 200)."""
        ...

    async def process_set(self, tenant_id: UUID, rule_set_id: UUID) -> SharedRuleSet | None:
        """One version of the client's processes, of any state."""
        ...

    async def fee_lines(self, tenant_id: UUID) -> builtins.list[FeeLine]: ...

    async def replace_fee_lines(self, tenant_id: UUID, lines: Sequence[FeeLine]) -> None: ...

    async def lcd_references(self, tenant_id: UUID) -> builtins.list[Lcd]:
        """Medicare's LCDs as the last load found them, by id."""
        ...

    async def save_lcd_references(self, tenant_id: UUID, lcds: Sequence[Lcd]) -> None:
        """Keep each LCD, replacing what was kept for the same id."""
        ...

    async def hcpcs_codes(self, tenant_id: UUID, codes: Sequence[str]) -> dict[str, HcpcsCode]:
        """CMS's HCPCS codes among these, by code. Empty when no file is loaded."""
        ...

    async def get_action(self, tenant_id: UUID, key: str) -> OutsideAction | None: ...

    async def save_action(self, action: OutsideAction) -> None: ...

    async def opportunity_rules(self, tenant_id: UUID) -> builtins.list[OpportunityRule]: ...

    async def replace_opportunity_rules(
        self, tenant_id: UUID, rules: Sequence[OpportunityRule]
    ) -> None: ...

    async def add_opportunity(self, opportunity: Opportunity) -> None: ...

    async def opportunities(self, tenant_id: UUID) -> builtins.list[Opportunity]: ...

    async def dismiss_opportunity(self, tenant_id: UUID, opportunity_id: UUID) -> None: ...

    async def seen(self, tenant_id: UUID, keys: Sequence[str]) -> bool:
        """Whether a fax attachment with any of these keys was already taken."""
        ...

    async def mark_seen(self, tenant_id: UUID, keys: Sequence[str], fax_id: UUID) -> None: ...

    async def add_note(self, note: Note) -> None: ...

    async def get_note(self, tenant_id: UUID, note_id: UUID) -> Note | None: ...

    async def save_note(self, note: Note) -> None: ...

    async def notes(
        self, tenant_id: UUID, *, case_id: UUID | None = None, open_only: bool = False
    ) -> builtins.list[Note]:
        """Newest first."""
        ...

    async def case_by_reference(self, tenant_id: UUID, reference: str) -> Case | None:
        """The case whose order status form carries this reference."""
        ...

    async def templates(self, tenant_id: UUID) -> builtins.list[Template]:
        """Every wording the client saved, including ones reset to the built-in."""
        ...

    async def template(
        self, tenant_id: UUID, kind: MessageKind, channel: str
    ) -> Template | None: ...

    async def save_template(self, template: Template) -> None: ...

    async def add_message(self, message: SentMessage) -> None: ...

    async def save_message(self, message: SentMessage) -> None: ...

    async def get_message(self, tenant_id: UUID, message_id: UUID) -> SentMessage | None: ...

    async def messages(self, tenant_id: UUID, case_id: UUID) -> builtins.list[SentMessage]:
        """Every message of a case, newest first."""
        ...

    async def due_messages(self, tenant_id: UUID, now: datetime) -> builtins.list[SentMessage]:
        """Scheduled messages whose time has come, oldest first."""
        ...

    async def message_by_provider(
        self, tenant_id: UUID, provider_id: str
    ) -> SentMessage | None: ...

    async def add_signature(self, signature: Signature) -> None:
        """Keep a signed document. A second signature of the same document on the same
        order is refused: a signed document is never changed."""
        ...

    async def signatures(self, tenant_id: UUID, case_id: UUID) -> builtins.list[Signature]: ...

    async def add_appointment(self, appointment: Appointment) -> None: ...

    async def save_appointment(self, appointment: Appointment) -> None: ...

    async def appointments(self, tenant_id: UUID, case_id: UUID) -> builtins.list[Appointment]: ...

    async def taken_slots(
        self, tenant_id: UUID, start: datetime, end: datetime
    ) -> builtins.list[datetime]:
        """The start of every appointment not cancelled between these times, one entry per
        appointment."""
        ...

    async def lock_slot(self, tenant_id: UUID, starts_at: datetime) -> None:
        """Hold one setup time until the transaction ends, so two patients asking for it at
        once are counted one after the other."""
        ...

    async def payment(self, tenant_id: UUID, case_id: UUID) -> Payment | None: ...

    async def save_payment(self, payment: Payment) -> None: ...

    def card_payments(self) -> CardPayments | None:
        """The saved-card side of the payment link, or None when it is not connected."""
        ...

    async def link_guard(self, tenant_id: UUID, case_id: UUID) -> LinkGuard:
        """How an order's links were used, held until the transaction ends: a second
        request for the same order waits, then sees what this one saved."""
        ...

    async def save_link_guard(self, guard: LinkGuard) -> None: ...

    async def clear_link_tries(self, tenant_id: UUID, case_id: UUID) -> None:
        """Forget every wrong try and lock, when staff send the patient a new link."""
        ...

    async def active_orders(self, tenant_id: UUID) -> builtins.list[Order]:
        """Every order that is not cancelled."""
        ...

    async def compliance_messages(self, tenant_id: UUID) -> builtins.list[SentMessage]:
        """Every compliance request to a doctor, newest first."""
        ...

    async def outgoing_messages(
        self, tenant_id: UUID, kinds: Sequence[MessageKind], *, limit: int = 1000
    ) -> builtins.list[SentMessage]:
        """The messages of these kinds on every order, newest first, at most `limit` of
        each kind: the faxes and emails to doctors and payers, for the outbox."""
        ...


@dataclass(frozen=True, slots=True)
class Worker:
    """A member of the organization who may work intake orders."""

    user_id: UUID
    name: str


class Workers(Protocol):
    """Who an order can be assigned to: the organization's members whose permissions let
    them change intake orders. The host reads the members and their grants; Intake does
    not import the tenants or identity modules."""

    async def who(self, tenant_id: UUID) -> builtins.list[Worker]: ...


# ---- connections: the fax route and Parachute (`domain/connections.py`) -------------------


class ConnectionStore(Protocol):
    """A client's fax route and Parachute settings and the last pull, kept by Intake."""

    async def connections(self, tenant_id: UUID) -> Connections: ...

    async def save_connections(self, connections: Connections) -> None: ...


@dataclass(frozen=True, slots=True)
class IncomingOrder:
    """One order a partner sends (Parachute). `document` may be empty when the feed could
    not get the order's file: then it is not taken yet."""

    reference: str
    """The partner's own order reference: the same reference is taken once."""
    received_at: datetime
    sender: str = ""
    """Who sent it, in the partner's words (a referring practice). Business data."""
    document: bytes = field(default=b"", repr=False)
    content_type: str = ""
    note: str = ""


@dataclass(frozen=True, slots=True)
class OrderBatch:
    orders: tuple[IncomingOrder, ...]
    cursor: str
    """Where the next pull starts. The same cursor gives the same orders."""


class OrderFeed(Protocol):
    """Orders a partner sends to the client, pulled on the background pass. Raises
    `OutsideSystemError` (`NotConnected` when the client's access is missing)."""

    async def pull(self, tenant_id: UUID, *, after: str, limit: int) -> OrderBatch: ...


# ---- stock for an order (kept by `inventory`, through `orders`) ------------------------------


@dataclass(frozen=True, slots=True)
class StockLine:
    """One order line to hold stock for: the matched catalogue item and how many."""

    hcpcs: str
    item_id: UUID
    quantity: int
    label: str
    """The item's code and name, for a person. Business data, never patient detail."""


@dataclass(frozen=True, slots=True)
class HeldStock:
    """What is held for an order line, as inventory reports it."""

    item_id: UUID
    item: str
    """The item's code and name."""
    quantity: int
    status: str
    """held, consumed or released."""
    location: str = ""
    lot: str = ""
    serial: str = ""


@dataclass(frozen=True, slots=True)
class StockOutcome:
    held: tuple[HeldStock, ...] = ()
    short: tuple[str, ...] = ()
    """The labels of the items there was not enough of. Nothing of them is held."""


class DeliveredOrders(Protocol):
    """When orders were delivered, kept by `orders` (audit C0299 and C0319): the delivery
    follow-up reads it. Ids and times only."""

    async def delivered_at(
        self, tenant_id: UUID, order_ids: Sequence[UUID]
    ) -> dict[UUID, datetime]:
        """For each order that was delivered, when. An order not delivered is left out."""
        ...


class StockHolds(Protocol):
    """An order's stock, kept by `inventory` and reached through `orders` (which checks the
    order's state and records each change as a movement by the Intake employee). The host
    wires it; None: no stock is held and the schedule step does not wait for stock."""

    async def hold(
        self, tenant_id: UUID, order_id: UUID, lines: Sequence[StockLine]
    ) -> StockOutcome:
        """Hold each line that holds nothing yet. A line there is not enough of is named
        in `short`; the lines before and after it are still held."""
        ...

    async def held(self, tenant_id: UUID, order_id: UUID) -> builtins.list[HeldStock]:
        """Everything held for the order, consumed or released, oldest first."""
        ...

    async def release(self, tenant_id: UUID, order_id: UUID) -> int:
        """Give back what is held. Returns how many units."""
        ...
