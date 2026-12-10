"""A complete order system in memory, behind `DmeSystem` and every optional operation (GF16).

It stands in for a client's own system in tests and in the local "try it" mode
(`CONNECT_INTAKE_DME_TRY_IT`, developer's machine only), so Intake's hand-over and the later
"stop after the patient and documents" flow can be run end to end without any real system.
It calls nothing outside and knows nothing of any vendor: no screens, no field names, no id
formats of a real product. Its ids say plainly that they are made up (`FAKE-P-00001`).

What it keeps is per client (`tenant_id`), so one client never sees another's patients. A
key used twice returns the first answer and changes nothing: the retry after an unknown
result is safe. `lose_next_answer` makes the next call do its work and then raise
`NoAnswer`, as a real system that saved but timed out would.

`operations` limits what it offers, to stand in for a system that cannot do everything (for
example no file on a patient without an order).
"""

from __future__ import annotations

import threading
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from functools import cache
from uuid import UUID

from connect.integrations.ports import (
    DME_OPERATIONS,
    DmeDocument,
    DmeEntry,
    DmeOperation,
    DmeOrder,
    DmeOrderStatus,
    DmeOrderStatusState,
    DmePatient,
    DmePatientMatch,
    NoAnswer,
    OutsideSystemError,
)

SYSTEM = "fake"
_NO_TENANT = UUID(int=0)


def _same(a: str, b: str) -> bool:
    return a.strip().casefold() == b.strip().casefold()


@dataclass
class FakePatientRecord:
    id: str
    patient: DmePatient


@dataclass
class FakeFile:
    id: str
    patient_id: str
    order_id: str
    name: str
    kind: str
    folder: str
    size: int


@dataclass
class FakeOrderRecord:
    id: str
    patient_id: str
    order: DmeOrder
    status: DmeOrderStatusState = "open"


@dataclass
class _Books:
    """One client's records."""

    patients: dict[str, FakePatientRecord] = field(default_factory=dict[str, FakePatientRecord])
    orders: dict[str, FakeOrderRecord] = field(default_factory=dict[str, FakeOrderRecord])
    files: dict[str, FakeFile] = field(default_factory=dict[str, FakeFile])
    by_key: dict[str, str] = field(default_factory=dict[str, str])
    updated: set[str] = field(default_factory=set[str])


class FakeEmr:
    """`DmeSystem`, `DmeEntryReport`, `DmeCapabilities`, `DmePatients`, `DmeDocuments` and
    `DmeStatus` in memory."""

    system_name = SYSTEM

    def __init__(self, operations: Iterable[DmeOperation] | None = None) -> None:
        self._operations: frozenset[DmeOperation] = (
            frozenset(DME_OPERATIONS) if operations is None else frozenset(operations)
        )
        self._books: dict[UUID, _Books] = {}
        self._entries: dict[str, DmeEntry] = {}
        self._lock = threading.Lock()
        self._lose = 0
        self._serial = 0
        self.calls: list[str] = []
        """The operations called, in order: what a test counts. No patient data."""

    # ---- test controls ---------------------------------------------------------------

    def lose_next_answer(self, times: int = 1) -> None:
        """The next calls do their work, then raise `NoAnswer`."""
        with self._lock:
            self._lose = times

    def set_status(
        self, order_id: str, state: DmeOrderStatusState, *, tenant_id: UUID | None = None
    ) -> None:
        with self._lock:
            self._books_of(tenant_id).orders[order_id].status = state

    def patients(self, tenant_id: UUID | None = None) -> list[FakePatientRecord]:
        with self._lock:
            return list(self._books_of(tenant_id).patients.values())

    def files(self, tenant_id: UUID | None = None) -> list[FakeFile]:
        with self._lock:
            return list(self._books_of(tenant_id).files.values())

    def orders(self, tenant_id: UUID | None = None) -> list[FakeOrderRecord]:
        with self._lock:
            return list(self._books_of(tenant_id).orders.values())

    def add_patient(self, patient: DmePatient, *, tenant_id: UUID | None = None) -> str:
        """Put a patient there as if someone had added them by hand."""
        with self._lock:
            return self._new_patient(self._books_of(tenant_id), patient)

    # ---- DmeCapabilities -------------------------------------------------------------

    def operations(self) -> frozenset[DmeOperation]:
        return self._operations

    # ---- DmeSystem -------------------------------------------------------------------

    def enter_order(
        self, order: DmeOrder, *, idempotency_key: str, tenant_id: UUID | None = None
    ) -> str:
        with self._lock:
            self._call("orders.enter")
            books = self._books_of(tenant_id)
            key = f"orders.enter:{idempotency_key}"
            if key in books.by_key:
                found = books.by_key[key]
                self._entries[idempotency_key] = DmeEntry(
                    external_id=found,
                    already_entered=True,
                    patient_id=books.orders[found].patient_id,
                )
                return self._answer(found)
            patient = DmePatient(
                first_name=order.first_name,
                last_name=order.last_name,
                birth_date=order.birth_date,
                member_id=order.member_id,
                payer_id=order.payer_id,
            )
            match = self._match(books, patient)
            if match.outcome in ("partial", "several"):
                raise OutsideSystemError(
                    "The order system has a patient that matches only in part. A person must "
                    "choose the patient there."
                )
            how = "found" if match.outcome == "found" else "created"
            patient_id = match.patient_id or self._new_patient(books, patient)
            order_id = self._next("FAKE-O")
            books.orders[order_id] = FakeOrderRecord(
                order_id, patient_id, replace(order, documents=(), notes=())
            )
            for document in order.documents:
                self._new_file(books, document, patient_id, order_id)
            books.by_key[key] = order_id
            self._entries[idempotency_key] = DmeEntry(
                external_id=order_id,
                patient="found" if how == "found" else "created",
                documents_attached=len(order.documents),
                patient_id=patient_id,
            )
            return self._answer(order_id)

    def read_order(self, external_id: str, *, tenant_id: UUID | None = None) -> DmeOrder:
        with self._lock:
            self._call("orders.read")
            found = self._books_of(tenant_id).orders.get(external_id)
            if found is None:
                raise OutsideSystemError("The order is not in the order system.")
            return found.order

    def entry(self, idempotency_key: str) -> DmeEntry | None:
        with self._lock:
            return self._entries.get(idempotency_key)

    # ---- DmePatients -----------------------------------------------------------------

    def find_patient(
        self, patient: DmePatient, *, tenant_id: UUID | None = None
    ) -> DmePatientMatch:
        with self._lock:
            self._call("patients.search")
            return self._match(self._books_of(tenant_id), patient)

    def create_patient(
        self, patient: DmePatient, *, idempotency_key: str, tenant_id: UUID | None = None
    ) -> str:
        with self._lock:
            self._call("patients.create")
            books = self._books_of(tenant_id)
            key = f"patients.create:{idempotency_key}"
            if key not in books.by_key:
                books.by_key[key] = self._new_patient(books, patient)
            return self._answer(books.by_key[key])

    def update_patient(
        self,
        patient_id: str,
        patient: DmePatient,
        *,
        idempotency_key: str,
        tenant_id: UUID | None = None,
    ) -> None:
        with self._lock:
            self._call("patients.update")
            books = self._books_of(tenant_id)
            record = books.patients.get(patient_id)
            if record is None:
                raise OutsideSystemError("The patient is not in the order system.")
            key = f"patients.update:{idempotency_key}"
            if key not in books.updated:
                record.patient = patient
                books.updated.add(key)
            self._answer("")

    # ---- DmeDocuments ----------------------------------------------------------------

    def upload_document(
        self,
        document: DmeDocument,
        *,
        patient_id: str,
        order_id: str = "",
        idempotency_key: str,
        tenant_id: UUID | None = None,
    ) -> str:
        with self._lock:
            operation: DmeOperation = "documents.to_order" if order_id else "documents.to_patient"
            self._call(operation)
            books = self._books_of(tenant_id)
            if patient_id not in books.patients:
                raise OutsideSystemError("The patient is not in the order system.")
            if order_id and (
                order_id not in books.orders or books.orders[order_id].patient_id != patient_id
            ):
                raise OutsideSystemError("The order is not this patient's in the order system.")
            key = f"documents:{idempotency_key}"
            if key not in books.by_key:
                books.by_key[key] = self._new_file(books, document, patient_id, order_id)
            return self._answer(books.by_key[key])

    # ---- DmeStatus -------------------------------------------------------------------

    def order_status(self, order_id: str, *, tenant_id: UUID | None = None) -> DmeOrderStatus:
        with self._lock:
            self._call("orders.status")
            found = self._books_of(tenant_id).orders.get(order_id)
            if found is None:
                raise OutsideSystemError("The order is not in the order system.")
            return DmeOrderStatus(state=found.status, label=found.status.replace("_", " "))

    # ---- inside ----------------------------------------------------------------------

    def _call(self, operation: DmeOperation) -> None:
        if operation not in self._operations:
            raise OutsideSystemError("The order system does not offer this.")
        self.calls.append(operation)

    def _answer(self, value: str) -> str:
        if self._lose > 0:
            self._lose -= 1
            raise NoAnswer("The order system did not answer in time.")
        return value

    def _books_of(self, tenant_id: UUID | None) -> _Books:
        return self._books.setdefault(tenant_id or _NO_TENANT, _Books())

    def _next(self, prefix: str) -> str:
        self._serial += 1
        return f"{prefix}-{self._serial:05d}"

    def _new_patient(self, books: _Books, patient: DmePatient) -> str:
        patient_id = self._next("FAKE-P")
        books.patients[patient_id] = FakePatientRecord(patient_id, patient)
        return patient_id

    def _new_file(
        self, books: _Books, document: DmeDocument, patient_id: str, order_id: str
    ) -> str:
        file_id = self._next("FAKE-D")
        books.files[file_id] = FakeFile(
            id=file_id,
            patient_id=patient_id,
            order_id=order_id,
            name=document.name,
            kind=document.kind,
            folder=document.folder,
            size=len(document.data),
        )
        return file_id

    def _match(self, books: _Books, patient: DmePatient) -> DmePatientMatch:
        """Same last name and birth date are candidates. One candidate whose member id is
        the same (or not given on either side) and whose first name is the same is found;
        a candidate that differs on either is a partial match; more than one is several."""
        candidates = [
            record
            for record in books.patients.values()
            if _same(record.patient.last_name, patient.last_name)
            and record.patient.birth_date.strip() == patient.birth_date.strip()
        ]
        if not candidates:
            return DmePatientMatch("none")
        if len(candidates) > 1:
            return DmePatientMatch("several", candidates=len(candidates))
        record = candidates[0]
        member_same = (
            not record.patient.member_id
            or not patient.member_id
            or _same(record.patient.member_id, patient.member_id)
        )
        if member_same and _same(record.patient.first_name, patient.first_name):
            return DmePatientMatch("found", patient_id=record.id, candidates=1)
        return DmePatientMatch("partial", candidates=1)


@cache
def try_it_emr() -> FakeEmr:
    """The one fake order system of a developer's machine in "try it" mode: Intake's
    hand-over and the order-system operations reach the same records."""
    return FakeEmr()
