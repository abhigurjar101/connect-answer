"""What the billing use cases need from storage and from the modules around them.

Billing imports no other module but `reference`'s types. An order is kept by `orders`, a
contact by `contacts`, a policy, an eligibility result and an authorization by `coverage`,
a branch by `tenants`, a payer's own share rules by `rules`; the host wires each port on
the tenant's session. No other module imports billing.
"""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Protocol, runtime_checkable
from uuid import UUID

from connect.integrations.ports import ClaimDetails, Clearinghouse
from connect.modules.billing.domain.card_on_file import (
    Agreement,
    Arrangement,
    CardCharge,
    ChargeAttempt,
    SavedCard,
)
from connect.modules.billing.domain.claim_work import (
    Appeal,
    Assignment,
    BucketCount,
    ClaimHold,
    ClaimNote,
    ClaimWorkDetails,
    NoteComment,
    WorkFilter,
    WorkRow,
    WorkSettings,
    WriteOffBatch,
    WriteOffCandidate,
)
from connect.modules.billing.domain.claims import (
    BillingSettings,
    Charge,
    ChargeStatus,
    Claim,
    ClaimLine,
    ClaimMove,
    ClaimStatus,
    LedgerRow,
    Rental,
    RentalStatus,
)
from connect.modules.billing.domain.extras import ClinicalFields
from connect.modules.billing.domain.fee_governance import (
    ImportMap,
    PricingSettings,
    VersionDecision,
)
from connect.modules.billing.domain.forms import ClaimFormFacts, ClaimPrint, PayerForm
from connect.modules.billing.domain.orders import BillingOrder
from connect.modules.billing.domain.payments import (
    InstalmentStatus,
    Invoice,
    Payment,
    PaymentPlan,
    PaymentRequest,
    Refund,
)
from connect.modules.billing.domain.pricing import (
    FeeLine,
    FeeSchedule,
    FeeVersion,
    ShareEstimate,
    ShareRule,
)
from connect.modules.billing.domain.pricing_extras import (
    FeePackage,
    MedicarePart,
    MedicarePeriod,
    MedicareRate,
)
from connect.modules.billing.domain.remittance import (
    Acknowledgement,
    Batch,
    Deposit,
    ProviderAdjustment,
    RemittanceLineRecord,
    RemittanceRecord,
    RemittanceSource,
    RemittanceStatus,
)
from connect.modules.billing.domain.scrub import AuthFacts, BranchIdentity
from connect.modules.billing.domain.sheets import Sheet
from connect.modules.billing.domain.statements import (
    Addressee,
    BalanceReminder,
    FacilityInvoice,
    FacilityPayment,
    StatementCycle,
    StatementDetail,
    StatementPrint,
    StatementRun,
)
from connect.modules.reference.domain.hcpcs import HcpcsCode
from connect.modules.reference.domain.lists import ListDef


class PricingStore(Protocol):
    async def schedules(
        self,
        tenant_id: UUID,
        *,
        payer_id: str | None,
        active_only: bool,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[FeeSchedule], int]:
        """By payer (the default first), then branch and region."""
        ...

    async def all_schedules(self, tenant_id: UUID) -> builtins.list[FeeSchedule]: ...

    async def get_schedule(self, tenant_id: UUID, schedule_id: UUID) -> FeeSchedule | None: ...

    async def lock_schedule(self, tenant_id: UUID, schedule_id: UUID) -> FeeSchedule | None:
        """Held until the transaction ends, so two versions are never numbered alike."""
        ...

    async def add_schedule(self, schedule: FeeSchedule) -> None:
        """A second schedule for the same payer, branch and region is refused
        (`ConflictError`)."""
        ...

    async def save_schedule(self, schedule: FeeSchedule) -> None: ...

    async def versions(self, tenant_id: UUID, schedule_id: UUID) -> builtins.list[FeeVersion]:
        """Newest first."""
        ...

    async def versions_of(
        self, tenant_id: UUID, schedule_ids: Sequence[UUID]
    ) -> builtins.list[FeeVersion]: ...

    async def lines(self, tenant_id: UUID, version_id: UUID) -> builtins.list[FeeLine]:
        """In the order they were saved."""
        ...

    async def add_version(self, version: FeeVersion, lines: Sequence[FeeLine]) -> None:
        """A version and its lines are only ever added."""
        ...

    async def add_decision(self, decision: VersionDecision) -> None:
        """A second person's decision on a version that waited (t_0107). Only added: a
        version decided already is a `ConflictError`. `versions` and `versions_of` return
        each version with its decision."""
        ...

    async def add_estimate(self, estimate: ShareEstimate) -> None: ...

    async def get_estimate(self, tenant_id: UUID, estimate_id: UUID) -> ShareEstimate | None: ...

    async def estimates(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[ShareEstimate], int]:
        """Newest first."""
        ...


class GovernanceStore(Protocol):
    async def settings(self, tenant_id: UUID) -> PricingSettings | None: ...

    async def save_settings(self, settings: PricingSettings) -> None: ...

    async def maps(self, tenant_id: UUID) -> builtins.list[ImportMap]: ...

    async def map(self, tenant_id: UUID, map_id: UUID) -> ImportMap | None: ...

    async def save_map(self, found: ImportMap) -> None:
        """Adds or replaces. Another map of the same name is a `ConflictError`."""
        ...


class Orders(Protocol):
    async def order(self, tenant_id: UUID, order_id: UUID) -> BillingOrder | None:
        """The order as billing reads it, with the day it was delivered."""
        ...


class Contacts(Protocol):
    async def region(self, tenant_id: UUID, contact_id: UUID) -> str:
        """The state of the contact's address, or empty."""
        ...

    async def postal_code(self, tenant_id: UUID, contact_id: UUID) -> str:
        """The ZIP code of the contact's address, or empty."""
        ...


class OpenOrders(Protocol):
    async def open_with_codes(
        self, tenant_id: UUID, codes: Sequence[str], *, limit: int
    ) -> builtins.list[BillingOrder]:
        """Orders not done or cancelled with an item of one of the codes."""
        ...


class PricingDefaults(Protocol):
    async def default_modifier(self, tenant_id: UUID) -> str:
        """The modifier an item with none is priced with, or empty."""
        ...


class PricingExtrasStore(Protocol):
    async def packages(
        self, tenant_id: UUID, *, active_only: bool
    ) -> builtins.list[FeePackage]: ...

    async def package(self, tenant_id: UUID, package_id: UUID) -> FeePackage | None: ...

    async def save_package(self, package: FeePackage) -> None:
        """Adds the package or changes it whole."""
        ...

    async def name_taken(self, tenant_id: UUID, name: str, but: UUID | None) -> bool: ...

    async def periods(self, tenant_id: UUID) -> builtins.list[MedicarePeriod]: ...

    async def save_period(
        self,
        period: MedicarePeriod,
        part: MedicarePart,
        rates: Sequence[MedicareRate],
        zips: Sequence[str],
    ) -> None:
        """Adds the period, or changes it; the part given replaces that part's rows."""
        ...

    async def medicare_rate(
        self, tenant_id: UUID, period_id: UUID, code: str, modifiers: str, state: str, rural: bool
    ) -> int | None: ...

    async def rural(self, tenant_id: UUID, period_id: UUID, zip5: str) -> bool: ...


@dataclass(frozen=True, slots=True)
class PolicyFacts:
    """What billing reads of a policy, asked of `coverage`."""

    id: UUID
    contact_id: UUID
    level: str
    payer_id: str
    active: bool
    starts: str = ""
    ends: str = ""
    member_id_given: bool = False
    member_id: str = ""
    """Only filled when a claim is sent to the payer; never shown or kept by billing."""
    relationship: str = ""
    subscriber_given: bool = True
    plan_number: str = ""
    """The plan number as the policy writes it (t_0095): finds a schedule narrowed to a plan
    and a claim route for a plan. Never shown or kept by billing."""
    group_number: str = ""
    """The group number as the policy writes it (t_0095): finds a claim route for a group.
    Never shown or kept by billing."""


@dataclass(frozen=True, slots=True)
class EligibilityFacts:
    """What billing reads of an eligibility result, asked of `coverage`."""

    id: UUID
    payer_id: str
    active: bool
    checked_at: datetime
    contact_id: UUID | None = None
    policy_id: UUID | None = None
    copay_cents: int | None = None
    coinsurance_percent: float | None = None
    deductible_remaining_cents: int | None = None
    out_of_pocket_remaining_cents: int | None = None


class Coverage(Protocol):
    async def policies_on(
        self, tenant_id: UUID, contact_id: UUID, day: date
    ) -> builtins.list[PolicyFacts]:
        """The contact's policies in force on the day, primary first."""
        ...

    async def policy(self, tenant_id: UUID, policy_id: UUID) -> PolicyFacts | None: ...

    async def eligibility(self, tenant_id: UUID, result_id: UUID) -> EligibilityFacts | None:
        """A result that is not voided."""
        ...

    async def latest_eligibility(
        self, tenant_id: UUID, contact_id: UUID, policy_id: UUID | None
    ) -> EligibilityFacts | None:
        """The newest result not voided for the contact (and the policy, when named)."""
        ...


class ShareRules(Protocol):
    async def rule(self, tenant_id: UUID, payer_id: str, day: date) -> ShareRule | None:
        """The payer's approved `patient_share` rule set in force on the day, or None."""
        ...


class Branches(Protocol):
    async def exists(self, tenant_id: UUID, branch_id: UUID) -> bool: ...


class ListSource(Protocol):
    """The client's lists billing checks codes against: Intake's `price_type` list."""

    async def current(self, tenant_id: UUID) -> tuple[ListDef, ...]: ...


# ---- charges and claims (wave 4, step 2) --------------------------------------------------


class ClaimStore(Protocol):
    # charges
    async def add_charge(self, charge: Charge) -> bool:
        """False when the item already has a charge for that rental month (or, for a
        purchase, at all): a charge is made once."""
        ...

    async def get_charge(self, tenant_id: UUID, charge_id: UUID) -> Charge | None: ...

    async def lock_charges(
        self, tenant_id: UUID, charge_ids: Sequence[UUID]
    ) -> builtins.list[Charge]:
        """Held until the transaction ends."""
        ...

    async def save_charge(self, charge: Charge) -> None: ...

    async def charges(
        self,
        tenant_id: UUID,
        *,
        order_id: UUID | None,
        contact_id: UUID | None,
        status: ChargeStatus | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Charge], int]:
        """Oldest service first."""
        ...

    # rentals
    async def rental_of_item(self, tenant_id: UUID, order_item_id: UUID) -> Rental | None: ...

    async def add_rental(self, rental: Rental) -> None: ...

    async def lock_rental(self, tenant_id: UUID, rental_id: UUID) -> Rental | None: ...

    async def save_rental(self, rental: Rental) -> None: ...

    async def rentals(
        self,
        tenant_id: UUID,
        *,
        order_id: UUID | None,
        status: RentalStatus | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Rental], int]: ...

    # claims
    async def next_number(self, tenant_id: UUID) -> str:
        """The next claim number, taken under a lock."""
        ...

    async def add_claim(self, claim: Claim, lines: Sequence[ClaimLine]) -> None: ...

    async def get_claim(self, tenant_id: UUID, claim_id: UUID) -> Claim | None: ...

    async def lock_claim(self, tenant_id: UUID, claim_id: UUID) -> Claim | None:
        """Held until the transaction ends."""
        ...

    async def save_claim(self, claim: Claim) -> None: ...

    async def lines(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[ClaimLine]:
        """By line number."""
        ...

    async def save_line(self, line: ClaimLine) -> None: ...

    async def claims(
        self,
        tenant_id: UUID,
        *,
        status: ClaimStatus | None,
        contact_id: UUID | None,
        order_id: UUID | None,
        payer_id: str | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Claim], int]:
        """Newest first."""
        ...

    async def live_claims_of_charges(
        self, tenant_id: UUID, charge_ids: Sequence[UUID]
    ) -> builtins.list[tuple[Claim, ClaimLine]]:
        """Each live claim line of these charges with its claim; void claims sent to a
        payer (frequency void) are not counted."""
        ...

    async def secondaries(
        self, tenant_id: UUID, primary_claim_id: UUID
    ) -> builtins.list[Claim]: ...

    async def claim_by_number(self, tenant_id: UUID, number: str) -> Claim | None: ...

    async def claim_line(self, tenant_id: UUID, line_id: UUID) -> tuple[ClaimLine, Claim] | None:
        """A claim line with its claim."""
        ...

    async def replaced_by(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[Claim]:
        """The corrected or void claims that name this one as their original."""
        ...

    async def add_move(self, move: ClaimMove) -> None: ...

    async def moves(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[ClaimMove]:
        """Oldest first."""
        ...

    # the ledger
    async def add_rows(self, rows: Sequence[LedgerRow]) -> None:
        """Only ever added: the database refuses changing a row."""
        ...

    async def rows(
        self,
        tenant_id: UUID,
        *,
        claim_id: UUID | None = None,
        charge_ids: Sequence[UUID] | None = None,
        contact_id: UUID | None = None,
    ) -> builtins.list[LedgerRow]:
        """In the order written. A contact's rows are those of the contact's charges."""
        ...

    # settings
    async def settings(self, tenant_id: UUID) -> BillingSettings | None: ...

    async def save_settings(self, settings: BillingSettings) -> None: ...


class OrderMedical(Protocol):
    """An order's diagnoses and paperwork, asked of `orders` only when a claim is built
    or scrubbed."""

    async def diagnoses(self, tenant_id: UUID, order_id: UUID) -> dict[UUID, tuple[str, ...]]:
        """Per order item, its diagnoses from the order's sealed medical part."""
        ...

    async def paperwork_missing(
        self, tenant_id: UUID, order_id: UUID, day: date
    ) -> tuple[str, ...] | None:
        """The papers the order needs that are not valid on the day; None when unknown."""
        ...


class Authorizations(Protocol):
    async def of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[AuthFacts]: ...

    async def use_units(
        self, tenant_id: UUID, by: UUID, authorization_id: UUID, code: str, units: int
    ) -> None:
        """Units of one code used (or, negative, given back). Going over is refused."""
        ...


class Identities(Protocol):
    async def identity(self, tenant_id: UUID, branch_id: UUID | None) -> BranchIdentity | None:
        """The default branch for billing, else the order's branch."""
        ...


class WorkQueue(Protocol):
    """A "Needs you" item kept by `workqueue`."""

    async def raise_item(
        self,
        tenant_id: UUID,
        *,
        kind: str,
        record_type: str,
        record_id: UUID,
        summary: str,
        details: dict[str, str],
    ) -> None: ...


class ScrubRules(Protocol):
    async def checks(self, tenant_id: UUID, payer_id: str, day: date) -> dict[str, Any] | None:
        """The body of the payer's approved `claim_scrub` rule set in force, or None."""
        ...


class HcpcsCodes(Protocol):
    """CMS's HCPCS Level II codes, kept as reference data by `reference` (P30): their
    pricing indicator decides how many months an item is rented."""

    async def codes(self, tenant_id: UUID, codes: Sequence[str]) -> dict[str, HcpcsCode]: ...


# ---- clearinghouse and remittances (wave 4, step 3) --------------------------------------


class RemittanceStore(Protocol):
    async def next_number(self, tenant_id: UUID, series: str) -> str:
        """The next number of a series (`BAT` batches, `DEP` deposits), under a lock."""
        ...

    async def add_batch(self, batch: Batch) -> None: ...

    async def get_batch(self, tenant_id: UUID, batch_id: UUID) -> Batch | None:
        """Under a lock."""
        ...

    async def save_batch(self, batch: Batch) -> None:
        """Its status, claims, description, person and who changed and sent it."""
        ...

    async def batches(
        self, tenant_id: UUID, *, limit: int, offset: int
    ) -> tuple[builtins.list[Batch], int]:
        """Newest first."""
        ...

    async def add_ack(self, ack: Acknowledgement) -> None: ...

    async def acks(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[Acknowledgement]: ...

    async def remittance_by_reference(
        self, tenant_id: UUID, source: RemittanceSource, reference: str
    ) -> RemittanceRecord | None: ...

    async def add_remittance(
        self, record: RemittanceRecord, lines: Sequence[RemittanceLineRecord]
    ) -> None:
        """The database refuses the same reference twice from one source."""
        ...

    async def get_remittance(
        self, tenant_id: UUID, remittance_id: UUID
    ) -> RemittanceRecord | None: ...

    async def lock_remittance(
        self, tenant_id: UUID, remittance_id: UUID
    ) -> RemittanceRecord | None: ...

    async def save_remittance(self, record: RemittanceRecord) -> None: ...

    async def remittance_lines(
        self, tenant_id: UUID, remittance_id: UUID
    ) -> builtins.list[RemittanceLineRecord]:
        """By line number."""
        ...

    async def save_remittance_line(self, line: RemittanceLineRecord) -> None: ...

    async def remittances(
        self, tenant_id: UUID, *, status: RemittanceStatus | None, limit: int, offset: int
    ) -> tuple[builtins.list[RemittanceRecord], int]:
        """Newest first."""
        ...

    async def add_deposit(self, deposit: Deposit) -> None: ...

    async def get_deposit(self, tenant_id: UUID, deposit_id: UUID) -> Deposit | None: ...

    async def lock_deposit(self, tenant_id: UUID, deposit_id: UUID) -> Deposit | None: ...

    async def save_deposit(self, deposit: Deposit) -> None: ...

    async def deposits(
        self, tenant_id: UUID, *, limit: int, offset: int
    ) -> tuple[builtins.list[Deposit], int]: ...

    async def remittances_of_deposit(
        self, tenant_id: UUID, deposit_id: UUID
    ) -> builtins.list[RemittanceRecord]: ...

    async def cursor(self, tenant_id: UUID, kind: str) -> str: ...

    async def save_cursor(self, tenant_id: UUID, kind: str, value: str) -> None: ...

    async def add_provider_adjustment(self, adjustment: ProviderAdjustment) -> None:
        """Only ever added: the database refuses changing one."""
        ...

    async def provider_adjustments(
        self, tenant_id: UUID, remittance_id: UUID
    ) -> builtins.list[ProviderAdjustment]: ...


class SendingFacts(Protocol):
    """What only the claim sent to the payer carries, asked at the moment it is sent and
    never kept by billing: the subscriber's member id and the billing branch's tax id."""

    async def member_id(self, tenant_id: UUID, policy_id: UUID | None) -> str: ...

    async def tax_id(self, tenant_id: UUID, branch_id: UUID | None) -> str: ...

    async def claims_payer_id(self, tenant_id: UUID, payer_id: str) -> str:
        """The id the payer is known by for claims (`coverage` keeps a separate id per
        route); the payer's own id when it has none."""
        ...


# ---- patient payments (wave 4, step 4) ---------------------------------------------------


class PaymentStore(Protocol):
    async def next_number(self, tenant_id: UUID, series: str) -> str:
        """The next number of a series (`INV` invoices, `STM` statements), under a lock."""
        ...

    async def save_request(self, request: PaymentRequest) -> None:
        """Added, or changed when it is kept."""
        ...

    async def lock_request(self, tenant_id: UUID, request_id: UUID) -> PaymentRequest | None: ...

    async def request_of_record(
        self, tenant_id: UUID, record_type: str, record_id: UUID
    ) -> PaymentRequest | None:
        """The newest request made on a record."""
        ...

    async def request_by_session(
        self, tenant_id: UUID, session_id: str
    ) -> PaymentRequest | None: ...

    async def requests(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[PaymentRequest], int]: ...

    async def add_payment(self, payment: Payment) -> None:
        """The database refuses the same provider reference twice."""
        ...

    async def payment_by_reference(
        self, tenant_id: UUID, provider: str, reference: str
    ) -> Payment | None: ...

    async def get_payment(self, tenant_id: UUID, payment_id: UUID) -> Payment | None: ...

    async def lock_payment(self, tenant_id: UUID, payment_id: UUID) -> Payment | None: ...

    async def save_payment(self, payment: Payment) -> None:
        """The database refuses refunded above paid."""
        ...

    async def payments(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[Payment], int]:
        """Newest first."""
        ...

    async def add_refund(self, refund: Refund) -> None: ...

    async def refunds(self, tenant_id: UUID, payment_id: UUID) -> builtins.list[Refund]: ...

    async def add_invoice(self, invoice: Invoice) -> None: ...

    async def get_invoice(self, tenant_id: UUID, invoice_id: UUID) -> Invoice | None: ...

    async def save_invoice(self, invoice: Invoice) -> None: ...

    async def invoices(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[Invoice], int]:
        """Newest first."""
        ...

    async def open_invoices(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[Invoice]: ...

    async def add_plan(self, plan: PaymentPlan) -> None: ...

    async def get_plan(self, tenant_id: UUID, plan_id: UUID) -> PaymentPlan | None: ...

    async def save_plan(self, plan: PaymentPlan) -> None: ...

    async def plans(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[PaymentPlan], int]: ...

    async def active_plans(self, tenant_id: UUID) -> builtins.list[PaymentPlan]: ...

    async def mark_instalment(
        self,
        tenant_id: UUID,
        instalment_id: UUID,
        status: InstalmentStatus,
        *,
        raised_at: datetime | None = None,
    ) -> None: ...


class InvoiceFiles(Protocol):
    """An invoice or statement kept as a document of the contact, by `documents`."""

    async def keep(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, title: str, text: bytes
    ) -> UUID: ...


class Statements(Protocol):
    """An invoice or statement sent to the patient by email, through `messaging`, which
    asks the patient's consent first."""

    async def send(
        self,
        tenant_id: UUID,
        by: UUID,
        contact_id: UUID,
        invoice_id: UUID,
        text: str,
        *,
        key: str,
    ) -> UUID | None:
        """The message's id, or None when the contact has no email address."""
        ...


# ---- a card on file (decision P22, changed 30 November 2026) ----------------------------


class CardStore(Protocol):
    """Saved cards (tokens only), agreements, arrangements, their charges and each try."""

    async def add_card(self, card: SavedCard) -> None: ...

    async def get_card(self, tenant_id: UUID, card_id: UUID) -> SavedCard | None: ...

    async def save_card(self, card: SavedCard) -> None: ...

    async def cards(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[SavedCard]: ...

    async def add_agreement(self, agreement: Agreement) -> None:
        """Kept as accepted. Only `revoked_at` is ever set later."""
        ...

    async def agreements(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[Agreement]: ...

    async def revoke_agreement(self, tenant_id: UUID, agreement_id: UUID, at: datetime) -> None: ...

    async def arrangement_of(
        self, tenant_id: UUID, record_type: str, record_id: UUID
    ) -> Arrangement | None: ...

    async def lock_arrangement(
        self, tenant_id: UUID, arrangement_id: UUID
    ) -> Arrangement | None: ...

    async def save_arrangement(self, arrangement: Arrangement) -> None:
        """Adds or replaces it."""
        ...

    async def arrangements(
        self, tenant_id: UUID, contact_id: UUID
    ) -> builtins.list[Arrangement]: ...

    async def live_arrangements(self, tenant_id: UUID) -> builtins.list[Arrangement]:
        """Active ones: their charges may come due."""
        ...

    async def add_charges(self, charges: Sequence[CardCharge]) -> None: ...

    async def charges(self, tenant_id: UUID, arrangement_id: UUID) -> builtins.list[CardCharge]:
        """By kind and number."""
        ...

    async def lock_charge(self, tenant_id: UUID, charge_id: UUID) -> CardCharge | None: ...

    async def save_charge(self, charge: CardCharge) -> None: ...

    async def add_attempt(self, attempt: ChargeAttempt) -> None: ...

    async def attempts(
        self, tenant_id: UUID, charge_ids: Sequence[UUID]
    ) -> builtins.list[ChargeAttempt]:
        """Oldest first."""
        ...


class CardRules(Protocol):
    """What the card charges ask of the client's own settings, kept by the module that
    made the arrangement (Intake)."""

    async def may_charge(self, tenant_id: UUID) -> bool:
        """False in Shadow, or when the client has no Intake employee: nothing charges."""
        ...

    async def sender(self, tenant_id: UUID) -> tuple[str, str]:
        """The practice name and call-back phone for a receipt."""
        ...


class Receipts(Protocol):
    """A receipt to the patient through `messaging`, which checks the patient's consent."""

    async def send(
        self, tenant_id: UUID, contact_id: UUID, charge_id: UUID, text: str, *, key: str
    ) -> bool:
        """True when a message was made; False with no address or no consent."""
        ...


# ---- working claims (parity batch: holds, notes, appeals, assignment, forms) -------------


class HoldReader(Protocol):
    async def holds(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[ClaimHold]:
        """The claim's holds, open and released, newest first."""
        ...


class WorkStore(HoldReader, Protocol):
    # holds
    async def add_hold(self, hold: ClaimHold) -> None:
        """The database refuses a second open hold of one kind on a claim."""
        ...

    async def save_hold(self, hold: ClaimHold) -> None: ...

    async def get_hold(self, tenant_id: UUID, hold_id: UUID) -> ClaimHold | None: ...

    async def open_holds(
        self, tenant_id: UUID, *, kind: str | None = None
    ) -> builtins.list[ClaimHold]:
        """Every open hold (of a kind), oldest first."""
        ...

    # notes
    async def add_note(self, note: ClaimNote) -> None: ...

    async def save_note(self, note: ClaimNote) -> None:
        """Its status and closing only: the text never changes."""
        ...

    async def get_note(self, tenant_id: UUID, note_id: UUID) -> ClaimNote | None: ...

    async def notes(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[ClaimNote]:
        """Newest first, each with its comments oldest first."""
        ...

    async def add_comment(self, tenant_id: UUID, comment: NoteComment) -> None: ...

    # appeals
    async def add_appeal(self, appeal: Appeal) -> None: ...

    async def save_appeal(self, appeal: Appeal) -> None: ...

    async def get_appeal(self, tenant_id: UUID, appeal_id: UUID) -> Appeal | None: ...

    async def appeals(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[Appeal]: ...

    # what a biller types on a claim
    async def details(self, tenant_id: UUID, claim_id: UUID) -> ClaimWorkDetails | None: ...

    async def save_details(self, details: ClaimWorkDetails) -> None:
        """Adds or replaces the claim's details."""
        ...

    # assignment
    async def assignment(self, tenant_id: UUID, claim_id: UUID) -> Assignment | None: ...

    async def assign(self, assignment: Assignment) -> None:
        """Adds or replaces the claim's assignment."""
        ...

    async def unassign(self, tenant_id: UUID, claim_id: UUID) -> None: ...

    # the work list
    async def work_rows(
        self, tenant_id: UUID, where: WorkFilter, *, today: date, limit: int, offset: int
    ) -> tuple[builtins.list[WorkRow], int]:
        """Claims still worked, oldest status first."""
        ...

    async def buckets(
        self, tenant_id: UUID, *, today: date, assigned_to: UUID | None
    ) -> builtins.list[BucketCount]: ...

    # write-offs
    async def write_off_candidates(
        self, tenant_id: UUID, *, max_cents: int, older_than: date, today: date, limit: int
    ) -> builtins.list[WriteOffCandidate]: ...

    async def add_batch(self, batch: WriteOffBatch) -> None: ...

    async def save_batch(self, batch: WriteOffBatch) -> None:
        """Its decision and each item's result."""
        ...

    async def lock_batch(self, tenant_id: UUID, batch_id: UUID) -> WriteOffBatch | None: ...

    async def batches(
        self, tenant_id: UUID, *, status: str | None, limit: int, offset: int
    ) -> tuple[builtins.list[WriteOffBatch], int]: ...

    async def next_number(self, tenant_id: UUID, series: str) -> str: ...

    # forms
    async def add_print(self, printed: ClaimPrint) -> None: ...

    async def prints(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[ClaimPrint]:
        """Newest first."""
        ...

    async def payer_forms(self, tenant_id: UUID) -> builtins.list[PayerForm]: ...

    async def payer_form(self, tenant_id: UUID, payer_id: str) -> PayerForm | None: ...

    async def save_payer_form(self, form: PayerForm) -> None: ...

    async def remove_payer_form(self, tenant_id: UUID, payer_id: str) -> None: ...

    # settings
    async def work_settings(self, tenant_id: UUID) -> WorkSettings | None: ...

    async def save_work_settings(self, settings: WorkSettings) -> None: ...


class Files(Protocol):
    """A file kept as a document of a record, by `documents`."""

    async def keep(
        self,
        tenant_id: UUID,
        by: UUID | None,
        *,
        owner_type: str,
        owner_id: UUID,
        title: str,
        data: bytes,
        content_type: str,
    ) -> UUID: ...


class SheetPrinter(Protocol):
    """Turns a laid-out sheet into a PDF."""

    def pdf(self, sheet: Sheet) -> bytes: ...


class FormFacts(Protocol):
    """What a paper claim form needs beyond the claim (the patient, the insured, the payer,
    the billing provider and its tax id), asked of `contacts`, `coverage` and `tenants` at
    the moment it is printed. Never kept by billing."""

    async def facts(self, tenant_id: UUID, claim: Claim) -> ClaimFormFacts: ...


class Payers(Protocol):
    async def appeal_days(self, tenant_id: UUID, payer_id: str) -> int:
        """Days after a denial the payer takes an appeal (60 when not known)."""
        ...


class Members(Protocol):
    """Whether a person is one of the organization's people, asked of `tenants`."""

    async def is_member(self, tenant_id: UUID, user_id: UUID) -> bool: ...


# ---- statements, facility invoices and reminders ------------------------------------------


class StatementStore(Protocol):
    async def cycles(self, tenant_id: UUID) -> builtins.list[StatementCycle]: ...

    async def get_cycle(self, tenant_id: UUID, cycle_id: UUID) -> StatementCycle | None: ...

    async def save_cycle(self, cycle: StatementCycle) -> None:
        """Adds or replaces it."""
        ...

    async def add_run(self, run: StatementRun) -> None:
        """The database refuses a second run of a cycle on one day."""
        ...

    async def run_on(self, tenant_id: UUID, cycle_id: UUID, day: date) -> StatementRun | None: ...

    async def lock_run(self, tenant_id: UUID, run_id: UUID) -> StatementRun | None: ...

    async def save_run(self, run: StatementRun) -> None: ...

    async def runs(
        self, tenant_id: UUID, *, limit: int, offset: int
    ) -> tuple[builtins.list[StatementRun], int]: ...

    async def add_detail(self, detail: StatementDetail) -> None: ...

    async def detail(self, tenant_id: UUID, invoice_id: UUID) -> StatementDetail | None: ...

    async def details_of_run(
        self, tenant_id: UUID, run_id: UUID
    ) -> builtins.list[StatementDetail]: ...

    async def last_details(
        self, tenant_id: UUID, contact_id: UUID, cycle_id: UUID
    ) -> builtins.list[StatementDetail]:
        """The contact's statements of the cycle, newest first."""
        ...

    async def add_print(self, printed: StatementPrint) -> None: ...

    async def prints(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[StatementPrint], int]: ...

    async def patient_balances(self, tenant_id: UUID) -> builtins.list[tuple[UUID, int]]:
        """Each contact whose patient side owes more than nothing, with what it owes."""
        ...

    async def last_patient_payment(self, tenant_id: UUID, contact_id: UUID) -> datetime | None: ...

    async def open_statements(self, tenant_id: UUID) -> builtins.list[Invoice]:
        """Open statements, oldest first."""
        ...

    # facility invoices
    async def add_facility_invoice(self, invoice: FacilityInvoice) -> None: ...

    async def lock_facility_invoice(
        self, tenant_id: UUID, invoice_id: UUID
    ) -> FacilityInvoice | None: ...

    async def get_facility_invoice(
        self, tenant_id: UUID, invoice_id: UUID
    ) -> FacilityInvoice | None: ...

    async def save_facility_invoice(self, invoice: FacilityInvoice) -> None:
        """Its status, document and each line's paid amount."""
        ...

    async def facility_invoices(
        self,
        tenant_id: UUID,
        *,
        facility_id: UUID | None,
        limit: int,
        offset: int,
        contact_id: UUID | None = None,
        status: str | None = None,
    ) -> tuple[builtins.list[FacilityInvoice], int]: ...

    async def add_facility_payment(self, payment: FacilityPayment) -> None:
        """The database refuses the same reference twice on one invoice."""
        ...

    async def facility_payments(
        self, tenant_id: UUID, invoice_id: UUID
    ) -> builtins.list[FacilityPayment]: ...

    # reminders
    async def add_reminder(self, reminder: BalanceReminder) -> None: ...

    async def reminders(
        self,
        tenant_id: UUID,
        *,
        invoice_id: UUID | None = None,
        contact_id: UUID | None = None,
        limit: int = 200,
    ) -> builtins.list[BalanceReminder]:
        """Newest first."""
        ...


class Mailing(Protocol):
    """Names and addresses for printed statements and invoices, asked of `contacts`,
    `tenants` and `directory` when a sheet is laid out."""

    async def contact(self, tenant_id: UUID, contact_id: UUID) -> Addressee | None: ...

    async def sender(self, tenant_id: UUID) -> tuple[Addressee, str]:
        """The client's billing name and address, and its phone."""
        ...

    async def facility(self, tenant_id: UUID, facility_id: UUID) -> Addressee | None:
        """A directory place, or None when it is not the client's."""
        ...


class Reminders(Protocol):
    """A balance reminder through `messaging`, which asks the patient's consent."""

    async def send(
        self, tenant_id: UUID, contact_id: UUID, invoice_id: UUID, text: str, *, key: str
    ) -> tuple[str, UUID | None]:
        """("sent", message id), ("blocked", message id) or ("no_address", None)."""
        ...


# ---- claim files and the client's clearinghouse (final parity round) ----------------------


class HouseChooser(Protocol):
    """Which clearinghouse an organization's claims go through: its name ("files" and
    "none" mean a person sends them) and the connected clearinghouse, if any."""

    async def house_for(self, tenant_id: UUID) -> tuple[str, Clearinghouse | None]: ...


class DetailsSource(Protocol):
    """What a claim needs on its way to a payer beyond what billing keeps, read as it is
    sent and never kept."""

    async def details(self, tenant_id: UUID, claim: Claim) -> ClaimDetails | None: ...


@runtime_checkable
class LineNotes(Protocol):
    """A `DetailsSource` that also gives each claim line its note: the claim narrative of
    the fee line that priced the line's charge."""

    async def line_notes(self, tenant_id: UUID, charge_ids: Sequence[UUID]) -> dict[UUID, str]: ...


@runtime_checkable
class ClaimLineNotes(Protocol):
    """A `DetailsSource` that also gives a claim line the narrative a person accepted for it
    (workstream 15, `coding`), sent in place of the fee line's claim note. A line nobody
    accepted one for is left out and sends what it sent before."""

    async def claim_line_notes(self, tenant_id: UUID, claim_id: UUID) -> dict[UUID, str]: ...


class Narratives(Protocol):
    async def narratives(self, tenant_id: UUID, charge_ids: Sequence[UUID]) -> dict[UUID, str]:
        """Each charge's fee line narrative, by charge id; charges without one are left out."""
        ...


class ClinicalSource(Protocol):
    """A claim's clinical answers (onset and last-seen dates, paperwork) as kept."""

    async def clinical(self, tenant_id: UUID, claim_id: UUID) -> ClinicalFields | None: ...
