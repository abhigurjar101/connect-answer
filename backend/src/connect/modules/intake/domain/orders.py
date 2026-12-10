"""Documents, patients and orders: sorting a fax, matching a patient, finding an open order."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields
from datetime import datetime
from typing import Any, Literal, cast, get_args
from uuid import UUID

from connect.modules.intake.domain.fields import normalise
from connect.modules.intake.domain.lists import ListDef, allows
from connect.modules.intake.domain.order_type import OrderKind, kind_of
from connect.modules.intake.domain.records import (
    Address,
    Contact,
    Insurance,
    OrderExtras,
    from_dict,
)
from connect.platform.common.errors import ValidationError

DocumentKind = Literal[
    "prescription",
    "chart_notes",
    "study",
    "insurance",
    "face_sheet",
    "cmn",
    "authorization_reply",
    "cover_sheet",
    "other",
    "records_request",
    "signed_form",
    "remittance",
    "payer_letter",
    "marketing_junk",
]
"""The last five are not part of an order: a fax of only those goes to the inbox's queues
(see `domain/inbox.py`)."""
DOCUMENT_KINDS: tuple[DocumentKind, ...] = get_args(DocumentKind)

DOCUMENT_LABEL: dict[DocumentKind, str] = {
    "prescription": "Prescription",
    "chart_notes": "Chart notes",
    "study": "Study or test result",
    "insurance": "Insurance card or details",
    "face_sheet": "Face sheet",
    "cmn": "Certificate of medical necessity",
    "authorization_reply": "Prior authorization reply",
    "cover_sheet": "Cover sheet",
    "other": "Other",
    "records_request": "Records request",
    "signed_form": "Signed form returned",
    "remittance": "Remittance or EOB",
    "payer_letter": "Payer letter",
    "marketing_junk": "Junk or marketing",
}

FaxKind = Literal[
    "new_order",
    "authorization_reply",
    "other",
    "records_request",
    "signed_form",
    "remittance",
    "payer_letter",
    "marketing_junk",
]
"""What a case's fax is. The last five are inbox documents, not orders."""
NOT_ORDER_PAGES: frozenset[DocumentKind] = frozenset(
    {"records_request", "signed_form", "remittance", "payer_letter", "marketing_junk"}
)


@dataclass(frozen=True, slots=True)
class PageLabel:
    """What one page is, and which patient on the fax it belongs to."""

    page: int
    kind: DocumentKind
    patient: int = 1
    """1 for the first patient named on the fax, 2 for the next, and so on."""


@dataclass(frozen=True, slots=True)
class Document:
    kind: DocumentKind
    pages: tuple[int, ...]
    fax_id: UUID | None = None
    """The fax these pages are on, when it is not the case's own fax: a document filed on
    the order from a later fax. None for the case's own fax, and for documents filed before
    the source was kept."""


@dataclass(frozen=True, slots=True)
class PatientPart:
    """The pages of a fax that belong to one patient."""

    patient: int
    documents: tuple[Document, ...]

    @property
    def pages(self) -> tuple[int, ...]:
        return tuple(page for document in self.documents for page in document.pages)

    @property
    def kinds(self) -> frozenset[DocumentKind]:
        return frozenset(document.kind for document in self.documents)

    @property
    def fax_kind(self) -> FaxKind:
        real = [kind for kind in self.kinds if kind != "cover_sheet"]
        # A part with no page of an order is for a person to name. A whole fax of one
        # inbox kind never gets here: it goes to its queue (see `domain/inbox.py`).
        if all(kind == "other" or kind in NOT_ORDER_PAGES for kind in real):
            return "other"
        if all(kind == "authorization_reply" for kind in real):
            return "authorization_reply"
        return "new_order"


def split(labels: Sequence[PageLabel], page_count: int) -> tuple[PatientPart, ...]:
    """Group a fax's pages into documents, one set per patient.

    Consecutive pages of the same kind are one document. A page the sorter did not label is
    kept as `other`, so no page is ever dropped. A cover sheet goes with the first patient.
    """
    by_page = {label.page: label for label in labels if 1 <= label.page <= page_count}
    parts: dict[int, list[Document]] = {}
    for page in range(1, page_count + 1):
        label = by_page.get(page) or PageLabel(page, "other")
        patient = 1 if label.kind == "cover_sheet" else max(label.patient, 1)
        documents = parts.setdefault(patient, [])
        last = documents[-1] if documents else None
        if last and last.kind == label.kind and last.pages[-1] == page - 1:
            documents[-1] = Document(last.kind, (*last.pages, page))
        else:
            documents.append(Document(label.kind, (page,)))
    return tuple(PatientPart(patient, tuple(parts[patient])) for patient in sorted(parts))


@dataclass(frozen=True, slots=True)
class PatientDetails:
    first_name: str
    last_name: str
    dob: str
    """ISO date, or empty when not known."""
    phone: str = ""
    address: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""
    member_id: str = ""
    payer_name: str = ""
    group_number: str = ""
    middle_name: str = ""
    title: str = ""
    suffix: str = ""
    gender: str = ""
    status: str = "A"
    marital_status: str = ""
    legacy_id: str = ""
    language: str = ""
    contact_methods: tuple[str, ...] = ()
    mobile: str = ""
    work_phone: str = ""
    email: str = ""
    do_not_disturb: bool = False
    death_date: str = ""
    race: str = ""
    ethnicity: str = ""
    weight_lbs: float | None = None
    height_ft: int | None = None
    height_in: int | None = None
    custom: str = ""
    address2: str = ""
    county: str = ""
    time_zone: str = ""
    addresses: tuple[Address, ...] = ()
    """Addresses besides the main one above: billing, delivery and so on."""
    contacts: tuple[Contact, ...] = ()
    insurances: tuple[Insurance, ...] = ()


def patient_from_dict(data: Mapping[str, object]) -> PatientDetails:
    """A patient's details from stored JSON, ignoring keys they no longer have."""
    known = {field.name for field in fields(PatientDetails)}
    values = {key: value for key, value in data.items() if key in known}

    def rows(key: str) -> Sequence[Mapping[str, object]]:
        return cast(Sequence[Mapping[str, object]], values.get(key) or ())

    values["contact_methods"] = tuple(
        str(method) for method in cast(Sequence[object], values.get("contact_methods") or ())
    )
    values["addresses"] = tuple(from_dict(Address, row) for row in rows("addresses"))
    values["contacts"] = tuple(from_dict(Contact, row) for row in rows("contacts"))
    values["insurances"] = tuple(from_dict(Insurance, row) for row in rows("insurances"))
    return PatientDetails(**cast(Any, values))


@dataclass(frozen=True, slots=True)
class Patient:
    id: UUID
    tenant_id: UUID
    details: PatientDetails
    created_at: datetime


def _names(details: PatientDetails) -> frozenset[str]:
    return frozenset({normalise("name", details.first_name), normalise("name", details.last_name)})


def _extra_identifiers(details: PatientDetails) -> frozenset[str]:
    found = {
        f"member:{normalise('identifier', details.member_id)}" if details.member_id else "",
        f"phone:{normalise('phone', details.phone)}" if normalise("phone", details.phone) else "",
        f"zip:{normalise('identifier', details.zip)[:5]}" if details.zip else "",
    }
    return frozenset(found - {""})


MatchKind = Literal["exact", "none", "unclear"]


@dataclass(frozen=True, slots=True)
class PatientMatch:
    kind: MatchKind
    patient_id: UUID | None = None
    candidates: tuple[UUID, ...] = ()
    """Patients a person should choose between."""


def match_patient(read: PatientDetails, known: Sequence[Patient]) -> PatientMatch:
    """Link only on an exact match: both names, the date of birth, and one more identifier.

    The names may be in either order. Same names and date of birth without a third
    identifier in common is not enough to link by itself, and too close to create a second
    record, so a person decides.
    """
    if not read.first_name or not read.last_name or not read.dob:
        return PatientMatch("unclear", candidates=tuple(p.id for p in known[:10]))
    names, extra = _names(read), _extra_identifiers(read)
    same_person = [
        patient
        for patient in known
        if _names(patient.details) == names and patient.details.dob == read.dob
    ]
    exact = [p for p in same_person if extra & _extra_identifiers(p.details)]
    if len(exact) == 1 and len(same_person) == 1:
        return PatientMatch("exact", patient_id=exact[0].id)
    if same_person:
        return PatientMatch("unclear", candidates=tuple(p.id for p in same_person))
    # Same member ID under another name is someone to look at, not a new patient.
    member = normalise("identifier", read.member_id)
    shared = [p for p in known if member and normalise("identifier", p.details.member_id) == member]
    if shared:
        return PatientMatch("unclear", candidates=tuple(p.id for p in shared))
    return PatientMatch("none")


@dataclass(frozen=True, slots=True)
class OrderItem:
    hcpcs: str
    units: int = 1
    diagnoses: tuple[str, ...] = ()
    """ICD-10 codes that justify this item."""
    charge_cents: int | None = None
    authorization_required: bool | None = None
    price_type: str = ""
    modifiers: tuple[str, ...] = ()
    notes: str = ""


OrderState = Literal["open", "done", "cancelled"]


@dataclass(frozen=True, slots=True)
class Order:
    id: UUID
    tenant_id: UUID
    patient_id: UUID
    number: str
    items: tuple[OrderItem, ...]
    state: OrderState
    new_setup: bool
    created_at: datetime
    physician_name: str = ""
    physician_npi: str = ""
    order_date: str = ""
    signed_date: str = ""
    payer_id: str = ""
    authorization_number: str = ""
    authorization_expires: str = ""
    expiry_alerted: bool = False
    same_similar: str = ""
    """What the Same or Similar check found, in words."""
    external_id: str = ""
    """The order's id in the client's own system, once it is entered there."""
    extras: OrderExtras = field(default_factory=OrderExtras)
    closed_at: datetime | None = None
    """When the order was last finished or cancelled. None while it is open. Read from the
    shared order's last status change; saving an order does not write it."""

    @property
    def codes(self) -> frozenset[str]:
        return frozenset(item.hcpcs for item in self.items)

    @property
    def kind(self) -> OrderKind:
        """The order's type (`domain/order_type.py`). An order made before replacement and
        recertification keeps the type `new_setup` gave it."""
        return kind_of(self.extras.type_kind) or ("new_setup" if self.new_setup else "resupply")


OpenOrderKind = Literal["none", "same", "unclear"]


@dataclass(frozen=True, slots=True)
class OpenOrderMatch:
    kind: OpenOrderKind
    order_id: UUID | None = None
    candidates: tuple[UUID, ...] = ()


def find_open_order(codes: frozenset[str], orders: Sequence[Order]) -> OpenOrderMatch:
    """Whether this fax is for an order the patient already has open.

    The same order means the same products. Some products in common, or no codes on the
    fax at all while orders are open, is for a person to decide.
    """
    opened = [order for order in orders if order.state == "open"]
    if not opened:
        return OpenOrderMatch("none")
    if not codes:
        return OpenOrderMatch("unclear", candidates=tuple(order.id for order in opened))
    same = [order for order in opened if order.codes == codes]
    if len(same) == 1:
        return OpenOrderMatch("same", order_id=same[0].id)
    overlapping = [order for order in opened if order.codes & codes]
    if overlapping:
        return OpenOrderMatch("unclear", candidates=tuple(order.id for order in overlapping))
    return OpenOrderMatch("none")


def build_items(hcpcs: Sequence[str], diagnoses: Sequence[str]) -> tuple[OrderItem, ...]:
    """One item per HCPCS code. Every diagnosis on the order is linked to every item; a
    person narrows the link at review when an item has its own diagnosis."""
    codes = tuple(dict.fromkeys(normalise("code", code) for code in hcpcs if code.strip()))
    linked = tuple(dict.fromkeys(normalise("code", code) for code in diagnoses if code.strip()))
    return tuple(OrderItem(hcpcs=code, diagnoses=linked) for code in codes)


MAX_ITEMS = 60


def clean_items(raw: object, lists: Sequence[ListDef]) -> tuple[OrderItem, ...]:
    """The items of an order a person saved: each needs an HCPCS code and a quantity, and no
    code or diagnosis may be given twice."""
    if raw is None:
        return ()
    if not isinstance(raw, (list, tuple)) or len(cast(Sequence[object], raw)) > MAX_ITEMS:
        raise ValidationError("the items must be a list")
    items: list[OrderItem] = []
    seen: set[str] = set()
    for row in cast(Sequence[object], raw):
        if not isinstance(row, Mapping):
            raise ValidationError("each item must have an HCPCS code")
        line = cast(Mapping[str, object], row)
        code = normalise("code", str(line.get("hcpcs") or ""))
        if not code:
            raise ValidationError("each item needs an HCPCS code")
        if code in seen:
            raise ValidationError(f"{code} is on the order twice")
        seen.add(code)
        try:
            given = line.get("units")
            units = 1 if given is None or given == "" else int(cast(Any, given))
        except TypeError, ValueError:
            raise ValidationError(f"the quantity for {code} is not a number") from None
        if not 1 <= units <= 999999:
            raise ValidationError(f"the quantity for {code} must be at least 1")
        diagnoses = [
            normalise("code", str(value))
            for value in cast(Sequence[object], line.get("diagnoses") or ())
            if str(value).strip()
        ]
        if len(diagnoses) != len(set(diagnoses)):
            raise ValidationError(f"a diagnosis is given twice for {code}")
        modifiers = tuple(
            str(value).strip()
            for value in cast(Sequence[object], line.get("modifiers") or ())
            if str(value).strip()
        )
        if len(modifiers) > 4:
            raise ValidationError(f"{code} can have at most four modifiers")
        for modifier in modifiers:
            if not allows(lists, "modifier", modifier):
                raise ValidationError(f"choose the modifiers for {code} from the list")
        price_type = str(line.get("price_type") or "").strip()
        if not allows(lists, "price_type", price_type):
            raise ValidationError(f"choose rental or purchase for {code} from the list")
        items.append(
            OrderItem(
                hcpcs=code,
                units=units,
                diagnoses=tuple(diagnoses),
                price_type=price_type,
                modifiers=modifiers,
                notes=" ".join(str(line.get("notes") or "").split())[:255],
            )
        )
    return tuple(items)
