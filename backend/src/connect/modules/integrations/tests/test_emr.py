"""The order system's optional operations (GF16) with no database: what a connector offers,
the client's switches (all off by default), patients found or added once, a file on a
patient without an order, operations that cannot run going to a person, retries that make
nothing twice, and two clients kept apart. The fake order system stands in for a real one;
every name and number is invented."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import get_args
from uuid import UUID, uuid4

import pytest

from connect.integrations.dme.bonafide import BonafideBrowser
from connect.integrations.dme.fake_emr import FakeEmr
from connect.integrations.ports import (
    DME_BASE_OPERATIONS,
    DME_OPERATIONS,
    DmeCapabilities,
    DmeEntry,
    DmeOperation,
    DmeOrder,
    DmeOrderLine,
    DmePatient,
    dme_operations,
    dme_system_name,
)
from connect.modules.integrations.application.emr import (
    Actor,
    DocumentAsk,
    EmrService,
    PatientAsk,
    RecordRef,
)
from connect.modules.integrations.domain.emr import (
    OPERATIONS,
    ExternalLink,
    FieldMapProblem,
    FieldRule,
    LinkKind,
    Operation,
    OperationRecord,
    OperationState,
    SystemSettings,
    apply_field_map,
    check_field_rules,
)
from connect.platform.common.errors import ConflictError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
PERSON = UUID("33333333-3333-4333-8333-333333333333")
AT = datetime(2026, 12, 9, 9, 0, tzinfo=UTC)
INTAKE = Actor(module="intake")


class MemoryEmrStore:
    def __init__(self) -> None:
        self.kept: dict[tuple[UUID, str], SystemSettings] = {}
        self.ops: list[OperationRecord] = []
        self.links: list[ExternalLink] = []

    async def settings(self, tenant_id: UUID, system: str) -> SystemSettings | None:
        return self.kept.get((tenant_id, system))

    async def save_settings(self, settings: SystemSettings) -> None:
        self.kept[(settings.tenant_id, settings.system)] = settings

    async def add_operation(self, record: OperationRecord) -> None:
        self.ops.append(record)

    async def finish_operation(self, record: OperationRecord) -> None:
        for index, kept in enumerate(self.ops):
            if kept.id == record.id and kept.state == "pending":
                self.ops[index] = record

    def _of(self, tenant_id: UUID, system: str, op: Operation, key: str) -> list[OperationRecord]:
        return [
            r
            for r in self.ops
            if (r.tenant_id, r.system, r.operation, r.idempotency_key)
            == (tenant_id, system, op, key)
        ]

    async def latest_operation(
        self,
        tenant_id: UUID,
        system: str,
        operation: Operation,
        key: str,
        *,
        state: OperationState | None = None,
    ) -> OperationRecord | None:
        found = [
            r
            for r in self._of(tenant_id, system, operation, key)
            if state is None or r.state == state
        ]
        return max(found, key=lambda r: r.attempt) if found else None

    async def pending_operations(
        self, tenant_id: UUID, system: str, operation: Operation, key: str
    ) -> builtins.list[OperationRecord]:
        return [r for r in self._of(tenant_id, system, operation, key) if r.state == "pending"]

    async def attempts(self, tenant_id: UUID, system: str, operation: Operation, key: str) -> int:
        return len(self._of(tenant_id, system, operation, key))

    async def operations(
        self,
        tenant_id: UUID,
        *,
        system: str | None,
        record_type: str | None,
        record_id: UUID | None,
        states: Sequence[str],
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[OperationRecord], int]:
        found = [
            r
            for r in reversed(self.ops)
            if r.tenant_id == tenant_id
            and (record_type is None or r.record_type == record_type)
            and (record_id is None or r.record_id == record_id)
            and (not states or r.state in states)
        ]
        return found[offset : offset + limit], len(found)

    async def link(
        self, tenant_id: UUID, system: str, kind: LinkKind, record_type: str, record_id: UUID
    ) -> ExternalLink | None:
        for link in self.links:
            if (link.tenant_id, link.system, link.kind, link.record_type, link.record_id) == (
                tenant_id,
                system,
                kind,
                record_type,
                record_id,
            ):
                return link
        return None

    async def add_link(self, link: ExternalLink) -> ExternalLink:
        kept = await self.link(
            link.tenant_id, link.system, link.kind, link.record_type, link.record_id
        )
        if kept is not None:
            return kept
        self.links.append(link)
        return link

    async def links_of(
        self, tenant_id: UUID, record_type: str, record_id: UUID
    ) -> builtins.list[ExternalLink]:
        return [
            link
            for link in self.links
            if (link.tenant_id, link.record_type, link.record_id)
            == (tenant_id, record_type, record_id)
        ]


class Tasks:
    def __init__(self) -> None:
        self.raised: list[tuple[OperationRecord, str]] = []

    async def raise_task(self, record: OperationRecord, summary: str) -> UUID:
        self.raised.append((record, summary))
        return uuid4()


def _world(
    operations: Sequence[DmeOperation] | None = None,
) -> tuple[EmrService, FakeEmr, MemoryEmrStore, Tasks]:
    fake = FakeEmr(operations)
    store = MemoryEmrStore()
    tasks = Tasks()
    return EmrService(store, system=fake, tasks=tasks, now=lambda: AT), fake, store, tasks


def _ask(record_id: UUID | None = None, **changes: str) -> PatientAsk:
    ask = PatientAsk(
        record=RecordRef("intake_case", record_id or uuid4()),
        first_name="Avery",
        last_name="Fixture",
        birth_date="1961-04-02",
        member_id="MBR0001",
        payer_id="PAYER1",
    )
    return replace(ask, **changes) if changes else ask


async def _switch_on(service: EmrService, tenant: UUID, *ops: str) -> None:
    await service.set_enabled(tenant, PERSON, list(ops))


# ---- the port ----------------------------------------------------------------------------


def test_the_domain_names_the_same_operations_as_the_port() -> None:
    assert OPERATIONS == DME_OPERATIONS == get_args(DmeOperation)
    assert get_args(Operation) == get_args(DmeOperation)


def test_a_connector_that_says_nothing_offers_only_the_order_entry() -> None:
    class OldConnector:
        def enter_order(
            self, order: DmeOrder, *, idempotency_key: str, tenant_id: UUID | None = None
        ) -> str:
            return "X"

        def read_order(self, external_id: str, *, tenant_id: UUID | None = None) -> DmeOrder:
            raise NotImplementedError

    assert dme_operations(OldConnector()) == DME_BASE_OPERATIONS
    assert dme_system_name(OldConnector()) == "order_system"


def test_bonafide_declares_only_the_order_entry_until_its_screens_are_known() -> None:
    browser = BonafideBrowser(base_url="https://bonafide.invalid", logins=lambda _: None)
    assert isinstance(browser, DmeCapabilities)
    assert browser.system_name == "bonafide"
    assert dme_operations(browser) == DME_BASE_OPERATIONS


def test_an_entry_made_as_before_has_no_patient_id() -> None:
    entry = DmeEntry(external_id="ORD-1", patient="created", documents_attached=2)
    assert entry.patient_id == ""


def test_a_declared_operation_without_its_protocol_is_not_offered() -> None:
    class Claims:
        system_name = "claims"

        def operations(self) -> frozenset[DmeOperation]:
            return frozenset({"orders.enter", "orders.read", "patients.search"})

        def enter_order(
            self, order: DmeOrder, *, idempotency_key: str, tenant_id: UUID | None = None
        ) -> str:
            return "X"

        def read_order(self, external_id: str, *, tenant_id: UUID | None = None) -> DmeOrder:
            raise NotImplementedError

    assert dme_operations(Claims()) == DME_BASE_OPERATIONS


def test_the_fake_enters_and_reads_back_an_order_once_per_key() -> None:
    fake = FakeEmr()
    order = DmeOrder(
        first_name="Avery",
        last_name="Fixture",
        birth_date="1961-04-02",
        member_id="MBR0001",
        payer_id="PAYER1",
        physician_npi="1234567893",
        lines=(DmeOrderLine("E0601", 1, ("G47.33",)),),
    )
    first = fake.enter_order(order, idempotency_key="k1", tenant_id=TENANT)
    again = fake.enter_order(order, idempotency_key="k1", tenant_id=TENANT)
    assert first == again
    assert fake.read_order(first, tenant_id=TENANT) == order
    entry = fake.entry("k1")
    assert entry is not None and entry.already_entered and entry.patient_id
    assert len(fake.patients(TENANT)) == 1
    assert fake.orders(OTHER) == []


# ---- switches and field map --------------------------------------------------------------


async def test_every_optional_operation_is_off_until_the_client_switches_it_on() -> None:
    service, fake, _, tasks = _world()
    view = await service.describe(TENANT)
    assert view.system == "fake" and view.connected and not view.try_it
    assert set(view.offered) == set(OPERATIONS)
    assert view.enabled == ()
    result = await service.ensure_patient(TENANT, _ask(), key="case-1:patient", actor=INTAKE)
    assert result.state == "not_enabled" and result.to_person
    assert "switched off" in result.problem
    assert fake.calls == [] and fake.patients(TENANT) == []
    assert len(tasks.raised) == 1


async def test_only_an_offered_operation_may_be_switched_on() -> None:
    service, *_ = _world(["orders.enter", "orders.read", "patients.search", "patients.create"])
    with pytest.raises(ValidationError, match="not supported by this system"):
        await _switch_on(service, TENANT, "documents.to_patient")
    with pytest.raises(ValidationError, match="part of every order system"):
        await _switch_on(service, TENANT, "orders.enter")
    with pytest.raises(ValidationError, match="not an operation"):
        await _switch_on(service, TENANT, "patients.delete")
    view = await service.set_enabled(TENANT, PERSON, ["patients.create", "patients.search"])
    assert view.enabled == ("patients.search", "patients.create")
    assert view.updated_by == PERSON


async def test_no_system_connected_sends_every_operation_to_a_person() -> None:
    tasks = Tasks()
    service = EmrService(MemoryEmrStore(), system=None, tasks=tasks)
    assert (await service.describe(TENANT)).connected is False
    with pytest.raises(ConflictError):
        await _switch_on(service, TENANT, "patients.create")
    result = await service.ensure_patient(TENANT, _ask(), key="k", actor=INTAKE)
    assert result.state == "not_supported" and "no order system" in result.problem
    assert len(tasks.raised) == 1


def test_a_field_map_names_only_our_fields_and_never_guesses() -> None:
    with pytest.raises(ValidationError, match="not a field we can send"):
        check_field_rules([FieldRule("patient.ssn", "ssn")])
    with pytest.raises(ValidationError, match="filled twice"):
        check_field_rules([FieldRule("patient.phone", "Phone"), FieldRule("patient.zip", "phone")])
    with pytest.raises(ValidationError, match="not a date"):
        check_field_rules([FieldRule("patient.phone", "Phone", format="date_us")])
    rules = check_field_rules(
        [
            FieldRule("patient.birth_date", "Dob", format="date_us"),
            FieldRule("patient.phone", "Phone", format="digits"),
            FieldRule("patient.last_name", "Last", format="upper", required=True),
        ]
    )
    assert apply_field_map(
        rules,
        {
            "patient.birth_date": "1961-04-02",
            "patient.phone": "(555) 010-0000",
            "patient.last_name": "Fixture",
        },
    ) == {"Dob": "04/02/1961", "Phone": "5550100000", "Last": "FIXTURE"}
    with pytest.raises(FieldMapProblem, match=r"needs patient\.last_name"):
        apply_field_map(rules, {"patient.phone": "5550100000"})


async def test_the_field_map_goes_with_the_patient_and_a_missing_field_goes_to_a_person() -> None:
    service, fake, _, tasks = _world()
    await _switch_on(service, TENANT, "patients.create")
    await service.set_field_map(
        TENANT,
        PERSON,
        [
            FieldRule("patient.phone", "PhoneNumber", required=True, format="digits"),
            FieldRule("patient.birth_date", "BirthDate", format="date_us"),
        ],
    )
    missing = await service.ensure_patient(TENANT, _ask(), key="k1", actor=INTAKE)
    assert missing.state == "needs_person" and "patient.phone" in missing.problem
    assert "Fixture" not in missing.problem and fake.calls == []
    ask = replace(_ask(), values={"patient.phone": "555-010-0000"})
    done = await service.ensure_patient(TENANT, ask, key="k2", actor=INTAKE)
    assert done.done and done.patient == "created"
    [record] = fake.patients(TENANT)
    assert dict(record.patient.fields) == {"PhoneNumber": "5550100000", "BirthDate": "04/02/1961"}
    assert len(tasks.raised) == 1


# ---- patients ----------------------------------------------------------------------------


async def test_the_same_patient_asked_twice_is_added_once() -> None:
    service, fake, store, _ = _world()
    await _switch_on(service, TENANT, "patients.search", "patients.create")
    ask = _ask()
    first = await service.ensure_patient(TENANT, ask, key="case-1:patient", actor=INTAKE)
    assert first.done and first.patient == "created" and first.external_id
    again = await service.ensure_patient(TENANT, ask, key="case-1:patient", actor=INTAKE)
    assert again.done and again.already and again.external_id == first.external_id
    other_key = await service.ensure_patient(TENANT, ask, key="case-1:patient:2", actor=INTAKE)
    assert other_key.external_id == first.external_id and other_key.already
    assert len(fake.patients(TENANT)) == 1
    assert fake.calls == ["patients.search", "patients.create"]
    [link] = await service.links(TENANT, ask.record)
    assert link.kind == "patient" and link.external_id == first.external_id
    assert [op.operation for op in store.ops] == ["patients.search", "patients.create"]
    assert all(op.by_module == "intake" and op.finished_at for op in store.ops)


async def test_a_patient_already_there_is_found_not_added() -> None:
    service, fake, _, _ = _world()
    await _switch_on(service, TENANT, "patients.search", "patients.create")
    there = fake.add_patient(
        DmePatient("Avery", "Fixture", "1961-04-02", member_id="MBR0001"), tenant_id=TENANT
    )
    result = await service.ensure_patient(TENANT, _ask(), key="k", actor=INTAKE)
    assert result.done and result.patient == "found" and result.external_id == there
    assert len(fake.patients(TENANT)) == 1 and "patients.create" not in fake.calls


async def test_a_partial_or_several_match_goes_to_a_person_and_adds_nobody() -> None:
    service, fake, _, tasks = _world()
    await _switch_on(service, TENANT, "patients.search", "patients.create")
    fake.add_patient(
        DmePatient("Avery", "Fixture", "1961-04-02", member_id="OTHER9"), tenant_id=TENANT
    )
    partial = await service.ensure_patient(TENANT, _ask(), key="k", actor=INTAKE)
    assert partial.state == "needs_person" and "only in part" in partial.problem
    again = await service.ensure_patient(TENANT, _ask(), key="k", actor=INTAKE)
    assert again.state == "needs_person"
    assert len(tasks.raised) == 1, "asking again raises no second task"
    fake.add_patient(DmePatient("Blake", "Fixture", "1961-04-02"), tenant_id=TENANT)
    several = await service.match_patient(TENANT, _ask(), key="k2", actor=INTAKE)
    assert several.state == "needs_person" and "more than one" in several.problem
    assert len(fake.patients(TENANT)) == 2


async def test_matching_only_looks() -> None:
    service, fake, _, _ = _world()
    await _switch_on(service, TENANT, "patients.search")
    none = await service.match_patient(TENANT, _ask(), key="k", actor=INTAKE)
    assert none.done and none.external_id == "" and fake.patients(TENANT) == []
    created_by_hand = fake.add_patient(
        DmePatient("Avery", "Fixture", "1961-04-02"), tenant_id=TENANT
    )
    found = await service.match_patient(TENANT, _ask(), key="k-2", actor=INTAKE)
    assert found.patient == "found" and found.external_id == created_by_hand


async def test_adding_without_searching_still_adds_once() -> None:
    service, fake, _, _ = _world()
    await _switch_on(service, TENANT, "patients.create")
    ask = _ask()
    first = await service.ensure_patient(TENANT, ask, key="k", actor=INTAKE)
    second = await service.ensure_patient(TENANT, ask, key="k", actor=INTAKE)
    assert first.external_id == second.external_id
    assert fake.calls == ["patients.create"]


async def test_a_patient_is_changed_only_once_linked() -> None:
    service, fake, _, _ = _world()
    await _switch_on(service, TENANT, "patients.create", "patients.update")
    ask = _ask()
    unlinked = await service.update_patient(TENANT, ask, key="u0", actor=INTAKE)
    assert unlinked.state == "needs_person" and "not linked" in unlinked.problem
    created = await service.ensure_patient(TENANT, ask, key="c", actor=INTAKE)
    changed = await service.update_patient(
        TENANT, replace(ask, member_id="MBR0002"), key="u1", actor=INTAKE
    )
    assert changed.done and changed.external_id == created.external_id
    [record] = fake.patients(TENANT)
    assert record.patient.member_id == "MBR0002"


# ---- documents ---------------------------------------------------------------------------


async def test_a_file_goes_on_a_patient_without_an_order_once() -> None:
    service, fake, _, _ = _world()
    await _switch_on(service, TENANT, "patients.create", "documents.to_patient")
    ask = _ask()
    patient = await service.ensure_patient(TENANT, ask, key="p", actor=INTAKE)
    document = DocumentAsk(
        record=RecordRef("intake_document", uuid4()),
        patient=ask.record,
        name="order-1-prescription.pdf",
        content_type="application/pdf",
        data=b"%PDF-1.4 invented",
        kind="prescription",
        folder="Prescriptions",
    )
    first = await service.upload_document(TENANT, document, key="d1", actor=INTAKE)
    again = await service.upload_document(TENANT, document, key="d1-again", actor=INTAKE)
    assert first.done and first.operation == "documents.to_patient"
    assert first.patient_external_id == patient.external_id
    assert again.already and again.external_id == first.external_id
    [kept] = fake.files(TENANT)
    assert kept.patient_id == patient.external_id and kept.order_id == ""
    assert kept.folder == "Prescriptions" and fake.orders(TENANT) == []


async def test_a_file_waits_for_a_person_when_the_patient_is_not_there() -> None:
    service, fake, _, tasks = _world()
    await _switch_on(service, TENANT, "documents.to_patient")
    document = DocumentAsk(
        record=RecordRef("intake_document", uuid4()),
        patient=RecordRef("intake_case", uuid4()),
        name="x.pdf",
        content_type="application/pdf",
        data=b"x",
    )
    result = await service.upload_document(TENANT, document, key="d", actor=INTAKE)
    assert result.state == "needs_person" and fake.files(TENANT) == []
    assert len(tasks.raised) == 1


async def test_a_file_on_an_order_and_the_order_status_use_the_kept_order_id() -> None:
    service, fake, _, _ = _world()
    await _switch_on(service, TENANT, "documents.to_order", "orders.status")
    case = RecordRef("intake_case", uuid4())
    order_ref = RecordRef("intake_order", uuid4())
    order = DmeOrder(
        first_name="Avery",
        last_name="Fixture",
        birth_date="1961-04-02",
        member_id="MBR0001",
        payer_id="PAYER1",
        physician_npi="1234567893",
        lines=(DmeOrderLine("E0601", 1, ("G47.33",)),),
    )
    order_id = fake.enter_order(order, idempotency_key="h", tenant_id=TENANT)
    entry = fake.entry("h")
    assert entry is not None
    links = await service.remember_order(TENANT, order_ref, entry, patient=case)
    assert {link.kind for link in links} == {"order", "patient"}
    uploaded = await service.upload_document(
        TENANT,
        DocumentAsk(
            record=RecordRef("intake_document", uuid4()),
            patient=case,
            order=order_ref,
            name="delivery.pdf",
            content_type="application/pdf",
            data=b"x",
        ),
        key="d",
        actor=INTAKE,
    )
    assert uploaded.done and uploaded.operation == "documents.to_order"
    assert fake.files(TENANT)[0].order_id == order_id
    fake.set_status(order_id, "done", tenant_id=TENANT)
    status = await service.order_status(TENANT, order_ref, actor=INTAKE)
    assert status.done and status.status is not None and status.status.state == "done"


# ---- what cannot run ---------------------------------------------------------------------


async def test_an_operation_the_system_does_not_offer_goes_to_a_person() -> None:
    service, fake, store, tasks = _world(
        ["orders.enter", "orders.read", "patients.search", "patients.create"]
    )
    await _switch_on(service, TENANT, "patients.create")
    ask = _ask()
    await service.ensure_patient(TENANT, ask, key="p", actor=INTAKE)
    document = DocumentAsk(
        record=RecordRef("intake_document", uuid4()),
        patient=ask.record,
        name="x.pdf",
        content_type="application/pdf",
        data=b"x",
    )
    result = await service.upload_document(TENANT, document, key="d", actor=INTAKE)
    assert result.state == "not_supported"
    assert "not supported by this system (fake)" in result.problem
    assert result.work_item_id is not None
    assert "documents.to_patient" not in fake.calls
    [(record, summary)] = tasks.raised
    assert record.record_type == "intake_document" and record.operation == "documents.to_patient"
    assert "not supported" in summary
    again = await service.upload_document(TENANT, document, key="d", actor=INTAKE)
    assert again.work_item_id == result.work_item_id and len(tasks.raised) == 1
    status = await service.order_status(TENANT, RecordRef("intake_order", uuid4()), actor=INTAKE)
    assert status.state == "not_supported"
    assert {op.state for op in store.ops} >= {"done", "not_supported"}


# ---- retries and clients -----------------------------------------------------------------


async def test_a_lost_answer_retried_with_the_same_key_adds_nobody_twice() -> None:
    service, fake, store, _ = _world()
    await _switch_on(service, TENANT, "patients.create")
    ask = _ask()
    fake.lose_next_answer()
    lost = await service.ensure_patient(TENANT, ask, key="p", actor=INTAKE)
    assert lost.state == "failed" and "did not answer" in lost.problem
    assert len(fake.patients(TENANT)) == 1, "the system did add the patient"
    retried = await service.ensure_patient(TENANT, ask, key="p", actor=INTAKE)
    assert retried.done and retried.patient == "created"
    assert len(fake.patients(TENANT)) == 1
    assert [(op.attempt, op.state) for op in store.ops] == [(1, "failed"), (2, "done")]
    third = await service.ensure_patient(TENANT, ask, key="p", actor=INTAKE)
    assert third.already and fake.calls.count("patients.create") == 2


async def test_a_pending_attempt_left_by_a_crash_is_settled_by_the_retry() -> None:
    service, fake, store, _ = _world()
    await _switch_on(service, TENANT, "patients.create")
    ask = _ask()
    crashed = OperationRecord(
        id=uuid4(),
        tenant_id=TENANT,
        system="fake",
        operation="patients.create",
        idempotency_key="p",
        record_type=ask.record.record_type,
        record_id=ask.record.record_id,
        state="pending",
        started_at=AT,
    )
    await store.add_operation(crashed)
    done = await service.ensure_patient(TENANT, ask, key="p", actor=INTAKE)
    assert done.done
    states = {op.id: op.state for op in store.ops}
    assert states[crashed.id] == "failed"
    assert [op.attempt for op in store.ops] == [1, 2]
    assert len(fake.patients(TENANT)) == 1


async def test_two_clients_never_share_a_patient_or_a_link() -> None:
    service, fake, _, _ = _world()
    await _switch_on(service, TENANT, "patients.search", "patients.create")
    await _switch_on(service, OTHER, "patients.search", "patients.create")
    same_record = uuid4()
    mine = await service.ensure_patient(TENANT, _ask(same_record), key="p", actor=INTAKE)
    theirs = await service.ensure_patient(OTHER, _ask(same_record), key="p", actor=INTAKE)
    assert mine.patient == theirs.patient == "created"
    assert mine.external_id != theirs.external_id
    assert len(fake.patients(TENANT)) == len(fake.patients(OTHER)) == 1
    assert (await service.history(OTHER)).total == 2
    assert all(op.tenant_id == OTHER for op in (await service.history(OTHER)).records)


async def test_try_it_runs_only_with_the_local_fake() -> None:
    service, *_ = _world()
    with pytest.raises(ConflictError):
        await service.try_it(TENANT, PERSON)
    fake = FakeEmr()
    tasks = Tasks()
    local = EmrService(MemoryEmrStore(), system=fake, tasks=tasks, try_it=True)
    await local.set_enabled(TENANT, PERSON, ["patients.create", "documents.to_patient"])
    results = await local.try_it(TENANT, PERSON)
    assert [r.state for r in results] == ["done", "done"]
    assert len(fake.patients(TENANT)) == 1 and len(fake.files(TENANT)) == 1
