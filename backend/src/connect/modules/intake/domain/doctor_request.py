"""The request to the doctor: each document asked for, why, and what would satisfy it.

Every line is written by code from the requirement that was not met: its kind, its
criterion, the label of the block it is in, and the words of its question. No model writes
anything that goes on the paper. A person may add a line in their own words, remove a line,
change the note on the cover sheet, or skip the request with a reason; those choices are
kept on the case (`RequestEdits`) and apply to the next request that goes.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Literal, Protocol, cast
from uuid import UUID

from connect.modules.intake.domain.fields import BY_NAME
from connect.modules.intake.domain.orders import DOCUMENT_LABEL, DocumentKind
from connect.modules.intake.domain.rules import (
    AppliedTree,
    Requirement,
    ResultNode,
    criterion_words,
)
from connect.platform.common.errors import ValidationError

LineSource = Literal["rule", "person"]

MAX_REASON = 400
"""The longest reason a person may type for a document they add."""
MAX_NOTE = 600
"""The longest cover note a person may type for one order."""
MAX_ADDED = 10
"""The most documents a person may add to one request."""

REQUESTABLE: tuple[DocumentKind, ...] = (
    "prescription",
    "chart_notes",
    "study",
    "cmn",
    "insurance",
    "face_sheet",
    "other",
)
"""The kinds of document a person may add to a request."""

SATISFIES: dict[str, str] = {
    "prescription": "A detailed written order, signed and dated by the treating practitioner.",
    "chart_notes": (
        "Notes from a recent visit with the treating practitioner that say why the patient "
        "needs the item. Signed and dated."
    ),
    "study": "The full report of the test or study, with its date and its results.",
    "cmn": (
        "The certificate of medical necessity, filled in and signed by the treating practitioner."
    ),
    "insurance": "A copy of the front and back of the patient's insurance card.",
    "face_sheet": "The patient's face sheet or demographics page.",
    "other": "The document described, signed and dated where that applies.",
}
"""What would satisfy a request for each kind of document, in words an office knows."""


@dataclass(frozen=True, slots=True)
class RequestLine:
    """One thing asked of the doctor's office: what, why, and what would satisfy it."""

    key: str
    """Stable within the request: the requirement's id (`kind:key`), `any:<ids>` for a
    choice of documents, or `person:<id>` for a line a person added."""
    what: str
    why: str
    satisfies: str
    source: LineSource = "rule"
    hcpcs: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AddedLine:
    """A document a person added to the request, with their reason in their own words."""

    id: str
    document: DocumentKind
    reason: str
    by: UUID | None
    at: datetime


@dataclass(frozen=True, slots=True)
class RequestEdits:
    """What a person changed on the request to the doctor for one order."""

    added: tuple[AddedLine, ...] = ()
    removed: frozenset[str] = frozenset()
    """Keys of the lines written by code that a person took off the request."""
    cover_note: str = ""
    """The note on the cover sheet for this order. Empty: the client's template."""
    skipped: str = ""
    """Why a person chose not to send the request. Empty: it is not skipped."""
    skipped_by: UUID | None = None
    skipped_at: datetime | None = None
    sent_pages: tuple[tuple[str, int], ...] = ()
    """Pages of each fax sent for this order, by the id of its message record."""
    sent_round: str = ""
    """The key of the last request that went, so a second press of Send does not send the
    same request again."""
    reminders: int | None = None
    """Reminders to the doctor for this order. None: the client's setting."""
    reminder_days: int | None = None
    """Days between reminders for this order. None: the client's setting."""
    text_patient: bool | None = None
    """Whether to text the patient that we are waiting on their doctor. None: the
    client's setting. Sent only with recorded consent, within contact hours."""

    @property
    def changes_lines(self) -> bool:
        return bool(self.added or self.removed)

    def digest(self) -> str:
        """A short fingerprint of the lines a person changed. Empty when none."""
        if not self.changes_lines:
            return ""
        parts = sorted(self.removed) + [f"{a.id}|{a.document}|{a.reason}" for a in self.added]
        return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:10]

    def pages_of(self, message_id: UUID) -> int:
        """How many pages a fax had, 0 when not known."""
        wanted = str(message_id)
        return next((pages for mid, pages in self.sent_pages if mid == wanted), 0)

    def with_pages(self, message_id: UUID, pages: int) -> RequestEdits:
        kept = tuple(item for item in self.sent_pages if item[0] != str(message_id))
        # The newest 50 are enough for the outbox; older faxes show no page count.
        return replace(self, sent_pages=(*kept, (str(message_id), pages))[-50:])


class CheckLike(Protocol):
    """What a line needs from a kept check (`RuleCheck`)."""

    @property
    def kind(self) -> str: ...

    @property
    def key(self) -> str: ...

    @property
    def label(self) -> str: ...

    @property
    def hcpcs(self) -> tuple[str, ...]: ...

    @property
    def counts(self) -> bool: ...

    @property
    def outcome(self) -> str: ...

    @property
    def id(self) -> str: ...


@dataclass(frozen=True, slots=True)
class _Known:
    kind: str
    key: str
    label: str
    hcpcs: tuple[str, ...] = ()
    requirement: Requirement | None = None


def _soft(label: str) -> str:
    """A label inside a sentence: "Neck size" becomes "neck size", "AHI" stays "AHI"."""
    text = label.strip().rstrip(".")
    if len(text) > 1 and text[0].isupper() and text[1].islower():
        return text[0].lower() + text[1:]
    return text


def _for(hcpcs: Sequence[str]) -> str:
    codes = [code for code in dict.fromkeys(hcpcs) if code]
    return f" for {', '.join(codes)}" if codes else ""


def _question(text: str) -> str:
    said = " ".join(text.split())
    return said if said.endswith("?") else f"{said}?"


def requirement_line(known: _Known, block: str = "") -> RequestLine:
    """The line for one requirement that was not met, in plain words."""
    rules = f"The coverage rules{_for(known.hcpcs)}"
    requirement = known.requirement
    criterion = requirement.criterion if requirement is not None else None
    label = known.label.strip()
    part = f" This is part of: {block.strip().rstrip('.')}." if block.strip() else ""
    rid = f"{known.kind}:{known.key}"
    if known.kind == "document":
        document = _document(known.key)
        name = DOCUMENT_LABEL[document] if document is not None else ""
        what = label or name or known.key.replace("_", " ")
        return RequestLine(
            rid,
            what,
            f"{rules} ask for {_soft(what)}. It is not in the documents we received.{part}",
            SATISFIES.get(known.key, SATISFIES["other"]),
            hcpcs=known.hcpcs,
        )
    if known.kind == "question":
        question = _question(label or "A question of the coverage rules")
        return RequestLine(
            rid,
            question,
            f"{rules} ask: {question} The documents we received do not show that the answer "
            f"is yes.{part}",
            "A signed and dated note from the treating practitioner that answers this question.",
            hcpcs=known.hcpcs,
        )
    if known.kind == "signed_within_days":
        days = requirement.days if requirement is not None and requirement.days else 0
        limit = f"no more than {days} days before the order date" if days else "recently"
        what = label or (
            f"An order signed within {days} days of the order date" if days else "A recent order"
        )
        return RequestLine(
            rid,
            what,
            f"{rules} ask that the order be signed {limit}. The date it was signed is not "
            f"shown, or it is too old.{part}",
            "A new detailed written order, signed and dated by the treating practitioner.",
            hcpcs=known.hcpcs,
        )
    spec = BY_NAME.get(known.key)
    what = label or (spec.label if spec else known.key.replace("_", " "))
    if known.kind == "field":
        if known.key == "length_of_need":
            why = f"{rules} ask the order to say how long the patient needs the item."
            satisfies = (
                "The length of need in months (99 means for life), on the signed order or a "
                "signed note."
            )
        elif criterion is not None:
            why = (
                f"{rules} ask that the {_soft(what)} be {criterion_words(criterion)}. The "
                "documents we received do not show this."
            )
            satisfies = f"A signed order or note that shows the {_soft(what)}."
        else:
            why = (
                f"{rules} ask the order to show the {_soft(what)}. It is not on the documents "
                "we received."
            )
            satisfies = f"A signed order or note that shows the {_soft(what)}."
        return RequestLine(rid, what, why + part, satisfies, hcpcs=known.hcpcs)
    # A clinical finding.
    if criterion is not None:
        wanted = criterion_words(criterion)
        why = (
            f"{rules} ask that the {_soft(what)} be {wanted}. The documents we received do not "
            "show this."
        )
        satisfies = f"Chart notes or a test result that record the {_soft(what)}, signed and dated."
    else:
        why = (
            f"{rules} ask for the {_soft(what)} to be recorded. We could not find it in the "
            "documents we received."
        )
        satisfies = f"Chart notes or a test result that record the {_soft(what)}, signed and dated."
    return RequestLine(rid, what, why + part, satisfies, hcpcs=known.hcpcs)


RX_SATISFIES = (
    "A standard written order, signed and dated by the treating practitioner, that shows {what}."
)


def rx_line(key: str, label: str, what: str, problem: str) -> RequestLine:
    """The line for one Rx validity item that is missing or not valid (see
    `domain/order_checks.py`). The length of need is asked exactly as a rule asks it."""
    if key == "length_of_need":
        line = requirement_line(_Known("field", "length_of_need", label))
        why = "A standard written order must say how long the patient needs the item."
        return replace(line, key=f"rx:{key}", what=f"Rx: {label}", why=f"{why} {problem}".strip())
    return RequestLine(
        f"rx:{key}",
        f"Rx: {label}",
        f"A standard written order must show {what}. {problem}".strip(),
        RX_SATISFIES.format(what=what),
    )


def _document(key: str) -> DocumentKind | None:
    for kind in DOCUMENT_LABEL:
        if kind == key:
            return kind
    return None


def any_line(options: Sequence[Sequence[RequestLine]], label: str) -> RequestLine:
    """One line for an "any of these" block: any one of the choices is enough."""
    choices = [" and ".join(_soft(line.what) for line in option) for option in options]
    hcpcs = tuple(
        dict.fromkeys(code for option in options for line in option for code in line.hcpcs)
    )
    keys = sorted(line.key for option in options for line in option)
    what = label.strip().rstrip(".") or "One of these documents"
    return RequestLine(
        "any:" + "|".join(keys),
        what,
        f"The coverage rules{_for(hcpcs)} accept any one of these. The documents we received "
        "show none of them.",
        "Any one of: " + "; or ".join(choices) + ".",
        hcpcs=hcpcs,
    )


def _tree_lines(node: ResultNode, known: Mapping[str, _Known], block: str) -> list[RequestLine]:
    if node.outcome != "fail":
        return []
    if node.mode is None:
        found = known.get(node.requirement) or _known_of_id(node.requirement, node.label)
        return [requirement_line(found, block)]
    inner = node.label or block
    parts = [_tree_lines(child, known, inner) for child in node.children]
    if node.mode == "all":
        return [line for part in parts for line in part]
    options = [part for part in parts if part]
    if len(options) == 1:
        return options[0]
    return [any_line(options, node.label)]


def _known_of_id(rid: str, label: str) -> _Known:
    kind, _, key = rid.partition(":")
    return _Known(kind, key, label)


def request_lines(
    checks: Sequence[CheckLike],
    trees: Sequence[AppliedTree] = (),
    requirements: Mapping[str, Requirement] | None = None,
) -> tuple[RequestLine, ...]:
    """The lines written by code: one per requirement not met that the order needs, and one
    per "any of these" block met by none of its choices. A check that needs review is for
    a person, not the doctor, and makes no line. Each line once, in the order found."""
    found = requirements or {}
    known: dict[str, _Known] = {}
    for check in checks:
        before = known.get(check.id)
        codes = tuple(dict.fromkeys((*(before.hcpcs if before else ()), *check.hcpcs)))
        known[check.id] = _Known(check.kind, check.key, check.label, codes, found.get(check.id))
    lines: list[RequestLine] = []
    if trees:
        for tree in trees:
            for line in _tree_lines(tree.root, known, ""):
                lines.append(line)
    else:
        for check in checks:
            if check.counts and check.outcome == "fail":
                lines.append(requirement_line(known[check.id]))
    merged: dict[str, RequestLine] = {}
    for line in lines:
        before = merged.get(line.key)
        if before is None:
            merged[line.key] = line
    return tuple(merged.values())


def person_line(added: AddedLine) -> RequestLine:
    """A line a person added: the reason is theirs, in their own words."""
    name = DOCUMENT_LABEL[added.document]
    return RequestLine(
        f"person:{added.id}",
        "Another document" if added.document == "other" else name,
        added.reason,
        SATISFIES.get(added.document, SATISFIES["other"]),
        source="person",
    )


def lines_to_send(
    rule_lines: Sequence[RequestLine], edits: RequestEdits
) -> tuple[RequestLine, ...]:
    """What goes to the doctor: the lines written by code a person did not remove, then the
    lines a person added."""
    kept = tuple(line for line in rule_lines if line.key not in edits.removed)
    return (*kept, *(person_line(added) for added in edits.added))


def requestable(text: str) -> DocumentKind:
    for kind in REQUESTABLE:
        if kind == text:
            return kind
    raise ValidationError("choose a kind of document to ask for")


def clean_reason(text: str) -> str:
    said = " ".join(text.split())
    if not said:
        raise ValidationError("say why the document is needed")
    if len(said) > MAX_REASON:
        raise ValidationError(f"a reason can be at most {MAX_REASON} characters")
    return said


def clean_note(text: str) -> str:
    said = "\n".join(" ".join(line.split()) for line in text.strip().splitlines()).strip()
    if len(said) > MAX_NOTE:
        raise ValidationError(f"the cover note can be at most {MAX_NOTE} characters")
    return said


OUTBOX_KINDS: dict[str, str] = {
    "doctor_request": "Doctor request",
    "reminder": "Reminder",
    "compliance_request": "Renewal request",
    "authorization_packet": "Authorization packet",
    "appeal": "Appeal",
}

OUTBOX_STATUS: dict[str, str] = {
    "queued": "Queued",
    "sent": "Sent",
    "delivery_unknown": "Delivery unknown",
    "failed": "Failed",
    "answered": "Answered",
    "held": "Held by Shadow",
}


@dataclass(frozen=True, slots=True)
class OutboxRow:
    """One fax or email to a doctor's office or a payer, as the outbox lists it."""

    id: str
    case_id: UUID
    case_number: str
    at: datetime
    to_name: str
    to_number: str
    audience: str
    channel: str
    kind: str
    status: str
    reference: str = ""
    pages: int = 0
    next_reminder: datetime | None = None
    problem: str = ""
    attempt: int = 0
    final: bool = False


@dataclass(frozen=True, slots=True)
class OutboxFilter:
    kind: str = ""
    status: str = ""
    audience: str = ""
    search: str = ""


def outbox_status(message_status: str, *, answered: bool) -> str:
    """The outbox's word for a message's status."""
    if message_status in ("queued", "scheduled"):
        return "queued"
    if message_status in ("sent", "delivered"):
        return "answered" if answered else "sent"
    if message_status == "held":
        return "held"
    return "failed"


def filter_outbox(rows: Sequence[OutboxRow], wanted: OutboxFilter) -> list[OutboxRow]:
    """The rows that match every filter given. The search looks at the case number, the
    office or payer, the number and the reference."""
    needle = " ".join(wanted.search.casefold().split())
    digits = "".join(ch for ch in needle if ch.isdigit())
    found: list[OutboxRow] = []
    for row in rows:
        if wanted.kind and row.kind != wanted.kind:
            continue
        if wanted.status and row.status != wanted.status:
            continue
        if wanted.audience and row.audience != wanted.audience:
            continue
        if needle:
            text = " ".join((row.case_number, row.to_name, row.reference)).casefold()
            number = "".join(ch for ch in row.to_number if ch.isdigit())
            if needle not in text and not (len(digits) >= 3 and digits in number):
                continue
        found.append(row)
    return found


def edits_json(edits: RequestEdits) -> dict[str, Any] | None:
    """The edits as the case keeps them, sealed. None when there is nothing to keep."""
    if edits == RequestEdits():
        return None
    return {
        "added": [
            [a.id, a.document, a.reason, str(a.by) if a.by else None, a.at.isoformat()]
            for a in edits.added
        ],
        "removed": sorted(edits.removed),
        "note": edits.cover_note,
        "skipped": edits.skipped,
        "skipped_by": str(edits.skipped_by) if edits.skipped_by else None,
        "skipped_at": edits.skipped_at.isoformat() if edits.skipped_at else None,
        "pages": [[mid, pages] for mid, pages in edits.sent_pages],
        "round": edits.sent_round,
        "reminders": edits.reminders,
        "reminder_days": edits.reminder_days,
        "text_patient": edits.text_patient,
    }


def _uuid_or_none(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def _time_or_none(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def edits_of(raw: object) -> RequestEdits:
    """The edits a case kept. Anything that does not read is left out."""
    if not isinstance(raw, dict):
        return RequestEdits()
    item = cast(dict[str, Any], raw)
    added: list[AddedLine] = []
    for row in cast(list[Any], item.get("added") or []):
        if not isinstance(row, list) or len(cast(list[Any], row)) < 5:
            continue
        line = cast(list[Any], row)
        kind: DocumentKind | None = next((k for k in REQUESTABLE if k == line[1]), None)
        at = _time_or_none(line[4])
        if kind is None or at is None:
            continue
        added.append(AddedLine(str(line[0]), kind, str(line[2]), _uuid_or_none(line[3]), at))
    pages = tuple(
        (str(row[0]), int(row[1]))
        for row in cast(list[Any], item.get("pages") or [])
        if isinstance(row, list) and len(cast(list[Any], row)) == 2
    )
    return RequestEdits(
        added=tuple(added),
        removed=frozenset(str(key) for key in cast(list[Any], item.get("removed") or [])),
        cover_note=str(item.get("note") or ""),
        skipped=str(item.get("skipped") or ""),
        skipped_by=_uuid_or_none(item.get("skipped_by")),
        skipped_at=_time_or_none(item.get("skipped_at")),
        sent_pages=pages,
        sent_round=str(item.get("round") or ""),
        reminders=_count_or_none(item.get("reminders")),
        reminder_days=_count_or_none(item.get("reminder_days")),
        text_patient=_flag_or_none(item.get("text_patient")),
    )


def _count_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _flag_or_none(value: object) -> bool | None:
    return value if isinstance(value, bool) else None
