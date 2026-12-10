"""The type of a new order, and the reason in one sentence: a new setup, a resupply, a
replacement or a recertification.

Only the client's own orders in Intake and the words on the fax are looked at. Nothing
outside is asked.

- New setup or resupply (since 23 November 2026): an order for a code the patient already
  had within the look-back period is a resupply. An order for supplies alone is a resupply
  when the patient has equipment on file.
- Replacement and recertification (owner decision P28, 1 December 2026): the fax's words
  ("replacement", "stolen", "RA modifier"; "recertification", "continued coverage") and
  the patient's history (the same family of equipment past its reasonable useful lifetime;
  a rental near the end of its first period) are signals. Words and history that agree
  decide the type. Signals that conflict, or a signal on its own that is weak, never pick
  a type: the decision says a person must, and keeps the new setup or resupply the older
  rule gives, so the checks still run.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal, get_args

from connect.modules.intake.domain.lists import Option

OrderKind = Literal["new_setup", "resupply", "replacement", "recertification"]
ORDER_KINDS: tuple[OrderKind, ...] = get_args(OrderKind)

KIND_LABEL: dict[OrderKind, str] = {
    "new_setup": "New setup",
    "resupply": "Resupply",
    "replacement": "Replacement",
    "recertification": "Recertification",
}

# What counts as base equipment, by the first letter of the HCPCS code. A codes are
# supplies; E and K codes are equipment. Other letters count as supplies here. Change this
# one set to change the rule everywhere.
EQUIPMENT_LETTERS: frozenset[str] = frozenset({"E", "K"})

DEFAULT_HISTORY_YEARS = 5

USEFUL_LIFETIME_YEARS = 5
"""Medicare's reasonable useful lifetime for most DME. Equipment on file only from longer
ago may be due a replacement."""

RECERT_FROM_DAYS = 31
"""The first day a rental counts as near the end of its first period: PAP's face-to-face
re-evaluation is due from day 31 to day 91 (L33718)."""

RECERT_SLACK_DAYS = 30
"""Days after the end of the first period that still count, for a late re-evaluation."""

FAMILIES: dict[str, frozenset[str]] = {
    # The equipment codes of the six products Connect Answer drafted rules for
    # (`domain/lcd_seeds.py`). A code in no family is its own family.
    "pap": frozenset({"E0601", "E0470", "E0471"}),
    "oxygen": frozenset(
        {
            "E1390",
            "E1391",
            "E1392",
            "E0424",
            "E0431",
            "E0433",
            "E0434",
            "E0439",
            "E0441",
            "E0442",
            "E0443",
            "E0444",
            "K0738",
        }
    ),
    "manual_wheelchair": frozenset({"K0001", "K0002", "K0003", "K0004", "K0005", "K0006", "K0007"}),
    "nebulizer": frozenset({"E0570", "E0574", "E0575", "E0580", "E0585"}),
    "glucose_monitor": frozenset({"E0607", "E2100", "E2101", "E2102", "E2103"}),
    "hospital_bed": frozenset(
        {
            "E0250",
            "E0251",
            "E0255",
            "E0256",
            "E0260",
            "E0261",
            "E0265",
            "E0266",
            "E0290",
            "E0291",
            "E0292",
            "E0293",
            "E0294",
            "E0295",
            "E0296",
            "E0297",
            "E0301",
            "E0302",
            "E0303",
            "E0304",
        }
    ),
}

FIRST_PERIOD_DAYS: dict[str, int] = {"pap": 91}
"""The first period of a rental after which coverage must be continued, by family. Only
PAP's 91 days (L33718) is written here; other families are found by the fax's words."""

# The words that say an order is a replacement or a recertification. Strong words decide
# with the history; weak words alone only send the order to a person, and only when the
# history fits too ("lost" is also "lost weight").
REPLACEMENT_WORDS: tuple[str, ...] = (
    "replacement",
    "replacing",
    "stolen",
    "theft",
    "police report",
    "fire report",
    "irreparably damaged",
    "damaged beyond repair",
    "beyond repair",
    "reasonable useful lifetime",
    "useful lifetime",
    "ra modifier",
    "modifier ra",
)
_RA_ON_CODE = re.compile(r"(?<![a-z0-9])[a-z]\d{4}\s*-\s*ra(?![a-z0-9])")
"""An HCPCS code written with the RA (replacement) modifier, such as "E0601-RA"."""
REPLACEMENT_WEAK: tuple[str, ...] = ("lost", "damaged", "broken", "replace")
RECERT_WORDS: tuple[str, ...] = (
    "recertification",
    "recertify",
    "recert",
    "cmn recertification",
    "continued coverage",
    "re-evaluation",
    "reevaluation",
    "re evaluation",
)
RECERT_WEAK: tuple[str, ...] = (
    "continued need",
    "continued medical need",
    "compliance download",
    "usage download",
    "compliance report",
    "adherence",
    "compliance",
)


def is_equipment(code: str) -> bool:
    """Whether an HCPCS code is base equipment rather than a supply."""
    return code.strip()[:1].upper() in EQUIPMENT_LETTERS


def family_of(code: str) -> frozenset[str]:
    """Every code of the same product family as this one, itself included."""
    code = code.strip().upper()
    return next((codes for codes in FAMILIES.values() if code in codes), frozenset({code}))


def family_name(code: str) -> str:
    code = code.strip().upper()
    return next((name for name, codes in FAMILIES.items() if code in codes), "")


def is_rental(price_type: str) -> bool:
    """Whether an item's rental or purchase code is a rental (`RENT` in the starting list)."""
    return price_type.strip().upper().startswith("RENT")


@dataclass(frozen=True, slots=True)
class EarlierOrder:
    """One of the patient's earlier orders: its codes, the day it was made and the codes
    on it that were rented."""

    codes: frozenset[str]
    made_on: date
    rentals: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class OrderTypeDecision:
    kind: OrderKind
    reason: str
    needs_person: bool = False
    """True when the signals conflict or are weak: `kind` is then the new setup or resupply
    the older rule gives, and a person decides the type at Review."""


def years_before(day: date, years: int) -> date:
    """The same day `years` years earlier. The 29th of February becomes the 28th."""
    try:
        return day.replace(year=day.year - years)
    except ValueError:
        return day.replace(year=day.year - years, day=28)


def _either(codes: Sequence[str]) -> str:
    if len(codes) <= 1:
        return "".join(codes)
    return f"{', '.join(codes[:-1])} or {codes[-1]}"


def _both(codes: Sequence[str]) -> str:
    if len(codes) <= 1:
        return "".join(codes)
    return f"{', '.join(codes[:-1])} and {codes[-1]}"


def _years(years: int) -> str:
    return "year" if years == 1 else f"{years} years"


def found_words(text: str, terms: Sequence[str]) -> tuple[str, ...]:
    """The terms that are on the page as whole words (a plural "s" allowed), in the order
    given."""
    said = " ".join(re.sub(r"[^a-z0-9-]+", " ", text.casefold()).split())
    return tuple(
        term for term in terms if re.search(rf"(?<![a-z0-9-]){re.escape(term)}s?(?![a-z0-9])", said)
    )


def _quoted(words: Sequence[str]) -> str:
    return _both([f'"{word}"' for word in words])


def _base(
    ordered: Sequence[str], earlier: Sequence[EarlierOrder], *, today: date, years: int
) -> OrderTypeDecision:
    """New setup or resupply, as Intake decided before replacement and recertification."""
    if not ordered:
        return OrderTypeDecision("new_setup", "No HCPCS code on the order yet.")
    equipment = [code for code in ordered if is_equipment(code)]
    if equipment:
        since = years_before(today, years)
        recent = [order for order in earlier if order.made_on >= since]
        missing = [code for code in equipment if not any(code in o.codes for o in recent)]
        if missing:
            return OrderTypeDecision(
                "new_setup",
                f"No {_either(missing)} on file for this patient in the last {_years(years)}.",
            )
        return OrderTypeDecision(
            "resupply",
            f"{_both(equipment)} already on file for this patient in the last "
            f"{_years(years)}, so this is a resupply or replacement.",
        )
    owned = sorted({code for order in earlier for code in order.codes if is_equipment(code)})
    if owned:
        return OrderTypeDecision(
            "resupply", f"Supplies only, and {_both(owned)} is on file for this patient."
        )
    return OrderTypeDecision(
        "new_setup", "Supplies only, and no equipment on file for this patient."
    )


@dataclass(frozen=True, slots=True)
class _History:
    """What the patient's earlier orders say about the equipment on this one."""

    on_file: tuple[str, ...]
    """Codes of the order whose family is on any earlier order."""
    recent: tuple[str, ...]
    """Of those, the ones on an order made within the look-back."""
    past_lifetime: tuple[str, ...]
    """Codes whose family is on file only from orders made the useful lifetime ago or more."""
    first_period: tuple[tuple[str, int, int], ...]
    """(code, days since, first period) for a rental of the family near the end of its first
    period."""


def _history(
    equipment: Sequence[str], earlier: Sequence[EarlierOrder], *, today: date, years: int
) -> _History:
    since = years_before(today, years)
    lifetime = years_before(today, USEFUL_LIFETIME_YEARS)
    on_file: list[str] = []
    recent: list[str] = []
    past: list[str] = []
    period: list[tuple[str, int, int]] = []
    for code in equipment:
        family = family_of(code)
        having = [order for order in earlier if order.codes & family]
        if not having:
            continue
        on_file.append(code)
        if any(order.made_on >= since for order in having):
            recent.append(code)
        if all(order.made_on <= lifetime for order in having):
            past.append(code)
        days = FIRST_PERIOD_DAYS.get(family_name(code))
        if days is None:
            continue
        rented = [
            (today - order.made_on).days
            for order in having
            if order.rentals & family
            and RECERT_FROM_DAYS <= (today - order.made_on).days <= days + RECERT_SLACK_DAYS
        ]
        if rented:
            period.append((code, min(rented), days))
    return _History(tuple(on_file), tuple(recent), tuple(past), tuple(period))


def _person(base: OrderTypeDecision, why: str) -> OrderTypeDecision:
    return OrderTypeDecision(base.kind, f"{why} A person decides the order type.", True)


def decide_order_type(
    codes: Iterable[str],
    earlier: Sequence[EarlierOrder],
    *,
    today: date,
    years: int,
    words: str = "",
    modifiers: Iterable[str] = (),
) -> OrderTypeDecision:
    """The type of a new order.

    With base equipment on it, the order is a new setup when the patient has no earlier
    order with one of those codes made on or after the same day `years` years ago, and a
    resupply when every equipment code is on such an order. With supplies only, it is a
    resupply when the patient has any earlier equipment order, at any time.

    Then the fax's `words` and the items' `modifiers` (RA) and the history of the same
    family of equipment may make it a replacement or a recertification (see the module's
    note). When they conflict or are weak, `needs_person` is set and the type is the one
    above.
    """
    ordered = sorted({code.strip().upper() for code in codes if code.strip()})
    base = _base(ordered, earlier, today=today, years=years)
    if not ordered:
        return base
    replacement = list(found_words(words, REPLACEMENT_WORDS))
    with_ra = any(m.strip().upper() == "RA" for m in modifiers) or _RA_ON_CODE.search(
        words.casefold()
    )
    if with_ra and "ra modifier" not in replacement:
        replacement.append("RA modifier")
    recert = found_words(words, RECERT_WORDS)
    equipment = [code for code in ordered if is_equipment(code)]
    if not equipment:
        # Supplies are replaced as a matter of course: that is a resupply. Only a strong
        # word for continued coverage, with equipment on file, makes a recertification.
        if not recert:
            return base
        owned = sorted({c for order in earlier for c in order.codes if is_equipment(c)})
        if owned:
            return OrderTypeDecision(
                "recertification",
                f"The fax says {_quoted(recert[:2])} and {_both(owned)} is on file for this "
                "patient, so these supplies continue an ongoing coverage: a recertification.",
            )
        return _person(
            base,
            f"The fax says {_quoted(recert[:2])}, but no equipment is on file for this patient.",
        )
    history = _history(equipment, earlier, today=today, years=years)
    if replacement and recert:
        return _person(
            base,
            f"The fax says {_quoted(replacement[:1])} and {_quoted(recert[:1])}: a replacement "
            "or a recertification.",
        )
    if replacement:
        if history.on_file:
            return OrderTypeDecision(
                "replacement",
                f"The fax says {_quoted(replacement[:2])}, and {_both(history.on_file)} or the "
                "like is already on file for this patient, so this is a replacement.",
            )
        return _person(
            base,
            f"The fax says {_quoted(replacement[:2])}, but no {_either(equipment)} or the like "
            "is on file for this patient.",
        )
    if recert:
        if history.past_lifetime and not history.recent:
            return _person(
                base,
                f"The fax says {_quoted(recert[:2])}, but {_both(history.past_lifetime)} is on "
                f"file only from more than {USEFUL_LIFETIME_YEARS} years ago.",
            )
        if history.recent:
            return OrderTypeDecision(
                "recertification",
                f"The fax says {_quoted(recert[:2])}, and {_both(history.recent)} or the like is "
                f"on file for this patient in the last {_years(years)}, so this is a "
                "recertification.",
            )
        return _person(
            base,
            f"The fax says {_quoted(recert[:2])}, but no {_either(equipment)} or the like is "
            "on file for this patient.",
        )
    if history.first_period:
        code, days, period = history.first_period[0]
        return _person(
            base,
            f"{code} or the like was rented {days} days ago, near the end of its first "
            f"{period} days: this may be a recertification.",
        )
    if history.past_lifetime and not history.recent:
        return _person(
            base,
            f"{_both(history.past_lifetime)} or the like is on file only from more than "
            f"{USEFUL_LIFETIME_YEARS} years ago, past its reasonable useful lifetime: this may "
            "be a replacement.",
        )
    weak_replacement = found_words(words, REPLACEMENT_WEAK)
    if weak_replacement and history.on_file:
        return _person(
            base,
            f"The fax says {_quoted(weak_replacement[:2])} and {_both(history.on_file)} or the "
            "like is on file: this may be a replacement.",
        )
    weak_recert = found_words(words, RECERT_WEAK)
    if weak_recert and history.recent:
        return _person(
            base,
            f"The fax says {_quoted(weak_recert[:2])} and {_both(history.recent)} or the like "
            "is on file: this may be a recertification.",
        )
    return base


_WORDS: dict[OrderKind, tuple[frozenset[str], frozenset[str]]] = {
    # (codes, names) in the client's order type list that mean this kind.
    "new_setup": (frozenset({"NS", "NEW", "SETUP"}), frozenset({"new setup", "setup", "new"})),
    "resupply": (frozenset({"RS"}), frozenset({"resupply"})),
    "replacement": (frozenset({"RP", "REP", "REPL"}), frozenset({"replacement"})),
    "recertification": (
        frozenset({"RC", "RCT", "RECERT"}),
        frozenset({"recertification", "recert", "continued coverage"}),
    ),
}


def order_type_code(kind: OrderKind, options: Sequence[Option]) -> str:
    """The code in the client's order type list for this kind, or empty when the list has
    none. A code is never made up."""
    codes, names = _WORDS[kind]
    for option in options:
        if not option.active:
            continue
        if option.code.strip().upper() in codes or option.label.strip().casefold() in names:
            return option.code
    return ""


def kind_of(value: object) -> OrderKind | None:
    """An order kind from stored or sent words, or None when it is not one."""
    return next((kind for kind in ORDER_KINDS if kind == value), None)
