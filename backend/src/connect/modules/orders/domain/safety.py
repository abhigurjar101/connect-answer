"""Patient safety at delivery: the order's safety checklist and the recall match.

The checklist (wave 2, master prompt v4 workstream 15) is what the person who delivers or
sets up the equipment confirms: the home was checked for safety, the equipment is set up
and working, and the patient (or caregiver) was taught to use it, with the topics covered.
Each part is kept with who confirmed it and when; it can be changed until the order is
completed. It is plain yes/no and short codes: no clinical words are kept.

The recall match compares the units on an order (the serial or lot held for or delivered on
it, and its product's maker and name) with the device recalls in the knowledge library
(openFDA). It only ever says "possible recall" for a person to confirm: a lot or serial
number listed on the recall is a strong match, the maker and product name alone a weaker
one. A recall that has ended is not a match. Nothing is decided for a person.

The education topics shipped here are a starter list, marked "needs your review".
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

from connect.platform.common.errors import ValidationError

EDUCATION_TOPICS: dict[str, str] = {
    "operation": "How to use and switch on the equipment",
    "cleaning": "Cleaning and care",
    "supplies": "When supplies are replaced and how to reorder",
    "safety": "Safety warnings (power, tripping, oxygen and fire, where they apply)",
    "troubleshooting": "What to do when it does not work",
    "contact": "Who to call, day and night",
}
"""A starter list of education topics, marked "needs your review": the organization's
clinical lead confirms which apply to each kind of equipment."""
TOPICS_REVIEWED = False
"""The starter topics are a draft; nobody qualified has approved them."""

MAX_TOPICS = 12
MAX_NOTE = 500
_TOPIC = re.compile(r"^[a-z][a-z0-9_]{1,39}$")


@dataclass(frozen=True, slots=True)
class SafetyChecklist:
    """What was confirmed at delivery or setup for one order."""

    tenant_id: UUID
    order_id: UUID
    updated_at: datetime
    home_safety_checked: bool = False
    setup_completed: bool = False
    education_given: bool = False
    education_topics: tuple[str, ...] = ()
    """Codes: the starter topics or the organization's own (lowercase, digits and _)."""
    note: str = ""
    updated_by: UUID | None = None
    home_safety_by: UUID | None = None
    home_safety_at: datetime | None = None
    setup_by: UUID | None = None
    setup_at: datetime | None = None
    education_by: UUID | None = None
    education_at: datetime | None = None


def clean_topics(values: Sequence[str]) -> tuple[str, ...]:
    topics = tuple(dict.fromkeys(v.strip().lower() for v in values if v.strip()))
    if len(topics) > MAX_TOPICS:
        raise ValidationError(f"at most {MAX_TOPICS} topics")
    for topic in topics:
        if not _TOPIC.match(topic):
            raise ValidationError(f"{topic} is not a topic code (lowercase letters, digits, _)")
    return topics


def clean_checklist_note(text: str) -> str:
    note = " ".join(text.split())
    if len(note) > MAX_NOTE:
        raise ValidationError(f"a note is at most {MAX_NOTE} characters")
    return note


def confirm(
    before: SafetyChecklist | None,
    *,
    tenant_id: UUID,
    order_id: UUID,
    by: UUID,
    at: datetime,
    home_safety_checked: bool,
    setup_completed: bool,
    education_given: bool,
    education_topics: Sequence[str],
    note: str,
) -> SafetyChecklist:
    """The checklist after a person's change. Each part that changes is stamped with who
    and when; a part left as it was keeps its stamp. Education needs a topic."""
    topics = clean_topics(education_topics)
    if education_given and not topics:
        raise ValidationError("name at least one topic the patient was taught")
    old = before or SafetyChecklist(tenant_id=tenant_id, order_id=order_id, updated_at=at)

    def stamp(
        now: bool, was: bool, by_was: UUID | None, at_was: datetime | None
    ) -> tuple[UUID | None, datetime | None]:
        if now == was:
            return by_was, at_was
        return (by, at) if now else (None, None)

    home_by, home_at = stamp(
        home_safety_checked, old.home_safety_checked, old.home_safety_by, old.home_safety_at
    )
    setup_by, setup_at = stamp(setup_completed, old.setup_completed, old.setup_by, old.setup_at)
    education_changed = education_given != old.education_given or (
        education_given and topics != old.education_topics
    )
    if education_changed:
        education_by, education_at = (by, at) if education_given else (None, None)
    else:
        education_by, education_at = old.education_by, old.education_at
    return SafetyChecklist(
        tenant_id=tenant_id,
        order_id=order_id,
        updated_at=at,
        home_safety_checked=home_safety_checked,
        setup_completed=setup_completed,
        education_given=education_given,
        education_topics=topics if education_given else (),
        note=clean_checklist_note(note),
        updated_by=by,
        home_safety_by=home_by,
        home_safety_at=home_at,
        setup_by=setup_by,
        setup_at=setup_at,
        education_by=education_by,
        education_at=education_at,
    )


# ---- recalls ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class UnitOnOrder:
    """One unit held for or delivered on the order, as inventory keeps it."""

    item_code: str
    item_name: str
    manufacturer: str = ""
    serial: str = ""
    lot: str = ""


@dataclass(frozen=True, slots=True)
class RecallNotice:
    """One device recall from the knowledge library's FDA list."""

    key: str
    """openFDA's recall number (or event and product code)."""
    title: str
    firm: str
    product_description: str = ""
    code_info: str = ""
    """The lot, serial or model numbers the recall names, as FDA writes them."""
    status: str = ""
    ended_on: date | None = None


@dataclass(frozen=True, slots=True)
class RecallHit:
    key: str
    item_code: str
    strength: str
    """lot_or_serial (a number the recall lists) or product (maker and name only)."""
    title: str


_FIRM_NOISE = frozenset(
    {"inc", "llc", "ltd", "corp", "corporation", "co", "company", "the", "of", "and", "gmbh"}
)
_WORD = re.compile(r"[a-z0-9]+")


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def _firm_words(text: str) -> set[str]:
    return {w for w in _words(text) if len(w) >= 3 and w not in _FIRM_NOISE}


def _number(text: str) -> str:
    """A lot or serial number without case, spaces or punctuation: "SN-0042" is sn0042."""
    return "".join(_words(text))


def _listed(code_info: str) -> set[str]:
    """Every number FDA's code information names, each word and each whole token."""
    tokens = re.split(r"[\s,;:]+", code_info)
    return set(_words(code_info)) | {_number(t) for t in tokens if _number(t)}


def notice_open(notice: RecallNotice, today: date) -> bool:
    """A recall still in force: not terminated or completed, not ended before today."""
    status = notice.status.lower()
    if "terminated" in status or "completed" in status:
        return False
    return notice.ended_on is None or notice.ended_on >= today


def match_recalls(
    units: Sequence[UnitOnOrder], notices: Sequence[RecallNotice], today: date
) -> tuple[RecallHit, ...]:
    """The possible recalls of the order's units, strongest first, each once per unit.

    A unit matches a recall in force whose firm shares a word with the unit's maker and
    either lists the unit's lot or serial number, or names every significant word of the
    unit's product name. A unit without a maker never matches: a guess on the name alone
    would raise false alarms."""
    hits: dict[tuple[str, str], RecallHit] = {}
    for unit in units:
        maker = _firm_words(unit.manufacturer)
        if not maker:
            continue
        name_words = [w for w in _words(unit.item_name) if len(w) >= 4]
        numbers = {_number(n) for n in (unit.serial, unit.lot) if len(_number(n)) >= 3}
        for notice in notices:
            if not notice_open(notice, today) or not (maker & _firm_words(notice.firm)):
                continue
            listed = _listed(notice.code_info)
            if numbers & listed:
                strength = "lot_or_serial"
            elif name_words and set(name_words) <= set(
                _words(f"{notice.title} {notice.product_description}")
            ):
                strength = "product"
            else:
                continue
            mark = (unit.item_code, notice.key)
            found = hits.get(mark)
            if found is None or (strength == "lot_or_serial" and found.strength != strength):
                hits[mark] = RecallHit(notice.key, unit.item_code, strength, notice.title[:200])
    return tuple(sorted(hits.values(), key=lambda h: (h.strength != "lot_or_serial", h.key)))


def describe_hits(hits: Sequence[RecallHit]) -> tuple[str, ...]:
    """Plain words for the check's detail: the item code and the recall number."""
    return tuple(
        f"{h.item_code}: FDA recall {h.key}"
        + (" lists its lot or serial" if h.strength == "lot_or_serial" else " (maker and name)")
        for h in hits
    )
