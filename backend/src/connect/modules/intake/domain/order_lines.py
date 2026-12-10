"""What the order's item table shows beside each HCPCS code, and the Same or Similar
banner shown when an order is made.

A description (owner decision P30, 1 December 2026) comes from the client's catalogue
item the line is matched to; without one, the words written next to the code on the fax;
without those, CMS's short description of the code from the HCPCS file (`reference`).
A line with none of them says so.

Rental months follow the item's Medicare payment category (`reference.domain.hcpcs`): the
client's fee schedule's last rental month when it says one, else the HCPCS file's pricing
indicator, else a fallback table. A capped rental (such as a CPAP device) runs for the
length of need, at most 13 months; oxygen equipment at most 36 months; an item rented with
no cap (frequent and substantial servicing) for the length of need; an inexpensive or
routinely purchased item or a supply is a purchase with no rental months. A lifetime need
is the cap. Without a length of need, or for a category the file does not name, the months
are not known and a person decides.

The Same or Similar banner says which way the check will go, as the engine takes it
(`application/browser_sns.py`): a Medicare member's state picks the contractor portal
(Noridian or myCGS); any other payer goes to a person, who calls the payer.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from connect.modules.intake.domain.case import ReadValue
from connect.modules.intake.domain.catalogue import LineMatch
from connect.modules.intake.domain.fields import LIFETIME_MONTHS, normalise
from connect.modules.intake.domain.medicare_jurisdiction import (
    CONTRACTOR_LABEL,
    contractor_of,
)
from connect.modules.intake.domain.rules import FeeLine, fee_line
from connect.modules.reference.domain.hcpcs import (
    CAPPED_RENTAL_MONTHS,
    SOURCE_WORDS,
    HcpcsCode,
    RentalRule,
    plain_name,
    rental_rule,
)

RENTAL_CODE = "RENT"
"""The `price_type` list's code for a rental."""
CAPPED = RentalRule("capped", CAPPED_RENTAL_MONTHS, "fallback")
"""The rule used when none is given: a capped rental of at most 13 months."""

DescriptionSource = Literal["catalogue", "fax", "hcpcs", "none"]


@dataclass(frozen=True, slots=True)
class LineDetail:
    hcpcs: str
    description: str
    source: DescriptionSource
    rental_months: int | None
    """For a rental: how many months, when known. None for a purchase or not known."""
    rental_words: str
    """"Rental (13 mo)", "Rental (months not known)", or empty when not a rental."""
    long_description: str = ""
    """CMS's long description of the code, when the HCPCS file is loaded."""
    rental_source: str = ""
    """Where the rental months come from: `fee_schedule`, `hcpcs_file`, `fallback` or
    `none`. Empty when not a rental."""
    rental_source_words: str = ""


_BOX = re.compile(r"\[\s*[xX✓]?\s*\]|☐|☑|☒")


def fax_words(hcpcs: str, values: Sequence[ReadValue]) -> str:
    """The words written next to an HCPCS code on the fax, such as "Full face mask" for
    "[X] A7030 Full face mask". Empty when the fax gives none."""
    for value in values:
        if value.name != "hcpcs_codes" or normalise("code", value.value) != hcpcs:
            continue
        quote = _BOX.sub(" ", value.quote)
        at = quote.upper().find(hcpcs)
        if at < 0:
            continue
        after = quote[at + len(hcpcs) :]
        # Up to the next code or box on the same line.
        after = re.split(r"\b[A-Z]\d{4}\b", after)[0]
        text = " ".join(after.strip(" -:,;.").split())
        if text and any(ch.isalpha() for ch in text):
            return text[:80]
    return ""


def describe(
    hcpcs: str,
    match: LineMatch | None,
    values: Sequence[ReadValue],
    cms: HcpcsCode | None = None,
) -> tuple[str, DescriptionSource]:
    """The item's name: the catalogue item, else the words on the fax, else CMS's short
    description of the code."""
    if match is not None and match.item is not None and match.item.name.strip():
        return match.item.name.strip(), "catalogue"
    written = fax_words(hcpcs, values)
    if written:
        return written, "fax"
    named = plain_name(cms)
    if named:
        return named, "hcpcs"
    return "", "none"


def fee_months(hcpcs: str, payer_id: str, on: str, lines: Sequence[FeeLine]) -> int | None:
    """The last rental month the client's fee schedule prices for this item, when its
    line in force is a rental and says one."""
    line = fee_line(hcpcs, payer_id, on, lines)
    if line is None or line.price_type != RENTAL_CODE or not line.rental_months:
        return None
    return line.rental_months


def rule_for(
    hcpcs: str, cms: HcpcsCode | None = None, months_on_schedule: int | None = None
) -> RentalRule:
    """The item's rental rule: the fee schedule's months, else the HCPCS file's pricing
    indicator, else the fallback table."""
    return rental_rule(hcpcs, cms.pricing_indicator if cms else "", months_on_schedule)


def rental_months(
    price_type: str, length_of_need: int | None, rule: RentalRule = CAPPED
) -> int | None:
    """How many months the item is rented: the length of need, at most the rule's months
    (a lifetime need is the cap). None for a purchase, an item the rule does not know, no
    length of need, or a lifetime need with no cap."""
    if price_type != RENTAL_CODE or rule.kind in ("purchase", "unknown"):
        return None
    if length_of_need is None or length_of_need <= 0:
        return None
    lifetime = str(length_of_need) == LIFETIME_MONTHS
    if rule.months is None:
        return None if lifetime else length_of_need
    return rule.months if lifetime else min(length_of_need, rule.months)


def rental_words(price_type: str, months: int | None, rule: RentalRule = CAPPED) -> str:
    if price_type != RENTAL_CODE:
        return ""
    if rule.kind == "purchase":
        return "Purchase item: no rental months"
    if rule.kind == "unknown":
        return "Rental (months not known: a person decides)"
    if rule.kind == "no_cap":
        return f"Rental ({months} mo, no cap)" if months else "Rental (no cap, while needed)"
    return f"Rental ({months} mo)" if months else "Rental (months not known)"


def line_detail(
    hcpcs: str,
    price_type: str,
    length_of_need: int | None,
    match: LineMatch | None,
    values: Sequence[ReadValue],
    cms: HcpcsCode | None = None,
    months_on_schedule: int | None = None,
) -> LineDetail:
    text, source = describe(hcpcs, match, values, cms)
    rule = rule_for(hcpcs, cms, months_on_schedule)
    months = rental_months(price_type, length_of_need, rule)
    renting = price_type == RENTAL_CODE
    return LineDetail(
        hcpcs,
        text,
        source,
        months,
        rental_words(price_type, months, rule),
        long_description=cms.long_description if cms else "",
        rental_source=rule.source if renting else "",
        rental_source_words=SOURCE_WORDS[rule.source] if renting else "",
    )


def is_rental(price_type: str, rule: RentalRule) -> bool:
    """Whether the item is billed month by month: a rental whose category is not a
    purchase."""
    return price_type == RENTAL_CODE and rule.kind != "purchase"


RouteKind = Literal["none", "off", "portal", "state_needed", "call", "payer_unknown", "done"]


@dataclass(frozen=True, slots=True)
class SameSimilarRoute:
    kind: RouteKind
    words: str
    """The banner, or empty when no banner is shown."""


def same_similar_route(
    *,
    new_setup: bool,
    runs: bool,
    payer_known: bool,
    medicare: bool,
    state: str,
    checked: str = "",
) -> SameSimilarRoute:
    """Which way the Same or Similar check goes for this order, as the engine takes it."""
    if not new_setup:
        return SameSimilarRoute("none", "")
    head = "Same or Similar check required (new setup)."
    if not runs:
        return SameSimilarRoute("off", f"{head} Your Intake settings skip this check.")
    if checked:
        return SameSimilarRoute("done", f"{head} Checked: {checked}")
    if not payer_known:
        return SameSimilarRoute(
            "payer_unknown", f"{head} The payer is not known yet; the route is chosen then."
        )
    if not medicare:
        return SameSimilarRoute(
            "call", f"{head} Not a Medicare payer: Same or Similar pending, a person calls."
        )
    contractor = contractor_of(state.strip().upper())
    if contractor is None:
        return SameSimilarRoute(
            "state_needed",
            f"{head} Medicare: add the patient's state to choose Noridian or myCGS.",
        )
    return SameSimilarRoute(
        "portal", f"{head} Medicare: {CONTRACTOR_LABEL[contractor]} portal check queued."
    )
