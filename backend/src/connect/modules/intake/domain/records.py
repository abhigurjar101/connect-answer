"""The fuller patient, insurance and order records a person can edit, and the rules a save
must pass. The fields and the rules follow the existing Connect Answer's screens."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields
from datetime import date
from typing import Any, cast

from connect.modules.contacts.domain.people import Address as Address
from connect.modules.intake.domain.fields import normalise
from connect.modules.intake.domain.handover import HandoverRecord, handover_from
from connect.modules.intake.domain.lists import ListDef, allows
from connect.platform.common.errors import ValidationError

EARLIEST_BIRTH_YEAR = 1911
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
STAND_ALONE_INSURANCE = frozenset({"SP", "W"})


@dataclass(frozen=True, slots=True)
class Contact:
    """Someone to reach for the patient: an emergency contact or a responsible party."""

    kind: str = ""
    relationship: str = ""
    first_name: str = ""
    last_name: str = ""
    mobile: str = ""
    phone: str = ""
    email: str = ""
    notes: str = ""
    active: bool = True


@dataclass(frozen=True, slots=True)
class Insurance:
    kind: str = "P"
    """Primary, secondary, tertiary, worker's comp or self pay."""
    policy_number: str = ""
    payer_id: str = ""
    payer_name: str = ""
    relationship: str = "S"
    starts: str = ""
    ends: str = ""
    group_number: str = ""
    plan_type: str = ""
    plan_number: str = ""
    insured_first_name: str = ""
    insured_last_name: str = ""
    insured_dob: str = ""
    insured_gender: str = ""
    eligibility_status: str = "NV"
    eligibility_method: str = ""
    covered_percent: float | None = None
    deductible_cents: int | None = None
    deductible_met_cents: int | None = None
    copay_cents: int | None = None
    out_of_pocket_cents: int | None = None
    out_of_pocket_met_cents: int | None = None
    plan_network: str = ""
    notes: str = ""

    def active_on(self, day: date) -> bool:
        """Inactive when it has not started yet or has ended, as the existing product does."""
        today = day.isoformat()
        return not (self.starts and self.starts > today) and not (self.ends and self.ends < today)

    @property
    def patient_percent(self) -> float | None:
        return None if self.covered_percent is None else round(100 - self.covered_percent, 2)


@dataclass(frozen=True, slots=True)
class OrderExtras:
    """What an order carries besides its items: the fields of the existing order screens."""

    order_type: str = ""
    sub_order_type: str = ""
    priority: str = ""
    referral_source: str = ""
    legacy_id: str = ""
    setup_date: str = ""
    date_needed: str = ""
    delivery_type: str = ""
    fulfilment_method: str = ""
    place_of_service: str = ""
    length_of_need: int | None = None
    """Months, 1 to 98. 99 means lifetime."""
    rendering_provider_name: str = ""
    rendering_provider_npi: str = ""
    facility_name: str = ""
    physician_phone: str = ""
    physician_fax: str = ""
    delivery_address: Address = field(default_factory=Address)
    doctor_id: str = ""
    """The ordering doctor's entry in the client's doctor directory, when chosen from it."""
    facility_id: str = ""
    """The facility's entry in the client's facility directory, when chosen from it."""
    facility_npi: str = ""
    scheduling_instructions: str = ""
    delivery_instructions: str = ""
    pending_information: tuple[str, ...] = ()
    service_rejection: str = ""
    referral_rejection: str = ""
    type_reason: str = ""
    """Why the order is of its type, in one sentence."""
    type_by: str = ""
    """`intake` when Intake decided the type, `person` when a person set it. Intake never
    changes a type a person set."""
    type_kind: str = ""
    """`new_setup`, `resupply`, `replacement` or `recertification` (`domain/order_type.py`).
    Empty on orders made before replacement and recertification (1 December 2026): their
    type is read from `Order.new_setup`, as before."""
    type_review: bool = False
    """True when Intake could not decide the type (signals that conflict or are weak): a
    person decides it at Review. Cleared when a person sets the type."""
    handover: HandoverRecord | None = None
    """What the hand-over did in the client's order system. Set by Intake only; a person's
    save of the order keeps it."""


def _clean_text(value: object, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _date(value: object, what: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    found = normalise("date", text)
    if not found:
        raise ValidationError(f"{what} is not a date")
    return found


def _phone(value: object, what: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    found = normalise("phone", text)
    if not found:
        raise ValidationError(f"{what} needs a 10-digit number")
    return found


def _email(value: object) -> str:
    text = str(value or "").strip()
    if text and ("@" not in text or " " in text or len(text) > 125):
        raise ValidationError("enter a valid email address")
    return text


def _choice(lists: Sequence[ListDef], key: str, value: object, what: str) -> str:
    code = str(value or "").strip()
    if not allows(lists, key, code):
        raise ValidationError(f"choose {what} from the list")
    return code


def _cents(value: object, what: str) -> int | None:
    if value is None or value == "":
        return None
    try:
        cents = int(cast(Any, value))
    except TypeError, ValueError:
        raise ValidationError(f"{what} is not an amount") from None
    if cents < 0:
        raise ValidationError(f"{what} cannot be negative")
    return cents


def clean_address(raw: Mapping[str, object], lists: Sequence[ListDef], what: str) -> Address:
    """An address is all or nothing: once any part is given, type, line 1, city, state and
    ZIP are all needed."""
    address = Address(
        kind=_choice(lists, "address_type", raw.get("kind"), "the address type"),
        line1=_clean_text(raw.get("line1"), 120),
        line2=_clean_text(raw.get("line2"), 120),
        city=_clean_text(raw.get("city"), 45),
        state=_choice(lists, "us_state", str(raw.get("state") or "").upper(), "the state"),
        zip=_clean_text(raw.get("zip"), 10),
        county=_clean_text(raw.get("county"), 55),
        notes=_clean_text(raw.get("notes"), 500),
        active=raw.get("active") is not False,
    )
    if not address.started:
        return Address()
    digits = "".join(character for character in address.zip if character.isdigit())
    if not (address.line1 and address.city and address.state and len(digits) in (5, 9)):
        raise ValidationError(f"{what} needs line 1, city, state and a 5 or 9 digit ZIP code")
    return address


def clean_contact(raw: Mapping[str, object], lists: Sequence[ListDef]) -> Contact:
    contact = Contact(
        kind=_choice(lists, "contact_kind", raw.get("kind"), "the kind of contact"),
        relationship=_choice(
            lists, "contact_relationship", raw.get("relationship"), "the relationship"
        ),
        first_name=_clean_text(raw.get("first_name"), 55),
        last_name=_clean_text(raw.get("last_name"), 55),
        mobile=_phone(raw.get("mobile"), "the contact's mobile"),
        phone=_phone(raw.get("phone"), "the contact's phone"),
        email=_email(raw.get("email")),
        notes=_clean_text(raw.get("notes"), 500),
        active=raw.get("active") is not False,
    )
    if not (contact.kind and contact.relationship and contact.first_name and contact.last_name):
        raise ValidationError("a contact needs its kind, relationship, first and last name")
    if not (contact.mobile or contact.phone or contact.email):
        raise ValidationError("a contact needs a mobile, a phone or an email")
    return contact


def clean_insurance(raw: Mapping[str, object], lists: Sequence[ListDef]) -> Insurance:
    kind = _choice(lists, "insurance_type", raw.get("kind") or "P", "the insurance order")
    relationship = _choice(
        lists, "subscriber_relationship", raw.get("relationship") or "S", "the relationship"
    )
    covered = raw.get("covered_percent")
    percent: float | None = None
    if covered is not None and covered != "":
        try:
            percent = round(float(cast(Any, covered)), 2)
        except TypeError, ValueError:
            raise ValidationError("the covered percent is not a number") from None
        if not 0 <= percent <= 100:
            raise ValidationError("the covered percent must be between 0 and 100")
    insurance = Insurance(
        kind=kind,
        policy_number=_clean_text(raw.get("policy_number"), 45),
        payer_id=_clean_text(raw.get("payer_id"), 40),
        payer_name=_clean_text(raw.get("payer_name"), 200),
        relationship=relationship,
        starts=_date(raw.get("starts"), "the start date"),
        ends=_date(raw.get("ends"), "the end date"),
        group_number=_clean_text(raw.get("group_number"), 45),
        plan_type=_choice(lists, "insurance_plan", raw.get("plan_type"), "the plan type"),
        plan_number=_clean_text(raw.get("plan_number"), 45),
        insured_first_name=_clean_text(raw.get("insured_first_name"), 45),
        insured_last_name=_clean_text(raw.get("insured_last_name"), 45),
        insured_dob=_date(raw.get("insured_dob"), "the insured person's date of birth"),
        insured_gender=_choice(lists, "gender", raw.get("insured_gender"), "the gender"),
        eligibility_status=_choice(
            lists, "eligibility_status", raw.get("eligibility_status") or "NV", "the status"
        ),
        eligibility_method=_choice(
            lists, "eligibility_method", raw.get("eligibility_method"), "the method"
        ),
        covered_percent=percent,
        deductible_cents=_cents(raw.get("deductible_cents"), "the deductible"),
        deductible_met_cents=_cents(raw.get("deductible_met_cents"), "the deductible met"),
        copay_cents=_cents(raw.get("copay_cents"), "the co-payment"),
        out_of_pocket_cents=_cents(raw.get("out_of_pocket_cents"), "the out of pocket amount"),
        out_of_pocket_met_cents=_cents(raw.get("out_of_pocket_met_cents"), "the out of pocket met"),
        plan_network=_choice(lists, "plan_network", raw.get("plan_network"), "the network"),
        notes=_clean_text(raw.get("notes"), 2000),
    )
    if kind != "SP":
        if not insurance.policy_number:
            raise ValidationError("an insurance needs its policy number")
        if not (insurance.payer_id or insurance.payer_name):
            raise ValidationError("an insurance needs its insurance provider")
    if relationship != "S" and not (insurance.insured_first_name and insurance.insured_last_name):
        raise ValidationError(
            "when the patient is not the subscriber, give the insured person's first and last name"
        )
    if insurance.starts and insurance.ends and insurance.ends < insurance.starts:
        raise ValidationError("the insurance end date is before its start date")
    return insurance


def check_insurances(insurances: Sequence[Insurance], today: date) -> None:
    """Secondary needs primary; tertiary needs primary or secondary. Self pay and worker's
    comp stand alone. Only one active policy of each order."""
    active = [policy for policy in insurances if policy.active_on(today)]
    kinds = [policy.kind for policy in active]
    for kind in ("P", "S", "T"):
        if kinds.count(kind) > 1:
            raise ValidationError("only one active insurance of each order is allowed")
    if "S" in kinds and "P" not in kinds:
        raise ValidationError("a secondary insurance needs a primary one")
    if "T" in kinds and not ({"P", "S"} & set(kinds)):
        raise ValidationError("a tertiary insurance needs a primary or secondary one")


def check_patient(
    *,
    first_name: str,
    last_name: str,
    dob: str,
    death_date: str,
    contact_methods: Sequence[str],
    mobile: str,
    phone: str,
    work_phone: str,
    email: str,
    today: date,
) -> None:
    if not first_name or not last_name:
        raise ValidationError("a patient needs a first and a last name")
    if not dob:
        raise ValidationError("a patient needs a date of birth")
    born = date.fromisoformat(dob)
    if born > today or born.year < EARLIEST_BIRTH_YEAR:
        raise ValidationError(
            f"the date of birth cannot be in the future or before {EARLIEST_BIRTH_YEAR}"
        )
    if death_date:
        died = date.fromisoformat(death_date)
        if died < born or died > today:
            raise ValidationError(
                "the date of death cannot be before the date of birth or in the future"
            )
    methods = {method.upper() for method in contact_methods}
    if "TEXT" in methods and not mobile:
        raise ValidationError("a mobile number is needed to reach the patient by text")
    if methods & {"CALL", "PHONE"} and not (mobile or phone or work_phone):
        raise ValidationError("a phone number is needed to reach the patient by call")
    if "EMAIL" in methods and not email:
        raise ValidationError("an email address is needed to reach the patient by email")


def bmi(weight_lbs: float | None, height_ft: int | None, height_in: int | None) -> float | None:
    """Body mass index from pounds, feet and inches. None when any part is missing."""
    inches = (height_ft or 0) * 12 + (height_in or 0)
    if not weight_lbs or inches <= 0:
        return None
    return round(703 * weight_lbs / (inches * inches), 1)


def _directory_id(value: object) -> str:
    """The id of a directory entry, or empty. The caller checks that the entry exists."""
    text = str(value or "").strip()
    if text and not _UUID.fullmatch(text):
        raise ValidationError("choose the doctor or facility from the directory again")
    return text.lower()


def clean_order_extras(raw: Mapping[str, object], lists: Sequence[ListDef]) -> OrderExtras:
    length = raw.get("length_of_need")
    months: int | None = None
    if length is not None and length != "":
        try:
            months = int(cast(Any, length))
        except TypeError, ValueError:
            raise ValidationError("the length of need is a number of months") from None
        if not 1 <= months <= 99:
            raise ValidationError("the length of need is 1 to 98 months, or 99 for lifetime")
    npi = "".join(c for c in str(raw.get("rendering_provider_npi") or "") if c.isdigit())
    if npi and len(npi) != 10:
        raise ValidationError("an NPI has 10 digits")
    facility_npi = "".join(c for c in str(raw.get("facility_npi") or "") if c.isdigit())
    if facility_npi and len(facility_npi) != 10:
        raise ValidationError("an NPI has 10 digits")
    pending = raw.get("pending_information") or ()
    if not isinstance(pending, (list, tuple)):
        raise ValidationError("the information still needed must be a list")
    address = raw.get("delivery_address")
    return OrderExtras(
        order_type=_choice(lists, "order_type", raw.get("order_type"), "the order type"),
        sub_order_type=_choice(
            lists, "sub_order_type", raw.get("sub_order_type"), "the sub order type"
        ),
        priority=_choice(lists, "order_priority", raw.get("priority"), "the priority"),
        referral_source=_choice(
            lists, "referral_source", raw.get("referral_source"), "the referral source"
        ),
        legacy_id=_clean_text(raw.get("legacy_id"), 75),
        setup_date=_date(raw.get("setup_date"), "the setup date"),
        date_needed=_date(raw.get("date_needed"), "the date needed"),
        delivery_type=_choice(
            lists, "delivery_type", raw.get("delivery_type"), "the delivery type"
        ),
        fulfilment_method=_choice(
            lists, "fulfilment_method", raw.get("fulfilment_method"), "how it is fulfilled"
        ),
        place_of_service=_choice(
            lists, "place_of_service", raw.get("place_of_service"), "the place of service"
        ),
        length_of_need=months,
        rendering_provider_name=_clean_text(raw.get("rendering_provider_name"), 200),
        rendering_provider_npi=npi,
        facility_name=_clean_text(raw.get("facility_name"), 200),
        facility_npi=facility_npi,
        doctor_id=_directory_id(raw.get("doctor_id")),
        facility_id=_directory_id(raw.get("facility_id")),
        physician_phone=_phone(raw.get("physician_phone"), "the doctor's phone"),
        physician_fax=_phone(raw.get("physician_fax"), "the doctor's fax"),
        delivery_address=clean_address(
            cast(Mapping[str, object], address) if isinstance(address, Mapping) else {},
            lists,
            "the delivery address",
        ),
        scheduling_instructions=str(raw.get("scheduling_instructions") or "").strip()[:4000],
        delivery_instructions=str(raw.get("delivery_instructions") or "").strip()[:4000],
        pending_information=tuple(
            _choice(lists, "pending_information", code, "the information still needed")
            for code in cast(Sequence[object], pending)
        ),
        service_rejection=_choice(
            lists, "service_rejection", raw.get("service_rejection"), "the reason"
        ),
        referral_rejection=_choice(
            lists, "referral_rejection", raw.get("referral_rejection"), "the reason"
        ),
    )


def from_dict[T](kind: type[T], data: Mapping[str, object] | None) -> T:
    """Build a record from stored JSON, ignoring keys it no longer has."""
    known = {field.name for field in fields(cast(Any, kind))}
    values: dict[str, object] = {key: value for key, value in (data or {}).items() if key in known}
    if kind is OrderExtras:
        address = values.get("delivery_address")
        values["delivery_address"] = from_dict(
            Address, cast(Mapping[str, object], address) if isinstance(address, Mapping) else None
        )
        pending = values.get("pending_information") or ()
        values["pending_information"] = tuple(str(code) for code in cast(Sequence[object], pending))
        values["handover"] = handover_from(values.get("handover"))
    return kind(**cast(Any, values))


def _number(value: object, what: str, low: float, high: float) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(cast(Any, value))
    except TypeError, ValueError:
        raise ValidationError(f"{what} is not a number") from None
    if not low <= number <= high:
        raise ValidationError(f"{what} must be between {low:g} and {high:g}")
    return number


def _rows(value: object, what: str) -> Sequence[Mapping[str, object]]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)) or not all(isinstance(row, Mapping) for row in value):
        raise ValidationError(f"{what} must be a list")
    return cast(Sequence[Mapping[str, object]], value)


def clean_patient(
    raw: Mapping[str, object], lists: Sequence[ListDef], today: date
) -> dict[str, object]:
    """A patient as a person saved it, checked against the rules. Returns the cleaned
    fields; the caller puts them on the record."""
    methods_raw = raw.get("contact_methods") or ()
    if not isinstance(methods_raw, (list, tuple)):
        raise ValidationError("the contact methods must be a list")
    methods = tuple(
        _choice(lists, "contact_method", method, "the contact method")
        for method in cast(Sequence[object], methods_raw)
    )
    main = clean_address(
        {
            "kind": raw.get("address_kind") or "P",
            "line1": raw.get("address"),
            "line2": raw.get("address2"),
            "city": raw.get("city"),
            "state": raw.get("state"),
            "zip": raw.get("zip"),
            "county": raw.get("county"),
        },
        lists,
        "the address",
    )
    height_ft = _number(raw.get("height_ft"), "the height in feet", 0, 8)
    height_in = _number(raw.get("height_in"), "the height in inches", 0, 11)
    fields_: dict[str, object] = {
        "first_name": _clean_text(raw.get("first_name"), 45),
        "middle_name": _clean_text(raw.get("middle_name"), 45),
        "last_name": _clean_text(raw.get("last_name"), 45),
        "title": _choice(lists, "title", raw.get("title"), "the title"),
        "suffix": _choice(lists, "suffix", raw.get("suffix"), "the suffix"),
        "dob": _date(raw.get("dob"), "the date of birth"),
        "gender": _choice(lists, "gender", raw.get("gender"), "the gender"),
        "status": _choice(lists, "patient_status", raw.get("status") or "A", "the status"),
        "marital_status": _choice(
            lists, "marital_status", raw.get("marital_status"), "the marital status"
        ),
        "legacy_id": _clean_text(raw.get("legacy_id"), 55),
        "language": _choice(lists, "language", raw.get("language"), "the language"),
        "contact_methods": methods,
        "mobile": _phone(raw.get("mobile"), "the mobile"),
        "phone": _phone(raw.get("phone"), "the home phone"),
        "work_phone": _phone(raw.get("work_phone"), "the work phone"),
        "email": _email(raw.get("email")),
        "do_not_disturb": raw.get("do_not_disturb") is True,
        "death_date": _date(raw.get("death_date"), "the date of death"),
        "race": _choice(lists, "race", raw.get("race"), "the race"),
        "ethnicity": _clean_text(raw.get("ethnicity"), 80),
        "weight_lbs": _number(raw.get("weight_lbs"), "the weight", 1, 1500),
        "height_ft": None if height_ft is None else int(height_ft),
        "height_in": None if height_in is None else int(height_in),
        "custom": _clean_text(raw.get("custom"), 250),
        "address": main.line1,
        "address2": main.line2,
        "city": main.city,
        "state": main.state,
        "zip": main.zip,
        "county": main.county,
        "time_zone": _choice(lists, "time_zone", raw.get("time_zone"), "the time zone"),
        "addresses": tuple(
            address
            for row in _rows(raw.get("addresses"), "the addresses")
            if (address := clean_address(row, lists, "each address")).started
        ),
        "contacts": tuple(
            clean_contact(row, lists) for row in _rows(raw.get("contacts"), "the contacts")
        ),
        "insurances": tuple(
            clean_insurance(row, lists) for row in _rows(raw.get("insurances"), "the insurances")
        ),
    }
    if not fields_["gender"]:
        raise ValidationError("choose the gender")
    check_patient(
        first_name=cast(str, fields_["first_name"]),
        last_name=cast(str, fields_["last_name"]),
        dob=cast(str, fields_["dob"]),
        death_date=cast(str, fields_["death_date"]),
        contact_methods=methods,
        mobile=cast(str, fields_["mobile"]),
        phone=cast(str, fields_["phone"]),
        work_phone=cast(str, fields_["work_phone"]),
        email=cast(str, fields_["email"]),
        today=today,
    )
    insurances = cast(tuple[Insurance, ...], fields_["insurances"])
    check_insurances(insurances, today)
    primary = next(
        (policy for policy in insurances if policy.kind == "P" and policy.active_on(today)), None
    )
    if primary is not None:
        fields_["member_id"] = primary.policy_number
        fields_["payer_name"] = primary.payer_name
        fields_["group_number"] = primary.group_number
    return fields_
