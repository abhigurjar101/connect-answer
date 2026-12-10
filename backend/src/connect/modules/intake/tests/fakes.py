"""In-memory storage and a ready-made world for intake tests. All data is invented."""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

from connect.integrations.ports import (
    DmeSystem,
    EligibilityAnswer,
    EligibilityRequest,
    PatientMessaging,
    PaymentEvent,
    PaymentResult,
    PaymentSession,
    PaymentState,
    RefundResult,
)
from connect.modules.contacts.application.contacts import ContactService
from connect.modules.contacts.application.profiles import PatientProfileService
from connect.modules.contacts.domain.lists import DEFAULT_LISTS as CONTACT_LISTS
from connect.modules.contacts.domain.lists import OWNER as CONTACTS_LISTS
from connect.modules.contacts.tests.fakes import MemoryContactStore, MemoryProfileStore
from connect.modules.coverage.application.authorizations import AuthorizationService
from connect.modules.coverage.application.eligibility import EligibilityService
from connect.modules.coverage.application.payers import PayerService
from connect.modules.coverage.application.policies import PolicyService
from connect.modules.coverage.domain.lists import OWNER as COVERAGE_LISTS
from connect.modules.coverage.domain.policies import by_benefit_order
from connect.modules.coverage.tests.fakes import (
    MemoryAuthorizationStore,
    MemoryPayerStore,
    MemoryPolicyStore,
    MemoryResultStore,
)
from connect.modules.directory.application.service import DirectoryService
from connect.modules.directory.domain.lists import OWNER as DIRECTORY_LISTS
from connect.modules.directory.tests.fakes import MemoryDirectoryStore
from connect.modules.documents.application.service import DocumentService
from connect.modules.documents.domain.documents import ORIGINALS_REFUSED
from connect.modules.documents.domain.lists import OWNER as DOCUMENTS_LISTS
from connect.modules.documents.tests.fakes import MemoryDocumentStore
from connect.modules.intake.application.communications import MessageDesk
from connect.modules.intake.application.compliance import ComplianceDesk
from connect.modules.intake.application.desk import IntakeDesk
from connect.modules.intake.application.engine import Engine
from connect.modules.intake.application.patients import FollowContactMerges, PatientRecords
from connect.modules.intake.application.ports import (
    CardPayments,
    IntakeAgent,
    LinkGuard,
    Opportunity,
    OpportunityRule,
    Outside,
)
from connect.modules.intake.application.steps import PatientSteps
from connect.modules.intake.domain.case import (
    Activity,
    Case,
    Fax,
    NeedsYou,
    Note,
    OutsideAction,
)
from connect.modules.intake.domain.lcd import Lcd
from connect.modules.intake.domain.lists import DEFAULT_LISTS, OWNER
from connect.modules.intake.domain.messages import (
    CASE_RECORD,
    SentMessage,
    intake_message,
    shared_message,
)
from connect.modules.intake.domain.orders import Order, Patient
from connect.modules.intake.domain.pages import FaxVersion, history
from connect.modules.intake.domain.paperwork import Signature
from connect.modules.intake.domain.patients import patient_of
from connect.modules.intake.domain.process import PROCESS_RULE_KIND, clean_process
from connect.modules.intake.domain.rules import Branch, FeeLine, Payer, Requirement, RuleSet
from connect.modules.intake.domain.setup import Appointment, Payment
from connect.modules.intake.domain.templates import TEMPLATES as INTAKE_TEMPLATES
from connect.modules.intake.domain.templates import MessageKind, Template
from connect.modules.intake.domain.workflow import TEAM, Autonomy, Settings, SubEmployee
from connect.modules.intake.infrastructure.form_pdf import PillowFormPrinter
from connect.modules.intake.infrastructure.simulators import (
    KeywordSorter,
    LabelReader,
    Outbox,
    SimulatedAuthorization,
    SimulatedDme,
    SimulatedEligibility,
    SimulatedSameOrSimilar,
    TextWords,
)
from connect.modules.messaging.application.service import MessagingService
from connect.modules.messaging.domain.messages import Message as SharedMessage
from connect.modules.messaging.domain.messages import Reach
from connect.modules.messaging.tests.fakes import MemoryMessagingStore
from connect.modules.reference.application.lists import ListRegistry, OwnerLists, ReferenceLists
from connect.modules.reference.domain.hcpcs import HcpcsCode
from connect.modules.reference.tests.fakes import MemoryListStore
from connect.modules.rules.domain.rules import RuleSet as SharedRuleSet
from connect.modules.rules.domain.rules import clean_lookup, clean_scope, resolve
from connect.platform.common.errors import ConflictError, NotFoundError, PermissionDeniedError

NOW = datetime(2026, 11, 23, 15, 0, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
RULES_CPAP = UUID("55555555-5555-4555-8555-555555555555")


class MemoryFiles:
    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}

    async def put(self, *, key: str, data: bytes, content_type: str) -> str:
        self.data[key] = data
        return key

    async def get(self, *, key: str) -> bytes:
        return self.data[key]


class MemoryStore:
    def __init__(self) -> None:
        self.agents: dict[UUID, IntakeAgent] = {}
        self.faxes: dict[UUID, Fax] = {}
        self.cases: dict[UUID, Case] = {}
        self.orders: dict[UUID, Order] = {}
        self.needs: dict[UUID, NeedsYou] = {}
        self.log: list[Activity] = []
        self.rules: dict[UUID, RuleSet] = {}
        self.fees: list[FeeLine] = []
        self.lcds: dict[str, Lcd] = {}
        self.hcpcs: dict[str, HcpcsCode] = {}
        self.actions: dict[str, OutsideAction] = {}
        self.opportunity_rule_list: list[OpportunityRule] = []
        self.found: list[Opportunity] = []
        self.numbers: dict[str, int] = {}
        self.note_rows: dict[UUID, Note] = {}
        self.seen_keys: set[str] = set()
        self.versions: list[FaxVersion] = []
        # The words read on a fax's pages, kept by documents as its search index.
        self.fax_words: dict[UUID, tuple[int, list[str]]] = {}
        # Who holds `documents.originals.see`, and each version from before a redaction
        # that was opened (documents audits it).
        self.originals: set[UUID] = {USER}
        self.original_reads: list[tuple[UUID, int, UUID]] = []
        self.template_rows: dict[tuple[str, str], Template] = {}
        # The messages, kept as the `messaging` module keeps them.
        self.messaging_rows = MemoryMessagingStore()
        self.signature_rows: list[Signature] = []
        self.appointment_rows: dict[UUID, Appointment] = {}
        self.payment_rows: dict[UUID, Payment] = {}
        # The saved-card side of the payment link (billing's), or None: not connected.
        self.cards: CardPayments | None = None
        self.guards: dict[tuple[UUID, UUID], LinkGuard] = {}
        self.slot_locks: list[datetime] = []
        self.case_locks: list[UUID] = []
        self.case_reads = 0
        """How many reads of cases by id were made, one or many at a time."""
        # The client's processes, kept as `rules` keeps them.
        self.process_sets: list[SharedRuleSet] = []
        self.today: date = NOW.date()

    async def agent(self, tenant_id: UUID) -> IntakeAgent | None:
        return self.agents.get(tenant_id)

    async def fill_list_columns(self, tenant_id: UUID, *, limit: int) -> int:
        """The SQL store fills t_0061's list columns for older orders; memory keeps none."""
        return 0

    async def save_agent(self, agent: IntakeAgent) -> None:
        self.agents[agent.tenant_id] = agent

    async def add_fax(self, fax: Fax) -> None:
        self.faxes[fax.id] = fax

    async def get_fax(self, tenant_id: UUID, fax_id: UUID) -> Fax | None:
        return self.faxes.get(fax_id)

    async def lock_fax(self, tenant_id: UUID, fax_id: UUID) -> Fax | None:
        # One request at a time in memory: nothing to hold.
        return self.faxes.get(fax_id)

    async def save_fax(self, fax: Fax) -> None:
        self.faxes[fax.id] = fax

    async def list_faxes(
        self, tenant_id: UUID, *, limit: int, since: datetime | None = None
    ) -> builtins.list[Fax]:
        found = [fax for fax in self.faxes.values() if since is None or fax.received_at >= since]
        return sorted(found, key=lambda fax: fax.received_at, reverse=True)[:limit]

    async def get_faxes(self, tenant_id: UUID, fax_ids: Sequence[UUID]) -> builtins.list[Fax]:
        return [self.faxes[fax_id] for fax_id in set(fax_ids) if fax_id in self.faxes]

    async def near_copies(
        self, tenant_id: UUID, *, sender: str, first_pages: str, since: datetime, exclude: UUID
    ) -> builtins.list[Fax]:
        found = [
            fax
            for fax in self.faxes.values()
            if fax.tenant_id == tenant_id
            and fax.id != exclude
            and fax.sender == sender
            and fax.first_pages == first_pages
            and fax.received_at >= since
        ]
        return sorted(found, key=lambda fax: fax.received_at)

    async def fax_versions(self, tenant_id: UUID, fax_id: UUID) -> builtins.list[FaxVersion]:
        return sorted(
            (v for v in self.versions if v.fax_id == fax_id), key=lambda version: version.number
        )

    async def add_fax_version(self, version: FaxVersion) -> None:
        assert all(
            (v.fax_id, v.number) != (version.fax_id, version.number) for v in self.versions
        ), "a version is never written twice"
        if version.action == "redact":
            # As documents does: every earlier version still shows what was painted over.
            self.versions = [
                replace(v, restricted=True)
                if v.fax_id == version.fax_id and v.number < version.number
                else v
                for v in self.versions
            ]
        self.versions.append(version)

    async def index_fax_words(
        self, tenant_id: UUID, fax_id: UUID, version: int, pages: Sequence[str]
    ) -> None:
        # As documents keeps the search index of the version in force.
        self.fax_words[fax_id] = (version, list(pages))

    async def open_fax_version(
        self, tenant_id: UUID, fax_id: UUID, number: int, *, by: UUID
    ) -> FaxVersion:
        fax = self.faxes[fax_id]
        found = next(
            (
                v
                for v in history(fax, await self.fax_versions(tenant_id, fax_id))
                if v.number == number
            ),
            None,
        )
        if found is None:
            raise NotFoundError("that version of the document is not kept")
        if found.restricted and found.number != fax.version:
            if by not in self.originals:
                raise PermissionDeniedError(ORIGINALS_REFUSED)
            self.original_reads.append((fax_id, number, by))
        return found

    async def next_number(self, tenant_id: UUID, prefix: str) -> str:
        self.numbers[prefix] = self.numbers.get(prefix, 0) + 1
        return f"{prefix}-{self.numbers[prefix]:06d}"

    async def add_case(self, case: Case) -> None:
        self.cases[case.id] = case

    async def get_case(self, tenant_id: UUID, case_id: UUID) -> Case | None:
        self.case_reads += 1
        return self.cases.get(case_id)

    async def lock_case(self, tenant_id: UUID, case_id: UUID) -> Case | None:
        # One request at a time in memory: nothing to hold.
        self.case_locks.append(case_id)
        return self.cases.get(case_id)

    async def save_case(self, case: Case) -> None:
        self.cases[case.id] = case

    async def list_cases(
        self, tenant_id: UUID, *, limit: int, since: datetime | None = None
    ) -> builtins.list[Case]:
        cases = [c for c in self.cases.values() if since is None or c.created_at >= since]
        return sorted(cases, key=lambda case: case.number, reverse=True)[:limit]

    async def work_cases(self, tenant_id: UUID, *, finished_limit: int) -> builtins.list[Case]:
        newest = sorted(self.cases.values(), key=lambda case: case.number, reverse=True)
        working = [case for case in newest if case.state not in ("done", "closed")]
        finished = [case for case in newest if case.state in ("done", "closed")]
        kept = {case.id for case in (*working, *finished[:finished_limit])}
        return [case for case in newest if case.id in kept]

    async def get_cases(self, tenant_id: UUID, case_ids: Sequence[UUID]) -> builtins.list[Case]:
        self.case_reads += 1
        return [self.cases[case_id] for case_id in dict.fromkeys(case_ids) if case_id in self.cases]

    async def cases_of_faxes(self, tenant_id: UUID, fax_ids: Sequence[UUID]) -> builtins.list[Case]:
        wanted = set(fax_ids)
        return [case for case in self.cases.values() if case.fax_id in wanted]

    async def compliance_cases(self, tenant_id: UUID) -> builtins.list[Case]:
        newest = sorted(self.cases.values(), key=lambda case: case.number, reverse=True)
        return [
            case
            for case in newest
            if (case.order_id is not None and case.state != "closed")
            or (
                case.patient_id is not None
                and any(doc.kind == "chart_notes" for doc in case.documents)
            )
        ]

    async def due_cases(self, tenant_id: UUID, now: datetime) -> builtins.list[Case]:
        return [
            case
            for case in self.cases.values()
            if case.state == "running"
            or (
                case.state in ("waiting", "done")
                and case.wait_until is not None
                and case.wait_until <= now
            )
        ]

    async def case_for_order(self, tenant_id: UUID, order_id: UUID) -> Case | None:
        return next((case for case in self.cases.values() if case.order_id == order_id), None)

    async def cases_of_patient(self, tenant_id: UUID, patient_id: UUID) -> builtins.list[Case]:
        return [case for case in self.cases.values() if case.patient_id == patient_id]

    async def repoint_patient(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        for case in list(self.cases.values()):
            if case.patient_id == from_id:
                self.cases[case.id] = replace(case, patient_id=to_id)
        for order in list(self.orders.values()):
            if order.patient_id == from_id:
                self.orders[order.id] = replace(order, patient_id=to_id)
        self.found = [
            replace(o, patient_id=to_id) if o.patient_id == from_id else o for o in self.found
        ]

    async def orders_of(self, tenant_id: UUID, patient_id: UUID) -> builtins.list[Order]:
        return [order for order in self.orders.values() if order.patient_id == patient_id]

    async def add_order(self, order: Order) -> None:
        self.orders[order.id] = order

    async def get_order(self, tenant_id: UUID, order_id: UUID) -> Order | None:
        return self.orders.get(order_id)

    async def get_orders(self, tenant_id: UUID, order_ids: Sequence[UUID]) -> builtins.list[Order]:
        return [self.orders[order_id] for order_id in order_ids if order_id in self.orders]

    async def save_order(self, order: Order) -> None:
        self.orders[order.id] = order

    async def expiring_orders(self, tenant_id: UUID, before: str) -> builtins.list[Order]:
        return [
            order
            for order in self.orders.values()
            if order.authorization_expires
            and order.authorization_expires <= before
            and not order.expiry_alerted
        ]

    async def add_item(self, item: NeedsYou) -> None:
        self.needs[item.id] = item

    async def get_item(self, tenant_id: UUID, item_id: UUID) -> NeedsYou | None:
        return self.needs.get(item_id)

    async def save_item(self, item: NeedsYou) -> None:
        self.needs[item.id] = item

    async def items(
        self, tenant_id: UUID, *, open_only: bool = True, case_id: UUID | None = None
    ) -> builtins.list[NeedsYou]:
        return [
            item
            for item in self.needs.values()
            if (not open_only or item.state == "open")
            and (case_id is None or item.case_id == case_id)
        ]

    async def add_activity(self, activity: Activity) -> None:
        self.log.append(activity)

    async def activity(
        self, tenant_id: UUID, *, limit: int, case_id: UUID | None = None
    ) -> builtins.list[Activity]:
        lines = [line for line in self.log if case_id is None or line.case_id == case_id]
        return lines[::-1][:limit]

    async def rule_sets(
        self, tenant_id: UUID, *, every_version: bool = False
    ) -> builtins.list[RuleSet]:
        newest: dict[tuple[str, str, str], int] = {}
        for rule in self.rules.values():
            key = (rule.hcpcs, rule.payer_id, rule.source)
            newest[key] = max(newest.get(key, 0), rule.version)
        marked = [
            replace(rule, current=newest[(rule.hcpcs, rule.payer_id, rule.source)] == rule.version)
            for rule in self.rules.values()
        ]
        return marked if every_version else [rule for rule in marked if rule.current]

    async def save_rule_set(
        self, tenant_id: UUID, rule_set: RuleSet, *, by: UUID | None = None
    ) -> RuleSet:
        self.rules[rule_set.id] = rule_set
        return rule_set

    async def process(self, tenant_id: UUID, scope: Mapping[str, str]) -> SharedRuleSet | None:
        # As `rules` resolves it: the most specific approved version current today.
        lookup = clean_lookup(PROCESS_RULE_KIND, scope)
        return resolve(PROCESS_RULE_KIND, self.process_sets, lookup, self.today)

    async def processes(self, tenant_id: UUID) -> builtins.list[SharedRuleSet]:
        return sorted(self.process_sets, key=lambda s: s.updated_at, reverse=True)

    async def process_set(self, tenant_id: UUID, rule_set_id: UUID) -> SharedRuleSet | None:
        return next((s for s in self.process_sets if s.id == rule_set_id), None)

    async def fee_lines(self, tenant_id: UUID) -> builtins.list[FeeLine]:
        return list(self.fees)

    async def replace_fee_lines(self, tenant_id: UUID, lines: Sequence[FeeLine]) -> None:
        self.fees = list(lines)

    async def lcd_references(self, tenant_id: UUID) -> builtins.list[Lcd]:
        return [self.lcds[key] for key in sorted(self.lcds)]

    async def save_lcd_references(self, tenant_id: UUID, lcds: Sequence[Lcd]) -> None:
        for lcd in lcds:
            self.lcds[lcd.lcd_id] = lcd

    async def hcpcs_codes(self, tenant_id: UUID, codes: Sequence[str]) -> dict[str, HcpcsCode]:
        return {code: self.hcpcs[code] for code in codes if code in self.hcpcs}

    async def get_action(self, tenant_id: UUID, key: str) -> OutsideAction | None:
        return self.actions.get(key)

    async def save_action(self, action: OutsideAction) -> None:
        self.actions[action.key] = action

    async def opportunity_rules(self, tenant_id: UUID) -> builtins.list[OpportunityRule]:
        return list(self.opportunity_rule_list)

    async def replace_opportunity_rules(
        self, tenant_id: UUID, rules: Sequence[OpportunityRule]
    ) -> None:
        self.opportunity_rule_list = list(rules)

    async def add_opportunity(self, opportunity: Opportunity) -> None:
        self.found.append(opportunity)

    async def opportunities(self, tenant_id: UUID) -> builtins.list[Opportunity]:
        return [item for item in self.found if not item.dismissed]

    async def dismiss_opportunity(self, tenant_id: UUID, opportunity_id: UUID) -> None:
        self.found = [
            replace(item, dismissed=True) if item.id == opportunity_id else item
            for item in self.found
        ]

    async def seen(self, tenant_id: UUID, keys: Sequence[str]) -> bool:
        return any(key in self.seen_keys for key in keys)

    async def mark_seen(self, tenant_id: UUID, keys: Sequence[str], fax_id: UUID) -> None:
        self.seen_keys.update(keys)

    async def add_note(self, note: Note) -> None:
        self.note_rows[note.id] = note

    async def get_note(self, tenant_id: UUID, note_id: UUID) -> Note | None:
        return self.note_rows.get(note_id)

    async def save_note(self, note: Note) -> None:
        self.note_rows[note.id] = note

    async def notes(
        self, tenant_id: UUID, *, case_id: UUID | None = None, open_only: bool = False
    ) -> builtins.list[Note]:
        found = [
            note
            for note in self.note_rows.values()
            if (case_id is None or note.case_id == case_id)
            and (not open_only or note.state == "open")
        ]
        return sorted(found, key=lambda note: note.created_at, reverse=True)

    async def case_by_reference(self, tenant_id: UUID, reference: str) -> Case | None:
        return next(
            (c for c in self.cases.values() if reference and c.form_reference == reference),
            None,
        )

    async def templates(self, tenant_id: UUID) -> builtins.list[Template]:
        return list(self.template_rows.values())

    async def template(self, tenant_id: UUID, kind: MessageKind, channel: str) -> Template | None:
        return self.template_rows.get((kind, channel))

    async def save_template(self, template: Template) -> None:
        self.template_rows[(template.kind, template.channel)] = template

    @property
    def message_rows(self) -> dict[UUID, SentMessage]:
        """Intake's messages as Intake reads them, by id, in the order they were added."""
        found: dict[UUID, SentMessage] = {}
        for ident, row in self.messaging_rows.rows.items():
            message = intake_message(row)
            if message is not None:
                found[ident] = message
        return found

    async def add_message(self, message: SentMessage) -> None:
        await self.messaging_rows.add_message(shared_message(message))

    async def save_message(self, message: SentMessage) -> None:
        await self.messaging_rows.save_message(shared_message(message))

    async def get_message(self, tenant_id: UUID, message_id: UUID) -> SentMessage | None:
        found = await self.messaging_rows.get_message(tenant_id, message_id)
        return intake_message(found) if found is not None else None

    async def messages(self, tenant_id: UUID, case_id: UUID) -> builtins.list[SentMessage]:
        found, _total = await self.messaging_rows.messages(
            tenant_id, record_type=CASE_RECORD, record_id=case_id, limit=500
        )
        return _intake(found)

    async def due_messages(self, tenant_id: UUID, now: datetime) -> builtins.list[SentMessage]:
        return _intake(
            await self.messaging_rows.due(
                tenant_id, now, module="intake", words_kept=False, limit=200
            )
        )

    async def message_by_provider(self, tenant_id: UUID, provider_id: str) -> SentMessage | None:
        found = await self.messaging_rows.by_provider(tenant_id, provider_id)
        return intake_message(found) if found is not None else None

    async def add_signature(self, signature: Signature) -> None:
        if any(
            (s.case_id, s.document) == (signature.case_id, signature.document)
            for s in self.signature_rows
        ):
            raise ConflictError("this document is already signed")
        self.signature_rows.append(signature)

    async def signatures(self, tenant_id: UUID, case_id: UUID) -> builtins.list[Signature]:
        return [s for s in self.signature_rows if s.case_id == case_id]

    async def add_appointment(self, appointment: Appointment) -> None:
        assert appointment.id not in self.appointment_rows
        self.appointment_rows[appointment.id] = appointment

    async def save_appointment(self, appointment: Appointment) -> None:
        self.appointment_rows[appointment.id] = appointment

    async def appointments(self, tenant_id: UUID, case_id: UUID) -> builtins.list[Appointment]:
        found = [a for a in self.appointment_rows.values() if a.case_id == case_id]
        return sorted(found, key=lambda a: a.requested_at)

    async def taken_slots(
        self, tenant_id: UUID, start: datetime, end: datetime
    ) -> builtins.list[datetime]:
        return [
            a.starts_at
            for a in self.appointment_rows.values()
            if a.status != "cancelled" and start <= a.starts_at < end
        ]

    async def lock_slot(self, tenant_id: UUID, starts_at: datetime) -> None:
        # One request at a time in memory: nothing to hold.
        self.slot_locks.append(starts_at)

    async def payment(self, tenant_id: UUID, case_id: UUID) -> Payment | None:
        return next((p for p in self.payment_rows.values() if p.case_id == case_id), None)

    async def save_payment(self, payment: Payment) -> None:
        self.payment_rows[payment.id] = payment

    def card_payments(self) -> CardPayments | None:
        return self.cards

    async def link_guard(self, tenant_id: UUID, case_id: UUID) -> LinkGuard:
        return self.guards.get((tenant_id, case_id), LinkGuard(tenant_id, case_id))

    async def save_link_guard(self, guard: LinkGuard) -> None:
        self.guards[(guard.tenant_id, guard.case_id)] = guard

    async def clear_link_tries(self, tenant_id: UUID, case_id: UUID) -> None:
        found = self.guards.get((tenant_id, case_id))
        if found is not None:
            self.guards[(tenant_id, case_id)] = LinkGuard(
                tenant_id, case_id, feedback_at=found.feedback_at
            )

    async def active_orders(self, tenant_id: UUID) -> builtins.list[Order]:
        return [order for order in self.orders.values() if order.state != "cancelled"]

    async def compliance_messages(self, tenant_id: UUID) -> builtins.list[SentMessage]:
        found, _total = await self.messaging_rows.messages(
            tenant_id, module="intake", template_key="compliance_request", limit=5000
        )
        return _intake(found)

    async def outgoing_messages(
        self, tenant_id: UUID, kinds: Sequence[MessageKind], *, limit: int = 1000
    ) -> builtins.list[SentMessage]:
        found: list[SentMessage] = []
        for kind in dict.fromkeys(kinds):
            rows, _total = await self.messaging_rows.messages(
                tenant_id, module="intake", template_key=kind, limit=limit
            )
            found.extend(_intake(rows))
        return sorted(found, key=lambda message: message.created_at, reverse=True)


def _intake(found: Sequence[SharedMessage]) -> builtins.list[SentMessage]:
    return [message for message in map(intake_message, found) if message is not None]


class ContactsReach:
    """Whether a contact may be reached, as the host asks the contacts module."""

    def __init__(self, store: MemoryContactStore) -> None:
        self._store = store

    async def reach(self, tenant_id: UUID, contact_id: UUID) -> Reach:
        person = await self._store.get(tenant_id, contact_id)
        if person is None:
            return Reach(found=False)
        consent = await self._store.consent(tenant_id, contact_id)
        return Reach(
            found=True,
            active=person.active,
            merged=person.merged_into is not None,
            do_not_contact=person.do_not_contact,
            text=consent.text,
            email=consent.email,
            call=consent.call,
            phone=consent.phone,
            email_address=consent.email_address,
            time_zone=person.time_zone,
        )

    async def set_text_consent(
        self, tenant_id: UUID, contact_id: UUID, agreed: bool, phone: str
    ) -> bool:
        before = await self._store.consent(tenant_id, contact_id)
        after = replace(before, text=agreed, phone=phone if agreed else before.phone)
        await self._store.save_consent(tenant_id, contact_id, after)
        return after != before


class ContactsKnown:
    """Whether a contact exists, as the host asks the contacts module."""

    def __init__(self, store: MemoryContactStore) -> None:
        self._store = store

    async def exists(self, tenant_id: UUID, contact_id: UUID) -> bool:
        person = self._store.rows.get(contact_id)
        return person is not None and person.tenant_id == tenant_id


class SimplePayments:
    """A payment provider for tests: every session is paid at once, or never."""

    def __init__(self, *, pays: bool = True) -> None:
        self.pays = pays
        self.made: list[tuple[int, str]] = []

    def create_session(
        self, *, amount_cents: int, description: str, return_url: str, idempotency_key: str
    ) -> PaymentSession:
        self.made.append((amount_cents, idempotency_key))
        return PaymentSession(
            f"pay-{idempotency_key}", f"https://pay.example.test/{len(self.made)}"
        )

    def status(self, session_id: str) -> PaymentState:
        return "paid" if self.pays else "pending"

    def result(self, session_id: str) -> PaymentResult:
        state = self.status(session_id)
        return PaymentResult(
            session_id,
            state,
            provider_ref=f"txn-{session_id}" if state == "paid" else "",
            amount_cents=self.made[-1][0] if self.made and state == "paid" else 0,
        )

    def capture(self, session_id: str) -> PaymentResult:
        return self.result(session_id)

    def refund(self, *, provider_ref: str, amount_cents: int, idempotency_key: str) -> RefundResult:
        return RefundResult("refunded", f"rfd-{idempotency_key}", amount_cents)

    def verify_event(self, *, body: bytes, signature: str) -> PaymentEvent | None:
        return None


class PayerEligibility(SimulatedEligibility):
    """Answers like the simulator, but as a payer's own system would: not marked simulated.
    Tests use it so an order can reach high confidence."""

    def check(self, request: EligibilityRequest) -> EligibilityAnswer:
        return replace(super().check(request), simulated=False)


CPAP_FAX = """DME ORDER FORM
Patient: Testa Sampleton
DOB: 03/04/1957   Phone: (555) 010-0142
Address: 12 Example Street, Faketown, TX 75001
Insurance: Sample Health Plan
Member ID: ZZT0001234   Group: GRP0099
Order date: 11/02/2026
HCPCS: E0601, E0562
Diagnosis: G47.33
Ordering physician: Dr. Pat Exampleson
NPI: 1999999984   Fax: (555) 010-0199
Signed: 11/02/2026
Signature: Pat Exampleson   Length of need: 99
\fSLEEP STUDY
Patient: Testa Sampleton
AHI: 22 events per hour
"""


class SecondLabelReader(LabelReader):
    """Stands in for an independent second reading method in tests: it finds the same
    labels, but under its own method name, as a second method that agrees would. A test that
    wants both readings from one method puts the same reader in both places."""

    method = "test_second_method"


def all_at(level: Autonomy, **others: Autonomy) -> dict[SubEmployee, Autonomy]:
    levels: dict[SubEmployee, Autonomy] = {member.key: level for member in TEAM}
    for key, value in others.items():
        for member in TEAM:
            if member.key == key:
                levels[member.key] = value
    return levels


class PaperworkLog:
    """What Intake recorded on its orders' paperwork, in Intake's own words."""

    def __init__(self) -> None:
        self.lines: list[tuple[str, UUID, str, str]] = []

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
        self.lines.append(("asked", order_id, document, f"{how} {next_on} {limit}"))

    async def came_back(
        self,
        tenant_id: UUID,
        order_id: UUID,
        document: str,
        *,
        document_id: UUID,
        signed_on: str,
    ) -> None:
        self.lines.append(("came_back", order_id, document, signed_on))


@dataclass
class World:
    """A hired Intake employee with simulated outside systems and RMS-like sample data."""

    level: Autonomy = "automatic"
    store: MemoryStore = field(default_factory=MemoryStore)
    files: MemoryFiles = field(default_factory=MemoryFiles)
    outbox: Outbox = field(default_factory=Outbox)
    dme: SimulatedDme = field(default_factory=SimulatedDme)
    # A real DME connector in place of the simulator (such as Bonafide against its fake).
    dme_system: DmeSystem | None = None
    authorization: SimulatedAuthorization = field(default_factory=SimulatedAuthorization)
    clock: datetime = NOW
    # A client's own list values, kept as the `reference` module keeps them.
    list_store: MemoryListStore = field(default_factory=MemoryListStore)
    # The doctors and facilities, kept as the `directory` module keeps them.
    directory_store: MemoryDirectoryStore = field(default_factory=MemoryDirectoryStore)
    # The payers, kept as the `coverage` module keeps them.
    payer_store: MemoryPayerStore = field(default_factory=MemoryPayerStore)
    # The patients, kept as the `contacts` module keeps them: contacts and their profiles.
    contact_store: MemoryContactStore = field(default_factory=MemoryContactStore)
    profile_store: MemoryProfileStore = field(default_factory=MemoryProfileStore)
    # The policies and authorizations, kept as the `coverage` module keeps them.
    policy_store: MemoryPolicyStore = field(default_factory=MemoryPolicyStore)
    auth_store: MemoryAuthorizationStore = field(default_factory=MemoryAuthorizationStore)
    result_store: MemoryResultStore = field(default_factory=MemoryResultStore)
    # The faxes' files as documents, kept as the `documents` module keeps them.
    document_store: MemoryDocumentStore = field(default_factory=MemoryDocumentStore)
    outside: Outside = field(init=False)
    lists: OwnerLists = field(init=False)
    directory: DirectoryService = field(init=False)
    payers: PayerService = field(init=False)
    contacts: ContactService = field(init=False)
    profiles: PatientProfileService = field(init=False)
    policies: PolicyService = field(init=False)
    authorizations: AuthorizationService = field(init=False)
    results: EligibilityService = field(init=False)
    documents: DocumentService = field(init=False)
    messaging: MessagingService = field(init=False)
    engine: Engine = field(init=False)

    def __post_init__(self) -> None:
        reader = LabelReader()
        self.outside = Outside(
            files=self.files,
            link=lambda tenant, case, purpose, expires: (
                f"https://app.example.test/p/{purpose}/{case}?e={int(expires.timestamp())}"
            ),
            words=TextWords(),
            sorter=KeywordSorter(),
            first=reader,
            # Another method, so two readings that agree are worth more than one.
            second=SecondLabelReader(),
            eligibility=PayerEligibility(),
            same_similar=SimulatedSameOrSimilar(),
            authorization=self.authorization,
            fax=self.outbox,
            dme=self.dme_system or self.dme,
            forms=PillowFormPrinter(),
        )
        # As the hosts wire them: Intake sees its own lists and the directory's, and the
        # directory checks against its own and Intake's state list.
        values = ReferenceLists(self.list_store, ListRegistry((*DEFAULT_LISTS, *CONTACT_LISTS)))
        self.lists = values.for_owner(OWNER, DIRECTORY_LISTS, COVERAGE_LISTS, DOCUMENTS_LISTS)
        self.directory = DirectoryService(
            self.directory_store, values.for_owner(DIRECTORY_LISTS, OWNER), now=lambda: self.clock
        )
        self.payers = PayerService(self.payer_store)
        contact_lists = values.for_owner(CONTACTS_LISTS, OWNER)
        self.contacts = ContactService(
            self.contact_store,
            contact_lists,
            profiles=self.profile_store,
            followers=(FollowContactMerges(self.store),),
            now=lambda: self.clock,
        )
        self.profiles = PatientProfileService(
            self.profile_store, self.contact_store, contact_lists, now=lambda: self.clock
        )
        self.policies = PolicyService(
            self.policy_store,
            values.for_owner(COVERAGE_LISTS),
            ContactsKnown(self.contact_store),
            now=lambda: self.clock,
        )
        self.authorizations = AuthorizationService(
            self.auth_store, self.payer_store, now=lambda: self.clock
        )
        self.results = EligibilityService(self.result_store, self.policy_store)
        self.documents = DocumentService(
            self.document_store,
            self.files,
            values.for_owner(DOCUMENTS_LISTS),
            now=lambda: self.clock,
        )
        # As the host wires it: the one way a patient message leaves, with the consent
        # gate asking the contacts kept in memory. The outbox sends nothing.
        self.messaging = self._messaging(self.outbox)
        # What Intake records on its orders' paperwork, as the host would pass it on.
        self.paperwork = PaperworkLog()
        self.engine = Engine(
            self.store,
            self.outside,
            lists=self.lists,
            directory=self.directory,
            payers=self.payers,
            contacts=self.contacts,
            profiles=self.profiles,
            policies=self.policies,
            authorizations=self.authorizations,
            messaging=self.messaging,
            paperwork=self.paperwork,
            now=lambda: self.clock,
        )
        self.store.agents[TENANT] = IntakeAgent(
            tenant_id=TENANT,
            hired_at=NOW,
            hired_by=USER,
            settings=Settings(autonomy=all_at(self.level), practice_name="Sample Medical Supply"),
            branch=Branch("Sample Medical Supply", "1444444440", "000000001"),
        )
        self.payer_list = [
            Payer("SHP01", "Sample Health Plan", ("Sample Health",), route="availity"),
            Payer("DEMO2", "Demo Medicare Advantage", route="portal", medicare=True),
        ]
        self.store.fees = [
            FeeLine("", "E0601", 90000, True),
            FeeLine("", "E0562", 30000, False),
            FeeLine("", "E0570", 8000, False),
        ]
        self.store.rules[RULES_CPAP] = RuleSet(
            id=RULES_CPAP,
            source="client",
            hcpcs="E0601",
            payer_id="",
            version=1,
            requirements=(
                Requirement("document", "prescription", "A signed prescription"),
                Requirement("document", "study", "The sleep study"),
                Requirement("finding", "ahi", "AHI"),
                Requirement(
                    "signed_within_days", "signature", "A signature under 6 months old", 183
                ),
            ),
        )
        self.store.rules[UUID(int=2)] = RuleSet(
            id=UUID(int=2),
            source="client",
            hcpcs="E0562",
            payer_id="",
            version=1,
            requirements=(Requirement("document", "prescription", "A signed prescription"),),
        )

    def _messaging(self, provider: PatientMessaging | None) -> MessagingService:
        return MessagingService(
            self.store.messaging_rows,
            ContactsReach(self.contact_store),
            provider=provider,
            delivery=self.outbox,
            templates=INTAKE_TEMPLATES,
            self_retrying=("intake",),
            now=lambda: self.clock,
        )

    def approve_process(
        self,
        body: Mapping[str, Any],
        scope: Mapping[str, str] | None = None,
        *,
        name: str = "Sample process",
        version: int = 1,
    ) -> SharedRuleSet:
        """A process a person approved from today, as `rules` keeps it."""
        found = SharedRuleSet(
            id=UUID(int=0x9000 + len(self.store.process_sets) + 1),
            tenant_id=TENANT,
            owner=PROCESS_RULE_KIND.owner,
            kind=PROCESS_RULE_KIND.key,
            scope=clean_scope(PROCESS_RULE_KIND, scope or {}),
            version=version,
            state="approved",
            body=clean_process(body),
            created_at=self.clock,
            updated_at=self.clock,
            name=name,
            effective_from=self.clock.date(),
            created_by=USER,
            approved_at=self.clock,
            approved_by=USER,
        )
        self.store.process_sets.append(found)
        return found

    def use_provider(self, provider: PatientMessaging | None) -> None:
        """Send patient messages through this provider; None is not connected."""
        self.messaging = self._messaging(provider)
        self.engine._messaging = self.messaging  # pyright: ignore[reportPrivateUsage]

    @property
    def patients(self) -> PatientRecords:
        """The patients as Intake reads them."""
        return self.engine.patients

    def patient(self, patient_id: UUID | None) -> Patient:
        """A patient on file, read at once from the contacts kept in memory."""
        assert patient_id is not None
        person = self.contact_store.rows[patient_id]
        policies = by_benefit_order(
            p for p in self.policy_store.rows.values() if p.contact_id == patient_id and p.active
        )
        return patient_of(person, self.profile_store.rows.get(patient_id), policies)

    @property
    def payer_list(self) -> list[Payer]:
        """The sample client's payers."""
        return self.payer_store.lists.get(TENANT, [])

    @payer_list.setter
    def payer_list(self, payers: list[Payer]) -> None:
        self.payer_store.lists[TENANT] = list(payers)

    @property
    def desk(self) -> IntakeDesk:
        return IntakeDesk(self.store, self.engine, files=self.files, now=lambda: self.clock)

    @property
    def messages(self) -> MessageDesk:
        return MessageDesk(self.store, self.engine, now=lambda: self.clock)

    def desk_steps(self) -> PatientSteps:
        return PatientSteps(self.store, self.engine, self.outside, now=lambda: self.clock)

    def compliance(self) -> ComplianceDesk:
        return ComplianceDesk(self.store, self.engine, self.outside, now=lambda: self.clock)

    def set_settings(self, **changes: object) -> None:
        agent = self.store.agents[TENANT]
        self.store.agents[TENANT] = replace(agent, settings=replace(agent.settings, **changes))  # pyright: ignore[reportArgumentType]

    def later(self, **delta: float) -> None:
        self.clock = self.clock + timedelta(**delta)

    async def fax(self, text: str = CPAP_FAX) -> list[Case]:
        fax = await self.engine.receive(
            TENANT, data=text.encode(), content_type="text/plain", source="upload", sender="test"
        )
        cases = await self.engine.sort(TENANT, fax.id)
        return [await self.engine.advance(TENANT, case.id) for case in cases]

    async def one(self, text: str = CPAP_FAX) -> Case:
        cases = await self.fax(text)
        assert len(cases) == 1, [case.kind for case in cases]
        return cases[0]

    def case(self, case: Case) -> Case:
        return self.store.cases[case.id]

    def open_item(self, case: Case) -> NeedsYou:
        # An alert about documents filed on the order is for its owner to acknowledge, beside
        # whatever the order waits on: `alerts` finds those.
        items = [
            i
            for i in self.store.needs.values()
            if i.case_id == case.id and i.state == "open" and i.reason != "docs_filed"
        ]
        assert len(items) == 1, [(item.reason, item.detail) for item in items]
        return items[0]

    def said(self, case: Case | None = None) -> list[str]:
        return [line.text for line in self.store.log if case is None or line.case_id == case.id]
