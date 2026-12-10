"""Shared scope keys and the patient facts behind them (GF1, Phase 1).

A rule kind lists its own scope keys, the most telling first. Any kind may also opt into
the shared keys below by appending them after its own (`with_shared`). They are always
last, so a set that names none of them ranks exactly as it did before: specificity counts
keys first, then the kind's order, and every new key sits after the old ones.

The shared keys:

- `payer_class`: the class of the order's payer (a code of coverage's `payer_class` list,
  which the organization maintains: medicare, medicare_replacement, medicaid,
  medicaid_replacement, commercial, other to start with). A plan's class wins over its
  payer's.
- `patient_state`: the two-letter state of the patient's home address.
- `patient_county`: the county of the patient's home address, as written, case and a
  trailing "County" or "Parish" set aside.
- `delivery_type`: how the order reaches the patient (courier, shipment, pickup, other),
  when the order has a delivery.

How a set with a shared key fits (`shared_fit`): every shared key it names must have the
lookup's value. A value the lookup does not know is never read as a match: the set "does
not fit yet" (`unknown`), and the caller decides what that means. Qualification and custom
checks ask a person ("needs review"), never pass; the generic lookup (`rules.resolve`)
simply does not choose it.

The patient facts (`SharedFacts`) are worked out when a rule runs and never stored: the
age in whole years on the service date, the home state, county and ZIP, and the delivery
type. They are kept in memory for the rule only; a result names the fact, never its value.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Literal

from connect.platform.common.errors import ValidationError

PAYER_CLASS = "payer_class"
PATIENT_STATE = "patient_state"
PATIENT_COUNTY = "patient_county"
DELIVERY_TYPE = "delivery_type"

SHARED_SCOPE_KEYS: tuple[str, ...] = (PAYER_CLASS, PATIENT_STATE, PATIENT_COUNTY, DELIVERY_TYPE)
"""The shared keys, in the order they are appended to a kind's own keys."""

SHARED_LABEL: dict[str, str] = {
    PAYER_CLASS: "Payer class",
    PATIENT_STATE: "Patient's home state",
    PATIENT_COUNTY: "Patient's home county",
    DELIVERY_TYPE: "Delivery type",
}

DELIVERY_TYPES: tuple[str, ...] = ("courier", "shipment", "pickup", "other")
"""The delivery methods an order may have (`orders`' `DeliveryMethod`)."""

_CODE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_STATE = re.compile(r"^[A-Z]{2}$")
_COUNTY_WORDS = (" county", " parish", " borough")

Fit = Literal["fits", "no", "unknown"]


def with_shared(own: tuple[str, ...]) -> tuple[str, ...]:
    """A kind's own scope keys with the shared ones appended last."""
    return (*own, *(key for key in SHARED_SCOPE_KEYS if key not in own))


def class_code(value: str) -> str:
    """A payer class as it is matched: lower case, spaces and dashes as `_`."""
    return re.sub(r"[\s\-]+", "_", value.strip().lower())


def county_key(value: str) -> str:
    """A county as it is matched: lower case, single spaces, a trailing "County",
    "Parish" or "Borough" left out ("Harris County" and "harris" are the same)."""
    text = " ".join(value.casefold().split())
    for word in _COUNTY_WORDS:
        if text.endswith(word):
            text = text[: -len(word)].strip()
    return text


def zip5(value: str) -> str:
    """The first five digits of a ZIP code, or empty."""
    digits = "".join(character for character in value if character.isdigit())
    return digits[:5] if len(digits) >= 5 else ""


def normal_shared(key: str, value: str) -> str:
    """A shared key's value as it is matched. Never refuses: a value that cannot be read
    becomes empty (not known)."""
    text = " ".join(value.split())
    if not text:
        return ""
    if key == PAYER_CLASS:
        code = class_code(text)
        return code if _CODE.match(code) else ""
    if key == PATIENT_STATE:
        upper = text.upper()
        return upper if _STATE.match(upper) else ""
    if key == PATIENT_COUNTY:
        return county_key(text)[:80]
    if key == DELIVERY_TYPE:
        lower = text.lower()
        return lower if lower in DELIVERY_TYPES else ""
    return text


def clean_shared(key: str, value: str) -> str:
    """A shared key's value as a rule set names it: refused when it cannot be read."""
    text = " ".join(value.split())
    if not text:
        return ""
    found = normal_shared(key, text)
    if found:
        return found
    if key == PAYER_CLASS:
        raise ValidationError(
            "a payer class is a code of your payer class list: lowercase letters, digits"
            " and _, such as medicare_replacement"
        )
    if key == PATIENT_STATE:
        raise ValidationError("a state is two letters, like TX")
    if key == DELIVERY_TYPE:
        raise ValidationError(f"a delivery type is one of {', '.join(DELIVERY_TYPES)}")
    raise ValidationError(f"{SHARED_LABEL.get(key, key)} cannot be read")


def shared_fit(scope: Mapping[str, str], known: Mapping[str, str]) -> Fit:
    """Whether a set's shared keys fit what is known of the order. `no` when a key has
    another value; otherwise `unknown` when a key's value is not known; otherwise `fits`
    (a set naming no shared key always fits)."""
    unknown = False
    for key in SHARED_SCOPE_KEYS:
        wanted = scope.get(key, "")
        if not wanted:
            continue
        have = normal_shared(key, known.get(key, ""))
        if not have:
            unknown = True
        elif have != normal_shared(key, wanted):
            return "no"
    return "unknown" if unknown else "fits"


def unknown_keys(scope: Mapping[str, str], known: Mapping[str, str]) -> tuple[str, ...]:
    """The shared keys a set names whose value is not known for the order."""
    return tuple(
        key
        for key in SHARED_SCOPE_KEYS
        if scope.get(key) and not normal_shared(key, known.get(key, ""))
    )


def age_on(dob: date, day: date) -> int:
    """Whole years from the date of birth to the day (the birthday counts on the day)."""
    years = day.year - dob.year
    if (day.month, day.day) < (dob.month, dob.day):
        years -= 1
    return years


def service_day(
    *, delivered: date | None = None, needed: date | None = None, ordered: date | None = None
) -> date | None:
    """The order's service date: the day it was delivered, else the day it is needed (the
    planned date of service), else the order date. None when none is known; a caller may
    then use today, and says so."""
    return delivered or needed or ordered


def _day(value: object) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return date.fromisoformat(value.strip()[:10])
        except ValueError:
            return None
    return None


@dataclass(frozen=True, slots=True)
class SharedFacts:
    """What is known of an order for the shared keys and the patient facts. Worked out when
    a rule runs, kept in memory only. Empty text or None: not known."""

    payer_class: str = ""
    patient_state: str = ""
    patient_county: str = ""
    patient_zip: str = ""
    patient_age_years: int | None = None
    service_date: date | None = None
    delivery_type: str = ""

    def scope(self) -> dict[str, str]:
        """The shared scope keys with a known value, as a lookup names them."""
        found = {
            PAYER_CLASS: self.payer_class,
            PATIENT_STATE: self.patient_state,
            PATIENT_COUNTY: self.patient_county,
            DELIVERY_TYPE: self.delivery_type,
        }
        return {key: value for key, value in found.items() if value}


def shared_facts(
    *,
    payer_class: str = "",
    dob: object = None,
    service_date: object = None,
    state: str = "",
    county: str = "",
    zip_code: str = "",
    delivery_type: str = "",
) -> SharedFacts:
    """The facts, cleaned: the age is worked out on the service date only when both are
    known and the date of birth is not after it."""
    born, day = _day(dob), _day(service_date)
    age = age_on(born, day) if born is not None and day is not None and born <= day else None
    return SharedFacts(
        payer_class=normal_shared(PAYER_CLASS, payer_class),
        patient_state=normal_shared(PATIENT_STATE, state),
        patient_county=normal_shared(PATIENT_COUNTY, county),
        patient_zip=zip5(zip_code),
        patient_age_years=age,
        service_date=day,
        delivery_type=normal_shared(DELIVERY_TYPE, delivery_type),
    )
