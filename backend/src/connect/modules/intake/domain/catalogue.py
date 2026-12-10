"""Each order line matched to an item of the client's catalogue (the inventory items), and
the client's map of where each kind of document is filed in its own system.

Code matches, a person decides when it cannot. A line matches an item whose billing code
is the line's HCPCS code. When several items share the code, the line's modifiers and its
notes narrow them down by the words in the item's code and name. Anything still not one
item is shown to a person with the choices; a line with no item says so. An unmatched line
never stops an order: the catalogue may be empty.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from connect.modules.intake.domain.fields import normalise, words
from connect.modules.intake.domain.orders import DOCUMENT_KINDS, DOCUMENT_LABEL, OrderItem
from connect.platform.common.errors import ValidationError


@dataclass(frozen=True, slots=True)
class CatalogueItem:
    """One item the client stocks, as matching needs it. Business data only."""

    id: UUID
    code: str
    """The client's own item code (SKU)."""
    name: str
    billing_code: str = ""
    """The HCPCS code it is billed under."""
    active: bool = True


LineMatchState = Literal["matched", "chosen", "several", "none", "skipped"]

LINE_STATE_LABEL: dict[LineMatchState, str] = {
    "matched": "Matched",
    "chosen": "Chosen by a person",
    "several": "Several items fit",
    "none": "No item in your catalogue",
    "skipped": "No item, by a person",
}


@dataclass(frozen=True, slots=True)
class LineMatch:
    hcpcs: str
    state: LineMatchState
    item: CatalogueItem | None
    reason: str
    choices: tuple[CatalogueItem, ...] = ()
    """The items that fit the code, for the picker."""


NO_ITEM = "none"
"""What a person picks to say a line has no catalogue item."""


def _tokens(text: str) -> set[str]:
    return set(words(text.replace("-", " ").replace("/", " ")).split())


def match_line(item: OrderItem, catalogue: Sequence[CatalogueItem], picked: str = "") -> LineMatch:
    """The catalogue item for one order line. `picked` is a person's choice: an item id, or
    `NO_ITEM`."""
    code = normalise("code", item.hcpcs)
    fits = tuple(
        entry
        for entry in catalogue
        if entry.active and normalise("code", entry.billing_code) == code and code
    )
    if picked == NO_ITEM:
        return LineMatch(code, "skipped", None, "A person said this line has no item.", fits)
    if picked:
        chosen = next((entry for entry in catalogue if str(entry.id) == picked), None)
        if chosen is not None:
            return LineMatch(code, "chosen", chosen, "Chosen by a person.", fits)
    if not fits:
        return LineMatch(
            code, "none", None, f"No item in your catalogue is billed as {code}.", fits
        )
    if len(fits) == 1:
        return LineMatch(code, "matched", fits[0], f"The only item billed as {code}.", fits)
    wanted = {modifier.upper() for modifier in item.modifiers if modifier.strip()}
    wanted_words = {word for word in _tokens(item.notes) if len(word) > 2}
    narrowed = list(fits)
    why: list[str] = []
    if wanted:
        by_modifier = [
            entry
            for entry in narrowed
            if wanted <= {token.upper() for token in _tokens(f"{entry.code} {entry.name}")}
        ]
        if by_modifier:
            narrowed = by_modifier
            why.append("its modifiers")
    if len(narrowed) > 1 and wanted_words:
        scored = [(len(wanted_words & _tokens(entry.name)), entry) for entry in narrowed]
        best = max(score for score, _entry in scored)
        if best > 0:
            narrowed = [entry for score, entry in scored if score == best]
            why.append("the words of its note")
    if len(narrowed) == 1:
        return LineMatch(
            code,
            "matched",
            narrowed[0],
            f"{len(fits)} items are billed as {code}; chosen by {' and '.join(why)}.",
            fits,
        )
    return LineMatch(
        code,
        "several",
        None,
        f"{len(narrowed)} items are billed as {code}. Choose one.",
        fits,
    )


def match_lines(
    items: Sequence[OrderItem],
    catalogue: Sequence[CatalogueItem],
    picked: Mapping[str, str],
) -> tuple[LineMatch, ...]:
    return tuple(
        match_line(item, catalogue, picked.get(normalise("code", item.hcpcs), "")) for item in items
    )


CATALOGUE_MARK = "catalogue:"
"""A case mark `catalogue:<HCPCS>=<item id or none>`: a person's pick for one line."""


def picks_of(marks: frozenset[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    for mark in marks:
        if mark.startswith(CATALOGUE_MARK) and "=" in mark:
            code, _sep, value = mark.removeprefix(CATALOGUE_MARK).partition("=")
            found[code] = value
    return found


def with_pick(marks: frozenset[str], hcpcs: str, value: str) -> frozenset[str]:
    code = normalise("code", hcpcs)
    kept = frozenset(m for m in marks if not m.startswith(f"{CATALOGUE_MARK}{code}="))
    return kept | {f"{CATALOGUE_MARK}{code}={value}"} if value else kept


# ---- the document filing map ------------------------------------------------------------

FILING_MAX = 80


def clean_filing(raw: Mapping[str, str]) -> tuple[tuple[str, str], ...]:
    """The client's folder or label for each kind of document, in the order of the kinds.
    An empty name means the document is filed under its own type name."""
    known = {str(kind) for kind in DOCUMENT_KINDS}
    kept: dict[str, str] = {}
    for kind, name in raw.items():
        if kind not in known:
            raise ValidationError(f"{kind} is not a kind of document")
        text = " ".join(str(name).split())
        if len(text) > FILING_MAX:
            raise ValidationError(f"keep each folder name under {FILING_MAX} characters")
        if any(character in text for character in '<>:"|?*\\'):
            raise ValidationError('a folder name cannot hold < > : " | ? * or \\')
        if text:
            kept[kind] = text
    return tuple((str(kind), kept[kind]) for kind in DOCUMENT_KINDS if kind in kept)


def filed_under(filing: Sequence[tuple[str, str]], kind: str) -> str:
    """Where a document of this kind is filed: the client's name for it, else the type's
    own label."""
    named = dict(filing).get(kind, "")
    if named:
        return named
    return next((DOCUMENT_LABEL[known] for known in DOCUMENT_KINDS if known == kind), kind)
