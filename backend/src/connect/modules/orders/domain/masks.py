"""Candidate masks for a CPAP or BiPAP order: suggestions with their reasons, and the one
a person picks.

The prompt's distinction is kept apart: **prescribed** (mask codes on the order's items),
**candidate** (worked out here), **selected** (the one a person picked, kept by orders) and
**dispensed** (the unit scanned or taken from stock at delivery). Nothing here changes the
order's items, holds stock or bills anything.

Candidates come from what the records say: a mask type or size written in the order's
notes or its documents, signals in them (mouth breathing, claustrophobia, facial hair),
the masks on the contact's earlier orders, and the organization's stock items billed under
a mask code. When nothing is written, the two usual starting options are offered: a nasal
interface (A7034) and a full face mask (A7030).

**The fitting rules below are starter drafts. They need review by the organization's
clinical and DME billing lead (`REVIEW_STATUS`) and are never shown as approved.** They
rank suggestions; a person always chooses.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from connect.modules.orders.domain.scanning import StockItem
from connect.platform.common.errors import ValidationError

RULES_VERSION = "starter-1"
REVIEW_STATUS = "needs_review"
"""Every fitting rule here is a draft until the organization's own lead reviews it."""

PAP_CODES = frozenset({"E0601", "E0470", "E0471"})
"""CPAP, and BiPAP without and with a backup rate."""

MaskStyle = Literal["nasal", "nasal_pillows", "full_face", "chin_strap"]
MASK_STYLES: tuple[MaskStyle, ...] = get_args(MaskStyle)

STYLE_CODE: Mapping[MaskStyle, str] = {
    "nasal": "A7034",
    "nasal_pillows": "A7034",
    "full_face": "A7030",
    "chin_strap": "A7036",
}
STYLE_LABEL: Mapping[MaskStyle, str] = {
    "nasal": "Nasal mask",
    "nasal_pillows": "Nasal pillows",
    "full_face": "Full face mask",
    "chin_strap": "Chin strap",
}
MASK_CODES = frozenset(STYLE_CODE.values())
SIZES = ("petite", "x-small", "small", "medium", "large", "x-large", "wide")
MAX_NOTE = 300


@dataclass(frozen=True, slots=True)
class FittingRule:
    id: str
    text: str
    points: int
    status: str = REVIEW_STATUS


RULES: tuple[FittingRule, ...] = (
    FittingRule("written_type", "A mask type written in the order's notes or documents.", 50),
    FittingRule("prescribed_code", "A mask code already on the order's items.", 40),
    FittingRule("prior_mask", "The mask the contact had on an earlier order.", 30),
    FittingRule("mouth_breathing", "Mouth breathing or dry mouth: a full face mask.", 25),
    FittingRule("nasal_obstruction", "Nasal congestion or obstruction: a full face mask.", 15),
    FittingRule("claustrophobia", "Claustrophobia: nasal pillows.", 20),
    FittingRule("facial_hair", "A beard or moustache: nasal pillows.", 15),
    FittingRule("side_sleeper", "Sleeps on the side: nasal pillows or a nasal mask.", 10),
    FittingRule("chin_strap", "Mouth breathing with a nasal interface: add a chin strap.", 10),
    FittingRule("starting_pair", "Nothing written: offer a nasal and a full face mask.", 5),
)
RULE = {rule.id: rule for rule in RULES}

Signal = Literal[
    "full_face",
    "nasal_pillows",
    "nasal",
    "chin_strap",
    "mouth_breathing",
    "nasal_obstruction",
    "claustrophobia",
    "facial_hair",
    "side_sleeper",
]
SIGNAL_WORDS: Mapping[Signal, tuple[str, ...]] = {
    "full_face": ("full face", "full-face", "fullface", "oronasal"),
    "nasal_pillows": ("nasal pillow", "nasal pillows", "nasal cradle"),
    "nasal": ("nasal mask", "nasal cushion", "nasal interface"),
    "chin_strap": ("chin strap", "chinstrap"),
    "mouth_breathing": ("mouth breather", "mouth breathing", "dry mouth", "mouth open"),
    "nasal_obstruction": ("nasal congestion", "deviated septum", "nasal obstruction"),
    "claustrophobia": ("claustrophobic", "claustrophobia"),
    "facial_hair": ("beard", "moustache", "mustache", "facial hair"),
    "side_sleeper": ("side sleeper", "sleeps on side", "sleeps on her side", "sleeps on his side"),
}
SIGNALS: tuple[Signal, ...] = get_args(Signal)
TYPE_SIGNALS: Mapping[Signal, MaskStyle] = {
    "full_face": "full_face",
    "nasal_pillows": "nasal_pillows",
    "nasal": "nasal",
    "chin_strap": "chin_strap",
}

_SIZE = re.compile(
    r"\b(?:size\s+)?(petite|x-?small|small|medium|large|x-?large|wide|xs|xl)\b(?=[^.]{0,30}"
    r"(?:mask|cushion|pillow|size))|\bsize\s+(s|m|l|xs|xl)\b",
    re.IGNORECASE,
)
_SHORT = {"s": "small", "m": "medium", "l": "large", "xs": "x-small", "xl": "x-large"}


def document_query(signal: Signal) -> str:
    """The web-search query for the documents' search index: the phrases, joined by or."""
    return " or ".join(f'"{words}"' for words in SIGNAL_WORDS[signal])


def signals_in(text: str) -> set[Signal]:
    lowered = " ".join(text.lower().split())
    return {s for s in SIGNALS if any(words in lowered for words in SIGNAL_WORDS[s])}


def size_in(text: str) -> str:
    """A mask size written near a mask word ("medium full face mask", "size M")."""
    found = _SIZE.search(text)
    if found is None:
        return ""
    value = (found.group(1) or found.group(2) or "").lower()
    value = _SHORT.get(value, value)
    return "x-small" if value == "xsmall" else "x-large" if value == "xlarge" else value


def style_of_item(item: StockItem) -> MaskStyle | None:
    """The style a stock item is, from its billing code and its name."""
    name = f"{item.name} {item.code}".lower()
    if item.billing_code == "A7036" or "chin" in name:
        return "chin_strap"
    if item.billing_code == "A7030" or "full face" in name or "full-face" in name:
        return "full_face"
    if item.billing_code == "A7034":
        return "nasal_pillows" if "pillow" in name or "cradle" in name else "nasal"
    return None


def size_of_item(item: StockItem) -> str:
    words = re.findall(r"[a-z\-]+", f" {item.name} ".lower())
    for size in SIZES:
        if size in words:
            return size
    short = re.search(r"\b(xs|s|m|l|xl)\b", item.name.lower())
    return _SHORT.get(short.group(1), "") if short else ""


def is_pap_order(codes: frozenset[str], order_type: str) -> bool:
    kind = order_type.lower()
    return bool(codes & PAP_CODES) or "cpap" in kind or "bipap" in kind or kind == "pap"


@dataclass(frozen=True, slots=True)
class Evidence:
    """Where a signal was found. Never quotes the record: a reason names the source."""

    source: Literal["order_notes", "document", "order_items", "prior_order", "stock"]
    label: str
    record_id: UUID | None = None
    pages: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class PriorMask:
    """A mask on an earlier order of the same contact: its code, and what was selected or
    dispensed when known."""

    order_id: UUID
    order_number: str
    code: str
    style: MaskStyle | None = None
    size: str = ""
    inventory_item_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class MaskFacts:
    """Everything the candidates are worked out from."""

    order_codes: frozenset[str]
    order_type: str
    notes: str = ""
    """The order's own notes and medical necessity, as one text (never returned)."""
    document_signals: Mapping[Signal, tuple[Evidence, ...]] = field(
        default_factory=dict[Signal, tuple[Evidence, ...]]
    )
    document_sizes: Mapping[str, tuple[Evidence, ...]] = field(
        default_factory=dict[str, tuple[Evidence, ...]]
    )
    prior: tuple[PriorMask, ...] = ()
    items: tuple[StockItem, ...] = ()


@dataclass(frozen=True, slots=True)
class Reason:
    rule: str
    text: str
    evidence: tuple[Evidence, ...] = ()


@dataclass(frozen=True, slots=True)
class Candidate:
    style: MaskStyle
    code: str
    label: str
    score: int
    size: str = ""
    reasons: tuple[Reason, ...] = ()
    stock_item_ids: tuple[UUID, ...] = ()
    """The organization's stock items of this style, the written size first."""
    review_status: str = REVIEW_STATUS


@dataclass(frozen=True, slots=True)
class MaskSelection:
    """The mask a person picked for the order. Picking again replaces it."""

    tenant_id: UUID
    order_id: UUID
    style: MaskStyle
    code: str
    selected_at: datetime
    selected_by: UUID | None
    size: str = ""
    inventory_item_id: UUID | None = None
    note: str = ""
    rank: int = 0
    """Where it stood among the candidates (1: first); 0: not among them."""
    rules_version: str = RULES_VERSION


def style_of(value: str) -> MaskStyle:
    for style in MASK_STYLES:
        if style == value:
            return style
    raise ValidationError("a mask is a nasal mask, nasal pillows, full face or a chin strap")


def clean_size(value: str) -> str:
    size = value.strip().lower()
    if size and size not in SIZES:
        raise ValidationError("a size is petite, x-small, small, medium, large, x-large or wide")
    return size


def clean_note(value: str) -> str:
    note = " ".join(value.split())
    if len(note) > MAX_NOTE:
        raise ValidationError(f"a note is at most {MAX_NOTE} characters")
    return note


def _notes_evidence() -> Evidence:
    return Evidence("order_notes", "The order's notes")


def candidates(facts: MaskFacts) -> list[Candidate]:
    """The candidates, best first. Empty unless the order is for CPAP or BiPAP (or already
    names a mask)."""
    if not is_pap_order(facts.order_codes, facts.order_type) and not (
        facts.order_codes & MASK_CODES
    ):
        return []
    scores: dict[MaskStyle, int] = {}
    reasons: dict[MaskStyle, list[Reason]] = {}
    sizes: dict[MaskStyle, str] = {}

    def add(style: MaskStyle, rule_id: str, text: str, evidence: Sequence[Evidence] = ()) -> None:
        scores[style] = scores.get(style, 0) + RULE[rule_id].points
        reasons.setdefault(style, []).append(Reason(rule_id, text, tuple(evidence)))

    note_signals = signals_in(facts.notes)
    found: dict[Signal, list[Evidence]] = {}
    for signal in note_signals:
        found.setdefault(signal, []).append(_notes_evidence())
    for signal, evidence in facts.document_signals.items():
        if evidence:
            found.setdefault(signal, []).extend(evidence)

    written_size = size_in(facts.notes)
    if not written_size:
        written_size = next((s for s in SIZES if facts.document_sizes.get(s)), "")

    for signal, style in TYPE_SIGNALS.items():
        if signal in found:
            add(style, "written_type", f"{STYLE_LABEL[style]} is written", found[signal])
            if written_size and style != "chin_strap":
                sizes[style] = written_size

    on_order = facts.order_codes & MASK_CODES
    for code in sorted(on_order):
        styles: tuple[MaskStyle, ...] = (
            ("full_face",)
            if code == "A7030"
            else ("chin_strap",)
            if code == "A7036"
            else ("nasal", "nasal_pillows")
        )
        for style in styles:
            add(
                style,
                "prescribed_code",
                f"{code} is on the order",
                [Evidence("order_items", "The order's items")],
            )

    for prior in facts.prior[:5]:
        styles = (
            (prior.style,)
            if prior.style is not None
            else ("full_face",)
            if prior.code == "A7030"
            else ("chin_strap",)
            if prior.code == "A7036"
            else ("nasal",)
            if prior.code == "A7034"
            else ()
        )
        for style in styles:
            if any(r.rule == "prior_mask" for r in reasons.get(style, [])):
                continue
            add(
                style,
                "prior_mask",
                f"Order {prior.order_number} had a {STYLE_LABEL[style].lower()}",
                [Evidence("prior_order", f"Order {prior.order_number}", prior.order_id)],
            )
            if prior.size and style not in sizes:
                sizes[style] = prior.size

    if "mouth_breathing" in found:
        add("full_face", "mouth_breathing", "Mouth breathing is noted", found["mouth_breathing"])
    if "nasal_obstruction" in found:
        add(
            "full_face",
            "nasal_obstruction",
            "Nasal obstruction is noted",
            found["nasal_obstruction"],
        )
    if "claustrophobia" in found:
        add("nasal_pillows", "claustrophobia", "Claustrophobia is noted", found["claustrophobia"])
    if "facial_hair" in found:
        add("nasal_pillows", "facial_hair", "Facial hair is noted", found["facial_hair"])
    if "side_sleeper" in found:
        add("nasal_pillows", "side_sleeper", "Sleeps on the side", found["side_sleeper"])

    nasal_led = max(scores.get("nasal", 0), scores.get("nasal_pillows", 0)) >= scores.get(
        "full_face", 0
    )
    if "mouth_breathing" in found and nasal_led and "chin_strap" not in scores:
        add("chin_strap", "chin_strap", "Mouth breathing with a nasal interface")

    for style in ("nasal", "full_face"):
        if style not in scores or not any(r.rule != "starting_pair" for r in reasons[style]):
            add(style, "starting_pair", "A usual starting option")

    stock: dict[MaskStyle, list[StockItem]] = {}
    for item in facts.items:
        if not item.active:
            continue
        style = style_of_item(item)
        if style is not None:
            stock.setdefault(style, []).append(item)

    out: list[Candidate] = []
    for style, score in scores.items():
        size = sizes.get(style, "")
        mine = sorted(
            stock.get(style, []),
            key=lambda item: (0 if size and size_of_item(item) == size else 1, item.name),
        )
        out.append(
            Candidate(
                style=style,
                code=STYLE_CODE[style],
                label=STYLE_LABEL[style],
                score=score,
                size=size,
                reasons=tuple(reasons[style]),
                stock_item_ids=tuple(item.id for item in mine[:10]),
            )
        )
    out.sort(key=lambda c: (-c.score, MASK_STYLES.index(c.style)))
    return out


def rank_of(found: Sequence[Candidate], style: MaskStyle) -> int:
    return next((i for i, c in enumerate(found, start=1) if c.style == style), 0)
