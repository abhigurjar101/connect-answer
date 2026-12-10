"""HCPCS Level II codes from CMS's public list, and how many months an item is rented.

CMS publishes the HCPCS Level II codes every quarter, each with a long and a short
description and a pricing indicator. The load (`infrastructure/hcpcs_download.py`) keeps
the codes in force on the file's effective date; Intake and billing read them by code.

Rental months come from the Medicare DMEPOS payment category of the item, in this order:

1. The client's own fee schedule, when its rental lines for the code say the last month
   they price (`fee_months`).
2. The HCPCS file's pricing indicator for the code, when the file is loaded.
3. A short hand-written table of common codes (`FALLBACK_CATEGORY`), only when the file
   is not loaded or does not hold the code.

Otherwise no months are set: a person decides.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Literal

CODE = re.compile(r"^[A-Z][0-9]{4}$")
"""A Level II code: a letter and four digits. Modifiers (two characters) are not kept."""

MAX_SHORT = 28
MAX_LONG = 2000


@dataclass(frozen=True, slots=True)
class HcpcsCode:
    """One code as CMS describes it. Business reference text, no patient data."""

    code: str
    short_description: str
    long_description: str = ""
    pricing_indicator: str = ""
    """CMS's two-digit pricing indicator, such as 36 (capped rental). Empty: not given."""
    added_on: date | None = None
    effective_on: date | None = None
    """When the code's latest action took effect."""
    terminated_on: date | None = None
    """The last day the code may be used. None: in force."""

    def in_force(self, day: date) -> bool:
        return self.terminated_on is None or self.terminated_on >= day


def plain_name(code: HcpcsCode | None) -> str:
    """The short description as a name to show, such as "Cont airway pressure device".
    Only the first letter is raised; CMS's own words are kept."""
    if code is None:
        return ""
    text = " ".join(code.short_description.split())
    return text[:1].upper() + text[1:]


# ---- rental months by payment category ----------------------------------------------

RentalKind = Literal["capped", "oxygen", "no_cap", "purchase", "unknown"]
RuleSource = Literal["fee_schedule", "hcpcs_file", "fallback", "none"]

CAPPED_RENTAL_MONTHS = 13
"""Capped rental items: Medicare pays at most 13 continuous rental months, then the
patient owns the item (42 CFR 414.229)."""
OXYGEN_RENTAL_MONTHS = 36
"""Oxygen and oxygen equipment: a 36-month rental period, after which the supplier keeps
furnishing the equipment for up to 24 more months without rental payment (42 CFR
414.226)."""

PRICING_CATEGORY: dict[str, RentalKind] = {
    # The Medicare DMEPOS payment categories, by the HCPCS file's pricing indicator.
    # Social Security Act section 1834(a) and 42 CFR 414 subpart D.
    "31": "no_cap",  # Frequent and substantial servicing (414.222): rented while needed.
    "32": "purchase",  # Inexpensive or routinely purchased (414.220).
    "33": "oxygen",  # Oxygen and oxygen equipment (414.226): 36 months.
    "34": "purchase",  # Supplies used with DME.
    "35": "purchase",  # Surgical dressings.
    "36": "capped",  # Capped rental (414.229): 13 months.
    "37": "purchase",  # Ostomy, tracheostomy and urological supplies.
    "38": "purchase",  # Orthotics, prosthetics, prosthetic devices (414.228).
    "39": "purchase",  # Parenteral and enteral nutrition.
    "40": "purchase",  # Parenteral and enteral nutrition equipment and supplies.
    "45": "purchase",  # Customized DME (414.224).
}

MONTHS_OF: dict[RentalKind, int | None] = {
    "capped": CAPPED_RENTAL_MONTHS,
    "oxygen": OXYGEN_RENTAL_MONTHS,
    "no_cap": None,
    "purchase": None,
    "unknown": None,
}

FALLBACK_CATEGORY: dict[str, RentalKind] = {
    # Used only when the HCPCS file is not loaded or does not hold the code. Checked
    # against the October 2026 HCPCS file's pricing indicators where noted; the rest
    # should be checked by a person (see build.md).
    # Oxygen (indicator 33 in the file: E0431 to E0444, E1390, E1391, E1392, K0738).
    "E0424": "oxygen",
    "E0431": "oxygen",
    "E0433": "oxygen",
    "E0434": "oxygen",
    "E0439": "oxygen",
    "E0441": "oxygen",
    "E0442": "oxygen",
    "E0443": "oxygen",
    "E0444": "oxygen",
    "E1390": "oxygen",
    "E1391": "oxygen",
    "E1392": "oxygen",
    "K0738": "oxygen",
    # Capped rental (indicator 36 in the file).
    "E0470": "capped",
    "E0471": "capped",
    "E0601": "capped",
    "E0250": "capped",
    "E0260": "capped",
    "E0570": "capped",
    "K0001": "capped",
    "K0823": "capped",
    # Frequent and substantial servicing (indicator 31 in the file).
    "E0465": "no_cap",
    "E0466": "no_cap",
    # Inexpensive or routinely purchased (indicator 32 in the file).
    "E0143": "purchase",
    "E0562": "purchase",
}
FALLBACK_PURCHASE_PREFIXES = ("A",)
"""Codes starting with A are supplies: purchased, no rental months."""


@dataclass(frozen=True, slots=True)
class RentalRule:
    kind: RentalKind
    months: int | None
    """The most rental months; None for no cap, a purchase or not known."""
    source: RuleSource


SOURCE_WORDS: dict[RuleSource, str] = {
    "fee_schedule": "Rental months from your fee schedule",
    "hcpcs_file": "Rental months from the HCPCS file",
    "fallback": "Rental months from a fallback table",
    "none": "Rental months not known: a person decides",
}


def category_of(code: str, indicator: str) -> tuple[RentalKind, RuleSource]:
    """The payment category: from the file's pricing indicator, else the fallback table."""
    found = PRICING_CATEGORY.get(indicator.strip())
    if found is not None:
        return found, "hcpcs_file"
    if indicator.strip():
        # The file names the code with another indicator: no automatic months.
        return "unknown", "hcpcs_file"
    key = code.strip().upper()
    fallback = FALLBACK_CATEGORY.get(key)
    if fallback is not None:
        return fallback, "fallback"
    if key.startswith(FALLBACK_PURCHASE_PREFIXES):
        return "purchase", "fallback"
    return "unknown", "none"


def rental_rule(code: str, indicator: str = "", fee_months: int | None = None) -> RentalRule:
    """How many months this item is rented. The client's fee schedule wins, then the file,
    then the fallback table."""
    kind, source = category_of(code, indicator)
    if fee_months is not None and fee_months > 0:
        return RentalRule("oxygen" if kind == "oxygen" else "capped", fee_months, "fee_schedule")
    return RentalRule(kind, MONTHS_OF[kind], source)


def rules_for(
    codes: Mapping[str, HcpcsCode], wanted: list[str], fee_months: Mapping[str, int] | None = None
) -> dict[str, RentalRule]:
    """The rule of each wanted code, with the loaded codes and the fee schedule's months."""
    fees = fee_months or {}
    return {
        code: rental_rule(
            code,
            codes[code].pricing_indicator if code in codes else "",
            fees.get(code),
        )
        for code in wanted
    }
