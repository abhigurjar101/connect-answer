"""The payer's whole answer in neutral terms: plans, benefits per service type, every entry of
every network bucket with its notes and contacts, the payers named, and who the patient and
the subscriber are.

A provider's adapter translates its own field names and codes into this shape (see
`connect.integrations.ports.COVERAGE_DOCUMENT`); coverage reads it here, tolerantly: a part
it does not know is ignored, a part that is missing stays empty. Every part keeps `where`,
the path in the provider's answer it was read from, so a screen can say where an answer
came from. Amounts stay as the payer gave them (decimal text) until code reads them.

It holds patient data: it is sealed where it is stored and never logged.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, cast

Network = Literal["in", "out", "none", "not_applicable"]
NETWORKS: tuple[Network, ...] = ("in", "out", "none", "not_applicable")
EntryGroup = Literal[
    "status",
    "copay",
    "coinsurance",
    "deductible",
    "out_of_pocket",
    "description",
    "limitation",
    "non_covered",
    "pre_existing",
]
ENTRY_GROUPS: tuple[EntryGroup, ...] = (
    "status",
    "copay",
    "coinsurance",
    "deductible",
    "out_of_pocket",
    "description",
    "limitation",
    "non_covered",
    "pre_existing",
)
OPEN_END = "9999-12-31"
"""An end date the payer gives for no end."""

ACTIVE_CODES = frozenset({"1", "2", "3", "4", "5"})
"""X12 eligibility codes for active coverage (1 active; 2 to 5 active with a condition)."""
INACTIVE_CODES = frozenset({"6", "7", "8"})
NON_COVERED_CODE = "I"
SELF = "18"
"""The X12 relationship code for the subscriber themself."""
VENDOR = "VN"
PAYER_CONTACT = "PR"
PRIMARY_CARE = "P3"
YEAR_TO_DATE = "24"
REMAINING = "29"


def _text(value: object, most: int = 500) -> str:
    return "" if value is None else " ".join(str(value).split())[:most]


def _flag(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    text = _text(value).casefold()
    if text in ("true", "yes", "y", "1"):
        return True
    if text in ("false", "no", "n", "0"):
        return False
    return None


def _map(value: object) -> Mapping[str, Any]:
    return cast(Mapping[str, Any], value) if isinstance(value, Mapping) else {}


def _rows(value: object) -> list[Mapping[str, Any]]:
    if not isinstance(value, list):
        return []
    return [cast(Mapping[str, Any], r) for r in cast(list[Any], value) if isinstance(r, Mapping)]


def _texts(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(t for t in (_text(v, 1000) for v in cast(list[Any], value)) if t)


def decimal_of(text: str) -> Decimal | None:
    """A payer's amount as a number; None when it is not one."""
    cleaned = text.replace("$", "").replace(",", "").replace("%", "").strip()
    if not cleaned:
        return None
    try:
        number = Decimal(cleaned)
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def cents_of(text: str) -> int | None:
    number = decimal_of(text)
    if number is None or number < 0:
        return None
    return int((number * 100).to_integral_value())


def open_end(text: str) -> bool:
    return not text or text.startswith(OPEN_END)


@dataclass(frozen=True, slots=True)
class Contact:
    type: str = ""
    type_code: str = ""
    category: str = ""
    name: str = ""
    phones: tuple[str, ...] = ()
    urls: tuple[str, ...] = ()
    where: str = ""

    @property
    def phone(self) -> str:
        return self.phones[0] if self.phones else ""


@dataclass(frozen=True, slots=True)
class PayerNote:
    text: str
    type: str = ""
    type_code: str = ""
    where: str = ""


@dataclass(frozen=True, slots=True)
class Entry:
    """One entry of a benefit's network bucket: an amount, a status, a limit, a note."""

    group: EntryGroup
    network: Network
    where: str = ""
    amount: str = ""
    units: str = ""
    amount_period: str = ""
    amount_period_code: str = ""
    total: str = ""
    total_period: str = ""
    remaining: str = ""
    remaining_period: str = ""
    remaining_period_code: str = ""
    level: str = ""
    """`individual`, `family` or empty."""
    level_code: str = ""
    begin: str = ""
    end: str = ""
    place_of_service: str = ""
    place_of_service_code: str = ""
    quantity: str = ""
    quantity_qualifier: str = ""
    quantity_qualifier_code: str = ""
    authorization_required: bool | None = None
    authorization_unknown: bool = False
    insurance_type: str = ""
    insurance_type_code: str = ""
    description: str = ""
    status: str = ""
    status_code: str = ""
    notes: tuple[str, ...] = ()
    contacts: tuple[Contact, ...] = ()

    @property
    def percent(self) -> bool:
        return self.units.casefold().startswith("percent")

    @property
    def vendors(self) -> tuple[Contact, ...]:
        return tuple(c for c in self.contacts if c.type_code == VENDOR)

    def note_where(self, index: int) -> str:
        return f"{self.where}.payerNotes[{index}]" if self.where else ""


@dataclass(frozen=True, slots=True)
class Benefit:
    service_type: str
    name: str = ""
    status: str = ""
    status_code: str = ""
    entries: tuple[Entry, ...] = ()
    notes: tuple[PayerNote, ...] = ()
    contacts: tuple[Contact, ...] = ()
    where: str = ""

    def of(self, group: EntryGroup, network: Network | None = None) -> tuple[Entry, ...]:
        return tuple(
            e
            for e in self.entries
            if e.group == group and (network is None or e.network == network)
        )

    @property
    def networks(self) -> frozenset[Network]:
        """The buckets the payer filled for this benefit."""
        return frozenset(e.network for e in self.entries)


@dataclass(frozen=True, slots=True)
class AdditionalPayer:
    name: str = ""
    payer_id: str = ""
    member_id: str = ""
    insurance_type: str = ""
    insurance_type_code: str = ""
    third_party_administrator: str = ""
    last_update: str = ""
    notes: tuple[str, ...] = ()
    where: str = ""


@dataclass(frozen=True, slots=True)
class PlanDates:
    coverage_start: str = ""
    coverage_end: str = ""
    policy_effective: str = ""
    policy_expiration: str = ""
    plan_start: str = ""
    plan_end: str = ""
    eligibility_start: str = ""
    eligibility_end: str = ""

    def ranges(self) -> tuple[tuple[str, str, str, str], ...]:
        """(what, start, end, the field names) for each range the payer gave."""
        found: list[tuple[str, str, str, str]] = []
        for what, start, end, names in (
            ("coverage", self.coverage_start, self.coverage_end, "coverageStartDate"),
            ("policy", self.policy_effective, self.policy_expiration, "policyEffectiveDate"),
            ("plan", self.plan_start, self.plan_end, "planStartDate"),
            ("eligibility", self.eligibility_start, self.eligibility_end, "eligibilityStartDate"),
        ):
            if start or end:
                found.append((what, start, end, names))
        return tuple(found)


@dataclass(frozen=True, slots=True)
class Plan:
    status: str = ""
    status_code: str = ""
    group_number: str = ""
    group_name: str = ""
    plan_number: str = ""
    plan_name: str = ""
    insurance_type: str = ""
    insurance_type_code: str = ""
    dates: PlanDates = field(default_factory=PlanDates)
    additional_payers: tuple[AdditionalPayer, ...] = ()
    benefits: tuple[Benefit, ...] = ()
    contacts: tuple[Contact, ...] = ()
    notes: tuple[PayerNote, ...] = ()
    where: str = ""

    @property
    def active(self) -> bool:
        return self.status_code in ACTIVE_CODES

    def benefits_for(self, service_type: str) -> tuple[Benefit, ...]:
        return tuple(b for b in self.benefits if b.service_type == service_type)

    @property
    def payer_contacts(self) -> tuple[Contact, ...]:
        found = [c for c in self.contacts if c.type_code == PAYER_CONTACT and c.phone]
        for benefit in self.benefits:
            found += [c for c in benefit.contacts if c.type_code == PAYER_CONTACT and c.phone]
        return tuple(found)


@dataclass(frozen=True, slots=True)
class PersonAnswer:
    first_name: str = ""
    middle_name: str = ""
    last_name: str = ""
    member_id: str = ""
    gender: str = ""
    birth_date: str = ""
    relationship: str = ""
    relationship_code: str = ""
    update_your_records: bool = False
    where: str = ""


@dataclass(frozen=True, slots=True)
class PayerAnswer:
    name: str = ""
    payer_id: str = ""
    response_name: str = ""
    response_payer_id: str = ""
    third_party_administrator: str = ""
    where: str = ""


@dataclass(frozen=True, slots=True)
class Supplemental:
    eligible_for_cob: bool | None = None
    out_of_area: bool | None = None
    care_summary_reason: str = ""
    flags: tuple[tuple[str, bool], ...] = ()
    where: str = ""


@dataclass(frozen=True, slots=True)
class CoverageDocument:
    reference: str = ""
    status_code: str = ""
    as_of: str = ""
    expires: str = ""
    eta: str = ""
    requested_service_types: tuple[tuple[str, str], ...] = ()
    payer: PayerAnswer = field(default_factory=PayerAnswer)
    subscriber: PersonAnswer = field(default_factory=PersonAnswer)
    patient: PersonAnswer = field(default_factory=PersonAnswer)
    supplemental: Supplemental = field(default_factory=Supplemental)
    plans: tuple[Plan, ...] = ()

    def plan(self, service_types: tuple[str, ...] = ()) -> tuple[int, Plan] | None:
        """The plan read: the first active one with a benefit for a service type asked,
        else the first active one, else the first."""
        active = [(i, p) for i, p in enumerate(self.plans) if p.active]
        for index, plan in active:
            if any(plan.benefits_for(code) for code in service_types):
                return index, plan
        if active:
            return active[0]
        return (0, self.plans[0]) if self.plans else None


# ---- reading the neutral mapping ----------------------------------------------------------


def _contact(row: Mapping[str, Any]) -> Contact:
    return Contact(
        type=_text(row.get("type"), 80),
        type_code=_text(row.get("type_code"), 10).upper(),
        category=_text(row.get("category"), 80),
        name=_text(row.get("name"), 200),
        phones=_texts(row.get("phones"))[:5],
        urls=_texts(row.get("urls"))[:5],
        where=_text(row.get("where"), 300),
    )


def _contacts(value: object) -> tuple[Contact, ...]:
    return tuple(_contact(r) for r in _rows(value))[:20]


def _notes(value: object) -> tuple[PayerNote, ...]:
    found: list[PayerNote] = []
    for row in _rows(value):
        text = _text(row.get("text"), 1000)
        if text:
            found.append(
                PayerNote(
                    text=text,
                    type=_text(row.get("type"), 80),
                    type_code=_text(row.get("type_code"), 10),
                    where=_text(row.get("where"), 300),
                )
            )
    return tuple(found)[:50]


def _group(value: object) -> EntryGroup | None:
    for group in ENTRY_GROUPS:
        if group == value:
            return group
    return None


def _network(value: object) -> Network | None:
    for network in NETWORKS:
        if network == value:
            return network
    return None


def _entry(row: Mapping[str, Any]) -> Entry | None:
    group, network = _group(row.get("group")), _network(row.get("network"))
    if group is None or network is None:
        return None
    level = _text(row.get("level"), 20).casefold()
    return Entry(
        group=group,
        network=network,
        where=_text(row.get("where"), 300),
        amount=_text(row.get("amount"), 40),
        units=_text(row.get("units"), 20),
        amount_period=_text(row.get("amount_period"), 60),
        amount_period_code=_text(row.get("amount_period_code"), 10),
        total=_text(row.get("total"), 40),
        total_period=_text(row.get("total_period"), 60),
        remaining=_text(row.get("remaining"), 40),
        remaining_period=_text(row.get("remaining_period"), 60),
        remaining_period_code=_text(row.get("remaining_period_code"), 10),
        level=level if level in ("individual", "family") else "",
        level_code=_text(row.get("level_code"), 10),
        begin=_text(row.get("begin"), 10),
        end=_text(row.get("end"), 10),
        place_of_service=_text(row.get("place_of_service"), 80),
        place_of_service_code=_text(row.get("place_of_service_code"), 10),
        quantity=_text(row.get("quantity"), 20),
        quantity_qualifier=_text(row.get("quantity_qualifier"), 60),
        quantity_qualifier_code=_text(row.get("quantity_qualifier_code"), 10),
        authorization_required=_flag(row.get("authorization_required")),
        authorization_unknown=bool(_flag(row.get("authorization_unknown"))),
        insurance_type=_text(row.get("insurance_type"), 80),
        insurance_type_code=_text(row.get("insurance_type_code"), 10).upper(),
        description=_text(row.get("description"), 500),
        status=_text(row.get("status"), 80),
        status_code=_text(row.get("status_code"), 10).upper(),
        notes=_texts(row.get("notes"))[:30],
        contacts=_contacts(row.get("contacts")),
    )


def _benefit(row: Mapping[str, Any]) -> Benefit | None:
    code = _text(row.get("service_type"), 10).upper()
    if not code:
        return None
    return Benefit(
        service_type=code,
        name=_text(row.get("name"), 200),
        status=_text(row.get("status"), 80),
        status_code=_text(row.get("status_code"), 10).upper(),
        entries=tuple(e for e in (_entry(r) for r in _rows(row.get("entries"))) if e)[:400],
        notes=_notes(row.get("notes")),
        contacts=_contacts(row.get("contacts")),
        where=_text(row.get("where"), 300),
    )


def _additional(row: Mapping[str, Any]) -> AdditionalPayer:
    return AdditionalPayer(
        name=_text(row.get("name"), 200),
        payer_id=_text(row.get("payer_id"), 80),
        member_id=_text(row.get("member_id"), 80),
        insurance_type=_text(row.get("insurance_type"), 80),
        insurance_type_code=_text(row.get("insurance_type_code"), 10).upper(),
        third_party_administrator=_text(row.get("third_party_administrator"), 200),
        last_update=_text(row.get("last_update"), 10),
        notes=_texts(row.get("notes"))[:20],
        where=_text(row.get("where"), 300),
    )


def _dates(row: Mapping[str, Any]) -> PlanDates:
    return PlanDates(**{name: _text(row.get(name), 10) for name in PlanDates.__dataclass_fields__})


def _plan(row: Mapping[str, Any]) -> Plan:
    return Plan(
        status=_text(row.get("status"), 80),
        status_code=_text(row.get("status_code"), 10).upper(),
        group_number=_text(row.get("group_number"), 80),
        group_name=_text(row.get("group_name"), 200),
        plan_number=_text(row.get("plan_number"), 80),
        plan_name=_text(row.get("plan_name"), 200),
        insurance_type=_text(row.get("insurance_type"), 80),
        insurance_type_code=_text(row.get("insurance_type_code"), 10).upper(),
        dates=_dates(_map(row.get("dates"))),
        additional_payers=tuple(_additional(r) for r in _rows(row.get("additional_payers")))[:20],
        benefits=tuple(b for b in (_benefit(r) for r in _rows(row.get("benefits"))) if b)[:200],
        contacts=_contacts(row.get("contacts")),
        notes=_notes(row.get("notes")),
        where=_text(row.get("where"), 300),
    )


def _person(row: Mapping[str, Any]) -> PersonAnswer:
    return PersonAnswer(
        first_name=_text(row.get("first_name"), 80),
        middle_name=_text(row.get("middle_name"), 80),
        last_name=_text(row.get("last_name"), 80),
        member_id=_text(row.get("member_id"), 80),
        gender=_text(row.get("gender"), 20),
        birth_date=_text(row.get("birth_date"), 10),
        relationship=_text(row.get("relationship"), 80),
        relationship_code=_text(row.get("relationship_code"), 10),
        update_your_records=bool(_flag(row.get("update_your_records"))),
        where=_text(row.get("where"), 300),
    )


def document_of(data: Mapping[str, Any] | None) -> CoverageDocument | None:
    """The document from its neutral mapping; None when there is none."""
    if not data:
        return None
    payer = _map(data.get("payer"))
    supplemental = _map(data.get("supplemental"))
    flags = _map(supplemental.get("flags"))
    return CoverageDocument(
        reference=_text(data.get("reference"), 80),
        status_code=_text(data.get("status_code"), 10),
        as_of=_text(data.get("as_of"), 10),
        expires=_text(data.get("expires"), 40),
        eta=_text(data.get("eta"), 40),
        requested_service_types=tuple(
            (_text(r.get("code"), 10), _text(r.get("name"), 120))
            for r in _rows(data.get("requested_service_types"))
        )[:20],
        payer=PayerAnswer(
            name=_text(payer.get("name"), 200),
            payer_id=_text(payer.get("payer_id"), 80),
            response_name=_text(payer.get("response_name"), 200),
            response_payer_id=_text(payer.get("response_payer_id"), 80),
            third_party_administrator=_text(payer.get("third_party_administrator"), 200),
            where=_text(payer.get("where"), 300),
        ),
        subscriber=_person(_map(data.get("subscriber"))),
        patient=_person(_map(data.get("patient"))),
        supplemental=Supplemental(
            eligible_for_cob=_flag(supplemental.get("eligible_for_cob")),
            out_of_area=_flag(supplemental.get("out_of_area")),
            care_summary_reason=_text(supplemental.get("care_summary_reason"), 200),
            flags=tuple((str(k)[:60], bool(v)) for k, v in flags.items() if isinstance(v, bool))[
                :30
            ],
            where=_text(supplemental.get("where"), 300),
        ),
        plans=tuple(_plan(r) for r in _rows(data.get("plans")))[:20],
    )


# ---- writing it back (sealed with the check) ---------------------------------------------


def _drop_empty(data: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if v not in ("", None, [], {})}


def _contact_json(contact: Contact) -> dict[str, Any]:
    return _drop_empty(
        {
            "type": contact.type,
            "type_code": contact.type_code,
            "category": contact.category,
            "name": contact.name,
            "phones": list(contact.phones),
            "urls": list(contact.urls),
            "where": contact.where,
        }
    )


def _note_json(note: PayerNote) -> dict[str, Any]:
    return _drop_empty(
        {"text": note.text, "type": note.type, "type_code": note.type_code, "where": note.where}
    )


def entry_json(entry: Entry) -> dict[str, Any]:
    data: dict[str, Any] = {
        name: getattr(entry, name)
        for name in Entry.__dataclass_fields__
        if name not in ("notes", "contacts")
    }
    data["notes"] = list(entry.notes)
    data["contacts"] = [_contact_json(c) for c in entry.contacts]
    if not entry.authorization_unknown:
        data.pop("authorization_unknown")
    return _drop_empty(data)


def _benefit_json(benefit: Benefit) -> dict[str, Any]:
    return _drop_empty(
        {
            "service_type": benefit.service_type,
            "name": benefit.name,
            "status": benefit.status,
            "status_code": benefit.status_code,
            "entries": [entry_json(e) for e in benefit.entries],
            "notes": [_note_json(n) for n in benefit.notes],
            "contacts": [_contact_json(c) for c in benefit.contacts],
            "where": benefit.where,
        }
    )


def _plan_json(plan: Plan) -> dict[str, Any]:
    return _drop_empty(
        {
            "status": plan.status,
            "status_code": plan.status_code,
            "group_number": plan.group_number,
            "group_name": plan.group_name,
            "plan_number": plan.plan_number,
            "plan_name": plan.plan_name,
            "insurance_type": plan.insurance_type,
            "insurance_type_code": plan.insurance_type_code,
            "dates": _drop_empty(
                {n: getattr(plan.dates, n) for n in PlanDates.__dataclass_fields__}
            ),
            "additional_payers": [
                _drop_empty(
                    {
                        n: (list(getattr(p, n)) if n == "notes" else getattr(p, n))
                        for n in AdditionalPayer.__dataclass_fields__
                    }
                )
                for p in plan.additional_payers
            ],
            "benefits": [_benefit_json(b) for b in plan.benefits],
            "contacts": [_contact_json(c) for c in plan.contacts],
            "notes": [_note_json(n) for n in plan.notes],
            "where": plan.where,
        }
    )


def _person_json(person: PersonAnswer) -> dict[str, Any]:
    return _drop_empty({n: getattr(person, n) for n in PersonAnswer.__dataclass_fields__})


def document_json(document: CoverageDocument) -> dict[str, Any]:
    return _drop_empty(
        {
            "reference": document.reference,
            "status_code": document.status_code,
            "as_of": document.as_of,
            "expires": document.expires,
            "eta": document.eta,
            "requested_service_types": [
                {"code": code, "name": name} for code, name in document.requested_service_types
            ],
            "payer": _drop_empty(
                {n: getattr(document.payer, n) for n in PayerAnswer.__dataclass_fields__}
            ),
            "subscriber": _person_json(document.subscriber),
            "patient": _person_json(document.patient),
            "supplemental": _drop_empty(
                {
                    "eligible_for_cob": document.supplemental.eligible_for_cob,
                    "out_of_area": document.supplemental.out_of_area,
                    "care_summary_reason": document.supplemental.care_summary_reason,
                    "flags": dict(document.supplemental.flags),
                    "where": document.supplemental.where,
                }
            ),
            "plans": [_plan_json(p) for p in document.plans],
        }
    )
