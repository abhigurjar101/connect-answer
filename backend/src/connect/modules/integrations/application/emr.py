"""The optional operations of a client's own order system (GF16), used by the flows that need
them (Intake's "stop after the patient and documents", GF15) and by the settings screen.

Each operation:

1. Is asked with an idempotency key. An answer already kept for the key is returned and the
   system is not asked again.
2. Runs only when the connector offers it (`dme_operations`) and the client switched it on.
   Otherwise it is recorded as `not_supported` or `not_enabled` and becomes a task for a
   person: the flow goes on, nothing fails.
3. Is recorded as `pending` before the system is asked, and finished once with what came
   back. A retry with the same key is a new attempt: the connector's own key makes it safe,
   and the older pending attempts are settled as superseded.
4. Keeps the ids the system gave in links, one per record, kind and system. A record that
   already has a patient there is never added a second time.

Nothing here logs or keeps patient data: the history holds ids, the operation, who, when
and the outcome in our own words.
"""

from __future__ import annotations

import asyncio
import builtins
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Protocol, TypeVar
from uuid import UUID, uuid4, uuid5

import structlog

from connect.integrations.ports import (
    DmeDocument,
    DmeDocuments,
    DmeEntry,
    DmeOrderStatus,
    DmePatient,
    DmePatients,
    DmeStatus,
    DmeSystem,
    OutsideSystemError,
    dme_operations,
    dme_system_name,
)
from connect.modules.integrations.domain.emr import (
    OPERATION_LABELS,
    TO_PERSON,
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
    clean_enabled,
    clean_key,
    clean_problem,
    clean_record_type,
)
from connect.platform.common.errors import ConflictError, ValidationError
from connect.platform.common.time import utcnow

_log = structlog.get_logger()
T = TypeVar("T")

NO_SYSTEM = "none"
TRY_IT_RECORD = "emr_try_it"
"""The record type of the made-up patient the local "try it" runs with."""


class EmrStore(Protocol):
    async def settings(self, tenant_id: UUID, system: str) -> SystemSettings | None: ...

    async def save_settings(self, settings: SystemSettings) -> None: ...

    async def add_operation(self, record: OperationRecord) -> None: ...

    async def finish_operation(self, record: OperationRecord) -> None:
        """Keep the outcome of an attempt that was pending."""
        ...

    async def latest_operation(
        self,
        tenant_id: UUID,
        system: str,
        operation: Operation,
        key: str,
        *,
        state: OperationState | None = None,
    ) -> OperationRecord | None:
        """The newest attempt with this key (in this state, when given), or None."""
        ...

    async def pending_operations(
        self, tenant_id: UUID, system: str, operation: Operation, key: str
    ) -> builtins.list[OperationRecord]: ...

    async def attempts(
        self, tenant_id: UUID, system: str, operation: Operation, key: str
    ) -> int: ...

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
        """Newest first."""
        ...

    async def link(
        self, tenant_id: UUID, system: str, kind: LinkKind, record_type: str, record_id: UUID
    ) -> ExternalLink | None: ...

    async def add_link(self, link: ExternalLink) -> ExternalLink:
        """Keep it, or return the one already kept for the same record, kind and system."""
        ...

    async def links_of(
        self, tenant_id: UUID, record_type: str, record_id: UUID
    ) -> builtins.list[ExternalLink]: ...


class PersonTasks(Protocol):
    async def raise_task(self, record: OperationRecord, summary: str) -> UUID:
        """A task for a person on the record the operation was for. Returns its id."""
        ...


@dataclass(frozen=True, slots=True)
class Actor:
    """Who asked: a signed-in person, or a part of Connect Answer (`intake`)."""

    user_id: UUID | None = None
    module: str = ""


@dataclass(frozen=True, slots=True)
class RecordRef:
    record_type: str
    record_id: UUID


@dataclass(frozen=True, slots=True)
class PatientAsk:
    """A patient of ours to find, add or change in the order system. Patient data: never
    logged or kept here."""

    record: RecordRef
    first_name: str
    last_name: str
    birth_date: str
    member_id: str = ""
    payer_id: str = ""
    values: Mapping[str, str] = field(default_factory=dict[str, str], repr=False)
    """Further neutral fields (`patient.phone`, `patient.zip`) the field map may send."""

    def neutral(self) -> dict[str, str]:
        return {
            **self.values,
            "patient.first_name": self.first_name,
            "patient.last_name": self.last_name,
            "patient.birth_date": self.birth_date,
            "patient.member_id": self.member_id,
            "patient.payer_id": self.payer_id,
        }


@dataclass(frozen=True, slots=True)
class DocumentAsk:
    """A file of ours to put on the patient or on one of the patient's orders there."""

    record: RecordRef
    """Our document."""
    patient: RecordRef
    """The patient record it belongs to; must already be linked."""
    name: str
    content_type: str
    data: bytes = field(repr=False)
    kind: str = ""
    folder: str = ""
    order: RecordRef | None = None
    """None: filed on the patient."""


@dataclass(frozen=True, slots=True)
class OperationResult:
    operation: Operation
    state: OperationState
    external_id: str = ""
    patient_external_id: str = ""
    already: bool = False
    patient: str = ""
    """For a patient: `found` or `created`."""
    problem: str = ""
    work_item_id: UUID | None = None
    operation_id: UUID | None = None
    status: DmeOrderStatus | None = None

    @property
    def to_person(self) -> bool:
        return self.state in TO_PERSON

    @property
    def done(self) -> bool:
        return self.state == "done"


@dataclass(frozen=True, slots=True)
class SystemView:
    system: str
    connected: bool
    offered: tuple[Operation, ...]
    """Every operation the connector offers, base ones included."""
    enabled: tuple[Operation, ...]
    field_map: tuple[FieldRule, ...]
    try_it: bool
    updated_at: datetime | None = None
    updated_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class OperationPage:
    records: builtins.list[OperationRecord]
    total: int


class EmrService:
    def __init__(
        self,
        store: EmrStore,
        *,
        system: DmeSystem | None,
        tasks: PersonTasks,
        try_it: bool = False,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._system = system
        self._tasks = tasks
        self._try_it = try_it and system is not None
        self._now = now
        self._name = dme_system_name(system) if system is not None else NO_SYSTEM
        self._offered = dme_operations(system) if system is not None else frozenset[Operation]()

    @property
    def system(self) -> str:
        return self._name

    # ---- settings ----------------------------------------------------------------------

    async def describe(self, tenant_id: UUID) -> SystemView:
        settings = await self._settings(tenant_id)
        return SystemView(
            system=self._name,
            connected=self._system is not None,
            offered=tuple(op for op in OPERATION_LABELS if op in self._offered),
            # A switch kept from before stays visible only while the system offers it.
            enabled=tuple(op for op in settings.enabled if op in self._offered),
            field_map=settings.field_map,
            try_it=self._try_it,
            updated_at=settings.updated_at,
            updated_by=settings.updated_by,
        )

    async def set_enabled(
        self, tenant_id: UUID, user_id: UUID, operations: Sequence[str]
    ) -> SystemView:
        if self._system is None:
            raise ConflictError("no order system is connected for this organization")
        settings = await self._settings(tenant_id)
        enabled = clean_enabled(operations, frozenset(self._offered))
        await self._store.save_settings(
            replace(settings, enabled=enabled, updated_at=self._now(), updated_by=user_id)
        )
        _log.info("emr.operations_changed", system=self._name, enabled=len(enabled))
        return await self.describe(tenant_id)

    async def set_field_map(
        self, tenant_id: UUID, user_id: UUID, rules: Sequence[FieldRule]
    ) -> SystemView:
        if self._system is None:
            raise ConflictError("no order system is connected for this organization")
        settings = await self._settings(tenant_id)
        await self._store.save_settings(
            replace(
                settings,
                field_map=check_field_rules(rules),
                updated_at=self._now(),
                updated_by=user_id,
            )
        )
        return await self.describe(tenant_id)

    async def history(
        self,
        tenant_id: UUID,
        *,
        record: RecordRef | None = None,
        states: Sequence[str] = (),
        limit: int = 50,
        offset: int = 0,
    ) -> OperationPage:
        records, total = await self._store.operations(
            tenant_id,
            system=None,
            record_type=record.record_type if record else None,
            record_id=record.record_id if record else None,
            states=states,
            limit=limit,
            offset=offset,
        )
        return OperationPage(records, total)

    async def links(self, tenant_id: UUID, record: RecordRef) -> builtins.list[ExternalLink]:
        return await self._store.links_of(tenant_id, record.record_type, record.record_id)

    # ---- patients ----------------------------------------------------------------------

    async def ensure_patient(
        self, tenant_id: UUID, ask: PatientAsk, *, key: str, actor: Actor
    ) -> OperationResult:
        """The patient there, found or added, without an order. A record already linked is
        returned as it is: the system is not asked and no second patient is made."""
        key = clean_key(key)
        record = self._ref(ask.record)
        linked = await self._store.link(
            tenant_id, self._name, "patient", record.record_type, record.record_id
        )
        if linked is not None:
            return OperationResult(
                "patients.create",
                "done",
                external_id=linked.external_id,
                patient_external_id=linked.external_id,
                already=True,
                patient="found",
                operation_id=linked.operation_id,
            )
        settings = await self._settings(tenant_id)
        try:
            patient = self._patient(ask, settings)
        except FieldMapProblem as problem:
            return await self._to_person(
                tenant_id, "patients.create", key, record, actor, "needs_person", str(problem)
            )
        search_on = self._runs("patients.search", settings)
        create_on = self._runs("patients.create", settings)
        if search_on:
            found = await self._search(tenant_id, patient, key, record, actor)
            if found.done and found.external_id:
                await self._link(tenant_id, "patient", record, found, found.external_id)
                return replace(found, patient="found", patient_external_id=found.external_id)
            if not found.done:
                return found
        if not create_on:
            # Nothing found (or searching is off), and adding is not allowed: a person adds
            # the patient there.
            return await self._gate(tenant_id, "patients.create", key, record, actor, settings)
        system = self._need(DmePatients)
        created = await self._attempt(
            tenant_id,
            "patients.create",
            key,
            record,
            actor,
            lambda: system.create_patient(patient, idempotency_key=key, tenant_id=tenant_id),
            lambda patient_id: patient_id,
        )
        if created.done:
            await self._link(tenant_id, "patient", record, created, created.external_id)
            return replace(created, patient="created", patient_external_id=created.external_id)
        return created

    async def match_patient(
        self, tenant_id: UUID, ask: PatientAsk, *, key: str, actor: Actor
    ) -> OperationResult:
        """Only look: found (and linked), none, or for a person. Never adds anyone."""
        key = clean_key(key)
        record = self._ref(ask.record)
        linked = await self._store.link(
            tenant_id, self._name, "patient", record.record_type, record.record_id
        )
        if linked is not None:
            return OperationResult(
                "patients.search",
                "done",
                external_id=linked.external_id,
                patient_external_id=linked.external_id,
                already=True,
                patient="found",
            )
        settings = await self._settings(tenant_id)
        if not self._runs("patients.search", settings):
            return await self._gate(tenant_id, "patients.search", key, record, actor, settings)
        try:
            patient = self._patient(ask, settings)
        except FieldMapProblem as problem:
            return await self._to_person(
                tenant_id, "patients.search", key, record, actor, "needs_person", str(problem)
            )
        found = await self._search(tenant_id, patient, key, record, actor)
        if found.done and found.external_id:
            await self._link(tenant_id, "patient", record, found, found.external_id)
            return replace(found, patient="found", patient_external_id=found.external_id)
        return found

    async def update_patient(
        self, tenant_id: UUID, ask: PatientAsk, *, key: str, actor: Actor
    ) -> OperationResult:
        key = clean_key(key)
        record = self._ref(ask.record)
        settings = await self._settings(tenant_id)
        if not self._runs("patients.update", settings):
            return await self._gate(tenant_id, "patients.update", key, record, actor, settings)
        linked = await self._store.link(
            tenant_id, self._name, "patient", record.record_type, record.record_id
        )
        if linked is None:
            return await self._to_person(
                tenant_id,
                "patients.update",
                key,
                record,
                actor,
                "needs_person",
                "The patient is not linked to the order system yet.",
            )
        try:
            patient = self._patient(ask, settings)
        except FieldMapProblem as problem:
            return await self._to_person(
                tenant_id, "patients.update", key, record, actor, "needs_person", str(problem)
            )
        system = self._need(DmePatients)
        patient_id = linked.external_id
        return await self._attempt(
            tenant_id,
            "patients.update",
            key,
            record,
            actor,
            lambda: system.update_patient(
                patient_id, patient, idempotency_key=key, tenant_id=tenant_id
            ),
            lambda _: patient_id,
            patient_external_id=patient_id,
        )

    # ---- documents ---------------------------------------------------------------------

    async def upload_document(
        self, tenant_id: UUID, ask: DocumentAsk, *, key: str, actor: Actor
    ) -> OperationResult:
        """The file on the patient (no order needed) or on one of the patient's orders."""
        key = clean_key(key)
        record = self._ref(ask.record)
        op: Operation = "documents.to_order" if ask.order is not None else "documents.to_patient"
        linked = await self._store.link(
            tenant_id, self._name, "document", record.record_type, record.record_id
        )
        if linked is not None:
            return OperationResult(
                op,
                "done",
                external_id=linked.external_id,
                patient_external_id=linked.patient_external_id,
                already=True,
                operation_id=linked.operation_id,
            )
        settings = await self._settings(tenant_id)
        if not self._runs(op, settings):
            return await self._gate(tenant_id, op, key, record, actor, settings)
        patient_ref = self._ref(ask.patient)
        patient = await self._store.link(
            tenant_id, self._name, "patient", patient_ref.record_type, patient_ref.record_id
        )
        if patient is None:
            return await self._to_person(
                tenant_id,
                op,
                key,
                record,
                actor,
                "needs_person",
                "The patient is not in the order system yet, so the file has nowhere to go.",
            )
        order_id = ""
        if ask.order is not None:
            order_ref = self._ref(ask.order)
            order = await self._store.link(
                tenant_id, self._name, "order", order_ref.record_type, order_ref.record_id
            )
            if order is None:
                return await self._to_person(
                    tenant_id,
                    op,
                    key,
                    record,
                    actor,
                    "needs_person",
                    "The order is not in the order system yet, so the file has nowhere to go.",
                )
            order_id = order.external_id
        document = DmeDocument(
            name=ask.name,
            content_type=ask.content_type,
            data=ask.data,
            kind=ask.kind,
            folder=ask.folder,
        )
        system = self._need(DmeDocuments)
        patient_id = patient.external_id
        done = await self._attempt(
            tenant_id,
            op,
            key,
            record,
            actor,
            lambda: system.upload_document(
                document,
                patient_id=patient_id,
                order_id=order_id,
                idempotency_key=key,
                tenant_id=tenant_id,
            ),
            lambda file_id: file_id,
            patient_external_id=patient_id,
        )
        if done.done:
            await self._link(tenant_id, "document", record, done, done.external_id, patient_id)
        return done

    # ---- orders ------------------------------------------------------------------------

    async def remember_order(
        self,
        tenant_id: UUID,
        order: RecordRef,
        entry: DmeEntry,
        *,
        patient: RecordRef | None = None,
    ) -> builtins.list[ExternalLink]:
        """Keep the ids an order entry (`enter_order`) gave: the order's, and the
        patient's when the connector read it. Nothing is asked of the system."""
        kept: list[ExternalLink] = []
        if entry.external_id:
            kept.append(
                await self._store.add_link(
                    ExternalLink(
                        id=uuid4(),
                        tenant_id=tenant_id,
                        system=self._name,
                        kind="order",
                        record_type=clean_record_type(order.record_type),
                        record_id=order.record_id,
                        external_id=entry.external_id,
                        created_at=self._now(),
                        patient_external_id=entry.patient_id,
                    )
                )
            )
        if entry.patient_id and patient is not None:
            kept.append(
                await self._store.add_link(
                    ExternalLink(
                        id=uuid4(),
                        tenant_id=tenant_id,
                        system=self._name,
                        kind="patient",
                        record_type=clean_record_type(patient.record_type),
                        record_id=patient.record_id,
                        external_id=entry.patient_id,
                        created_at=self._now(),
                    )
                )
            )
        return kept

    async def order_status(
        self, tenant_id: UUID, order: RecordRef, *, actor: Actor
    ) -> OperationResult:
        record = self._ref(order)
        key = f"status:{uuid4()}"
        settings = await self._settings(tenant_id)
        if not self._runs("orders.status", settings):
            return await self._gate(tenant_id, "orders.status", key, record, actor, settings)
        linked = await self._store.link(
            tenant_id, self._name, "order", record.record_type, record.record_id
        )
        if linked is None:
            return await self._to_person(
                tenant_id,
                "orders.status",
                key,
                record,
                actor,
                "needs_person",
                "The order is not linked to the order system.",
            )
        system = self._need(DmeStatus)
        order_id = linked.external_id
        answer: list[DmeOrderStatus] = []

        def read() -> str:
            answer.append(system.order_status(order_id, tenant_id=tenant_id))
            return order_id

        done = await self._attempt(
            tenant_id, "orders.status", key, record, actor, read, lambda found: found
        )
        return replace(done, status=answer[0]) if answer and done.done else done

    # ---- the local "try it" ------------------------------------------------------------

    async def try_it(self, tenant_id: UUID, user_id: UUID) -> builtins.list[OperationResult]:
        """On a developer's machine with the fake order system only: a made-up patient goes
        through the operations the client switched on, so the flow can be seen end to end.
        Each run is its own patient."""
        if not self._try_it:
            raise ConflictError("trying the operations works only with the local fake system")
        run = uuid4()
        actor = Actor(user_id=user_id)
        patient = RecordRef(TRY_IT_RECORD, uuid5(run, "patient"))
        ask = PatientAsk(
            record=patient,
            first_name="Tryit",
            last_name=f"Example{run.hex[:6]}",
            birth_date="1970-01-01",
            member_id=f"TRY{run.hex[:8].upper()}",
        )
        results = [await self.ensure_patient(tenant_id, ask, key=f"try:{run}:p", actor=actor)]
        results.append(
            await self.upload_document(
                tenant_id,
                DocumentAsk(
                    record=RecordRef(TRY_IT_RECORD, uuid5(run, "document")),
                    patient=patient,
                    name="try-it.txt",
                    content_type="text/plain",
                    data=b"A made-up file from the local try-it.",
                    kind="other",
                ),
                key=f"try:{run}:d",
                actor=actor,
            )
        )
        return results

    # ---- inside ------------------------------------------------------------------------

    async def _settings(self, tenant_id: UUID) -> SystemSettings:
        found = await self._store.settings(tenant_id, self._name)
        return found or SystemSettings(tenant_id=tenant_id, system=self._name)

    def _runs(self, op: Operation, settings: SystemSettings) -> bool:
        return op in self._offered and settings.is_on(op)

    def _ref(self, ref: RecordRef) -> RecordRef:
        return RecordRef(clean_record_type(ref.record_type), ref.record_id)

    def _need(self, protocol: type[T]) -> T:
        if not isinstance(self._system, protocol):
            # `_runs` said it is offered, so the connector implements it.
            raise ValidationError("the order system does not offer this")
        return self._system

    def _patient(self, ask: PatientAsk, settings: SystemSettings) -> DmePatient:
        return DmePatient(
            first_name=ask.first_name,
            last_name=ask.last_name,
            birth_date=ask.birth_date,
            member_id=ask.member_id,
            payer_id=ask.payer_id,
            fields=apply_field_map(settings.field_map, ask.neutral()),
        )

    async def _search(
        self, tenant_id: UUID, patient: DmePatient, key: str, record: RecordRef, actor: Actor
    ) -> OperationResult:
        """Found: done with the id. None: done without one. Partial or several: a person."""
        system = self._need(DmePatients)
        outcome: list[str] = []

        def look() -> str:
            match = system.find_patient(patient, tenant_id=tenant_id)
            outcome.append(match.outcome)
            return match.patient_id if match.outcome == "found" else ""

        done = await self._attempt(
            tenant_id, "patients.search", key, record, actor, look, lambda found: found
        )
        if done.done and outcome and outcome[0] in ("partial", "several"):
            words = (
                "The order system has a patient that matches only in part."
                if outcome[0] == "partial"
                else "The order system has more than one patient that may be this one."
            )
            return await self._to_person(
                tenant_id, "patients.search", key, record, actor, "needs_person", words
            )
        return done

    async def _gate(
        self,
        tenant_id: UUID,
        op: Operation,
        key: str,
        record: RecordRef,
        actor: Actor,
        settings: SystemSettings,
    ) -> OperationResult:
        label = OPERATION_LABELS[op]
        if self._system is None:
            return await self._to_person(
                tenant_id,
                op,
                key,
                record,
                actor,
                "not_supported",
                f"{label}: no order system is connected, so a person does it.",
            )
        if op not in self._offered:
            return await self._to_person(
                tenant_id,
                op,
                key,
                record,
                actor,
                "not_supported",
                f"{label} is not supported by this system ({self._name}), so a person does it"
                " there.",
            )
        return await self._to_person(
            tenant_id,
            op,
            key,
            record,
            actor,
            "not_enabled",
            f"{label} is switched off for this organization, so a person does it there.",
        )

    async def _to_person(
        self,
        tenant_id: UUID,
        op: Operation,
        key: str,
        record: RecordRef,
        actor: Actor,
        state: OperationState,
        words: str,
    ) -> OperationResult:
        """Recorded once per key and reason: asking again does not raise a second task."""
        problem = clean_problem(words)
        latest = await self._store.latest_operation(tenant_id, self._name, op, key, state=state)
        if latest is not None and latest.problem == problem:
            return self._result(latest)
        now = self._now()
        attempt = await self._store.attempts(tenant_id, self._name, op, key) + 1
        kept = OperationRecord(
            id=uuid4(),
            tenant_id=tenant_id,
            system=self._name,
            operation=op,
            idempotency_key=key,
            record_type=record.record_type,
            record_id=record.record_id,
            state=state,
            started_at=now,
            attempt=attempt,
            by_user=actor.user_id,
            by_module=actor.module,
            problem=problem,
            finished_at=now,
        )
        task = await self._tasks.raise_task(kept, problem)
        kept = replace(kept, work_item_id=task)
        await self._store.add_operation(kept)
        _log.info("emr.operation", system=self._name, operation=op, state=state, id=str(kept.id))
        return self._result(kept)

    async def _attempt(
        self,
        tenant_id: UUID,
        op: Operation,
        key: str,
        record: RecordRef,
        actor: Actor,
        call: Callable[[], T],
        external: Callable[[T], str],
        *,
        patient_external_id: str = "",
    ) -> OperationResult:
        latest = await self._store.latest_operation(tenant_id, self._name, op, key)
        if latest is not None and latest.state == "done":
            return replace(self._result(latest), already=True)
        attempt = await self._store.attempts(tenant_id, self._name, op, key) + 1
        pending = await self._store.pending_operations(tenant_id, self._name, op, key)
        started = OperationRecord(
            id=uuid4(),
            tenant_id=tenant_id,
            system=self._name,
            operation=op,
            idempotency_key=key,
            record_type=record.record_type,
            record_id=record.record_id,
            state="pending",
            started_at=self._now(),
            attempt=attempt,
            by_user=actor.user_id,
            by_module=actor.module,
            patient_external_id=patient_external_id,
        )
        await self._store.add_operation(started)
        try:
            value = await asyncio.to_thread(call)
        except OutsideSystemError as error:
            finished = replace(
                started, state="failed", problem=clean_problem(str(error)), finished_at=self._now()
            )
        else:
            finished = replace(
                started,
                state="done",
                external_id=external(value),
                finished_at=self._now(),
            )
        await self._store.finish_operation(finished)
        for older in pending:
            await self._store.finish_operation(
                replace(
                    older,
                    state="failed",
                    problem="No answer was kept for this attempt; a later attempt with the"
                    " same key settled it.",
                    finished_at=self._now(),
                )
            )
        _log.info(
            "emr.operation",
            system=self._name,
            operation=op,
            state=finished.state,
            attempt=attempt,
            id=str(finished.id),
        )
        return self._result(finished)

    async def _link(
        self,
        tenant_id: UUID,
        kind: LinkKind,
        record: RecordRef,
        result: OperationResult,
        external_id: str,
        patient_external_id: str = "",
    ) -> ExternalLink:
        return await self._store.add_link(
            ExternalLink(
                id=uuid4(),
                tenant_id=tenant_id,
                system=self._name,
                kind=kind,
                record_type=record.record_type,
                record_id=record.record_id,
                external_id=external_id,
                created_at=self._now(),
                operation_id=result.operation_id,
                patient_external_id=patient_external_id,
            )
        )

    def _result(self, record: OperationRecord) -> OperationResult:
        return OperationResult(
            record.operation,
            record.state,
            external_id=record.external_id,
            patient_external_id=record.patient_external_id,
            already=record.already,
            problem=record.problem,
            work_item_id=record.work_item_id,
            operation_id=record.id,
        )
