"""How well Intake reads, learned only from what people checked.

Every time a person settles a field the AI read, code records one field check: the field,
the document it came from, how it was read, the level the AI gave it, and one flag: right
(the person kept the AI's value) or wrong (the person changed it). An audit after the fact
records checks the same way. The accuracy numbers are counts of those flags and nothing
else. The values before and after, and the words in front of the value on the page (the
"label"), are patient data: they are kept sealed, and are used only to suggest reader hints
to a person.

Nothing here changes how Intake works. A suggestion is only shown; a person approves it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, cast
from uuid import UUID

from connect.modules.intake.domain.case import Case, Choice, ReadValue
from connect.modules.intake.domain.confidence import LABEL, Confidence, lowest
from connect.modules.intake.domain.fields import BY_NAME, FieldKind, normalise
from connect.modules.intake.domain.orders import DOCUMENT_LABEL, DocumentKind
from connect.platform.common.errors import ValidationError

CheckSource = Literal["review", "approved", "audit"]
"""`review`: a person confirmed or corrected the field. `approved`: a person approved the
order at review with the AI's value still on it. `audit`: a person checked a finished
order after the fact."""

CHECK_SOURCES: tuple[CheckSource, ...] = ("review", "approved", "audit")

SOURCE_LABEL: dict[CheckSource, str] = {
    "review": "Confirmed or corrected",
    "approved": "Approved at review",
    "audit": "Audit",
}

Method = Literal["both", "once", "one", "asked", "directory", "other"]
METHODS: tuple[Method, ...] = ("both", "once", "one", "asked", "directory", "other")
METHOD_LABEL: dict[Method, str] = {
    "both": "Two readings agreed",
    "once": "Read once (both readings used one method)",
    "one": "Only one reading found it",
    "asked": "Readings differed or were unclear: asked a person",
    "directory": "Filled from a directory",
    "other": "Other",
}

NO_DOCUMENT = "none"
"""The document kind of a value that was not read from a page."""

MAX_LABEL = 40


@dataclass(frozen=True, slots=True)
class FieldCheck:
    """One field a person checked. `right` is the only thing the numbers use."""

    id: UUID
    tenant_id: UUID
    case_id: UUID
    at: datetime
    field: str
    document: str
    """The kind of document the AI read the value from, or `none`."""
    method: Method
    level: Confidence | None
    """The level the AI gave the field. None when it gave none."""
    right: bool
    source: CheckSource
    by: UUID | None = None
    fax_id: UUID | None = None
    before: tuple[str, ...] = ()
    """What the AI read, as written. Sealed where kept."""
    after: tuple[str, ...] = ()
    """What the person kept, as written. Sealed where kept."""
    label: str = ""
    """The words in front of the person's value on the page, such as "Policy #". Sealed
    where kept. Empty when the value was not found on the page."""


def field_label(name: str) -> str:
    spec = BY_NAME.get(name)
    return spec.label if spec else name.removeprefix("finding:").removeprefix("question:")


def method_of(value: ReadValue) -> Method:
    """How the AI got a value, from the reason code wrote on it."""
    if value.page == 0 and not value.quote:
        return "directory"
    why = value.why.casefold()
    if why.startswith("both readings gave"):
        return "both"
    if why.startswith("read once only"):
        return "once"
    if why.startswith("one reading found"):
        return "one"
    return "other"


def document_of(case: Case, value: ReadValue | None) -> str:
    """The kind of document a value was read from, or `none`."""
    if value is None or value.page == 0:
        return NO_DOCUMENT
    for document in case.documents:
        if document.fax_id == value.fax_id and value.page in document.pages:
            return document.kind
    return NO_DOCUMENT


# ---- the label in front of a value ---------------------------------------------------

_LABEL_KEEP = re.compile(r"[^A-Za-z#./ ]")
_SPACES = re.compile(r"\s+")
_GAP = re.compile(r"\s{2,}|\t|\||:(?=\s*\S)")


def _start_of(line: str, kind: FieldKind, value: str) -> int | None:
    """Where on the line the value starts, or None when it is not on it."""
    if not value:
        return None
    if kind in ("identifier", "code", "phone"):
        wanted = re.sub(r"[^A-Z0-9]", "", value.upper())
        if not wanted:
            return None
        for start, char in enumerate(line):
            if not char.isalnum():
                continue
            if re.sub(r"[^A-Z0-9]", "", line[start:].upper()).startswith(wanted):
                return start
        return None
    if kind == "date":
        for start, char in enumerate(line):
            if char.isalnum() and normalise("date", line[start : start + 20]) == value:
                return start
        return None
    found = line.casefold().find(value.casefold())
    return found if found >= 0 else None


def label_before(lines: Iterable[str], kind: FieldKind, written: str, value: str) -> str:
    """The words in front of a value on the first line that holds it, such as "Policy #".
    Only letters, spaces and # . / are kept, so no number from the page is kept. Empty when
    the value is on no line or nothing usable is in front of it."""
    for line in lines:
        start = _start_of(line, kind, written)
        if start is None and value != written:
            start = _start_of(line, kind, value)
        if start is None:
            continue
        # Only the words since the last gap or separator: the label of this value, not the
        # value before it on the line.
        segment = _GAP.split(line[:start].rstrip(" :"))[-1]
        words = [word for word in segment.split() if not any(char.isdigit() for char in word)]
        kept = _SPACES.sub(" ", _LABEL_KEEP.sub(" ", " ".join(words[-4:])))
        label = kept.strip(" .:/-")
        if not any(char.isalpha() for char in label):
            return ""
        return label[:MAX_LABEL]
    return ""


# ---- checks from what a person did ---------------------------------------------------


@dataclass(frozen=True, slots=True)
class CheckDraft:
    """A field check before it has an id and a time."""

    field: str
    document: str
    method: Method
    level: Confidence | None
    right: bool
    before: tuple[str, ...] = ()
    after: tuple[str, ...] = ()
    written: str = ""
    """The person's value as written, to find its label on the page."""
    value: str = ""
    """The person's value, normalised."""


def edited(before: Case, after: Case, asked: Sequence[Choice] = ()) -> tuple[CheckDraft, ...]:
    """The fields a person settled between two versions of a case.

    A field counts once, the first time a person sets it: when the AI had read it (right
    when the person kept the same value) or when the AI asked about it (right when the
    person chose one of the values the readings gave). A field the AI never read and never
    asked about is not a check of the AI, and is left out. A field a person had already set
    before is left out too: changing it again says nothing about the reading."""
    questions = {choice.key: choice for choice in asked}
    found: list[CheckDraft] = []
    names = dict.fromkeys(item.name for item in after.values if item.source == "person")
    for name in names:
        old = [item for item in before.values if item.name == name]
        new = [item for item in after.values if item.name == name]
        if not new or any(item.source == "person" for item in old):
            continue
        new_values = {item.value for item in new}
        question = questions.get(name)
        if {item.value for item in old} == new_values and question is None:
            continue
        written = new[0].raw or new[0].value
        ai = [item for item in old if item.source == "ai"]
        if ai:
            found.append(
                CheckDraft(
                    field=name,
                    document=document_of(before, ai[0]),
                    method=method_of(ai[0]),
                    level=lowest(item.confidence for item in ai),
                    right={item.value for item in ai} == new_values,
                    before=tuple(item.raw or item.value for item in ai),
                    after=tuple(item.raw or item.value for item in new),
                    written=written,
                    value=new[0].value,
                )
            )
        elif question is not None and question.seen:
            found.append(
                CheckDraft(
                    field=name,
                    document=NO_DOCUMENT,
                    method="asked",
                    level=question.confidence,
                    right=new_values <= set(question.seen),
                    before=question.seen,
                    after=tuple(item.raw or item.value for item in new),
                    written=written,
                    value=new[0].value,
                )
            )
    return tuple(found)


def approved(case: Case) -> tuple[CheckDraft, ...]:
    """When a person approves an order at review: every field still as the AI read it was
    looked at and kept, so it counts as right. One check per field."""
    found: list[CheckDraft] = []
    names = dict.fromkeys(item.name for item in case.values if item.source == "ai")
    for name in names:
        values = [item for item in case.values if item.name == name]
        if any(item.source == "person" for item in values):
            continue
        found.append(
            CheckDraft(
                field=name,
                document=document_of(case, values[0]),
                method=method_of(values[0]),
                level=lowest(item.confidence for item in values),
                right=True,
            )
        )
    return tuple(found)


def audited(case: Case, wrong: Iterable[str]) -> tuple[CheckDraft, ...]:
    """An audit of a finished order: each field on it is right, except the ones the person
    marked wrong. A field a person had already set is not a check of the AI."""
    marked = set(wrong)
    found: list[CheckDraft] = []
    names = dict.fromkeys(item.name for item in case.values if item.source == "ai")
    for name in names:
        values = [item for item in case.values if item.name == name]
        if any(item.source == "person" for item in values):
            continue
        found.append(
            CheckDraft(
                field=name,
                document=document_of(case, values[0]),
                method=method_of(values[0]),
                level=lowest(item.confidence for item in values),
                right=name not in marked,
                before=tuple(item.raw or item.value for item in values),
            )
        )
    return tuple(found)


# ---- accuracy ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Accuracy:
    """One row of the accuracy numbers."""

    key: str
    label: str
    checked: int
    right: int

    @property
    def wrong(self) -> int:
        return self.checked - self.right

    @property
    def percent(self) -> float | None:
        """Right as a share of checked, to one decimal. None when nothing was checked."""
        return round(100 * self.right / self.checked, 1) if self.checked else None


@dataclass(frozen=True, slots=True)
class AccuracyReport:
    since: datetime
    until: datetime
    overall: Accuracy
    by_field: tuple[Accuracy, ...]
    by_document: tuple[Accuracy, ...]
    by_method: tuple[Accuracy, ...]
    by_level: tuple[Accuracy, ...]
    by_source: tuple[Accuracy, ...]


DEFINITIONS: tuple[tuple[str, str], ...] = (
    (
        "Checked",
        "A field a person looked at: confirmed or corrected on the order, kept when the "
        "order was approved at review, or judged in an audit. Fields nobody looked at are "
        "not counted.",
    ),
    ("Right", "The person kept the value the AI read."),
    ("Wrong", "The person changed the value, or an audit marked it wrong."),
    ("Accuracy", "Right divided by checked. Shown only when at least one field was checked."),
    (
        "Reading method",
        "How the AI got the value: two readings agreed, one reading only, read once, a "
        "directory, or asked a person because the readings differed.",
    ),
    (
        "Confidence",
        "The level code gave the field before the person looked at it.",
    ),
    (
        "Fields a person typed",
        "A value the AI never read and never asked about is not counted: it says nothing "
        "about the reading.",
    ),
)


@dataclass(frozen=True, slots=True)
class CheckCount:
    """How many fields were checked, and how many of them were right, for one field,
    document kind, method, level and source. The database adds the checks up this way
    (`LearningStore.check_counts`), so the accuracy numbers never read the checks one by
    one."""

    field: str
    document: str
    method: Method
    level: Confidence | None
    source: CheckSource
    checked: int
    right: int


def check_counts(checks: Iterable[FieldCheck]) -> tuple[CheckCount, ...]:
    """The checks added up by field, document kind, method, level and source."""
    totals: dict[tuple[str, str, Method, Confidence | None, CheckSource], list[int]] = {}
    for check in checks:
        key = (check.field, check.document, check.method, check.level, check.source)
        counts = totals.setdefault(key, [0, 0])
        counts[0] += 1
        counts[1] += int(check.right)
    return tuple(
        CheckCount(*key, checked=counts[0], right=counts[1]) for key, counts in totals.items()
    )


def _rows(
    counts: Sequence[CheckCount],
    key: Any,
    label: Any,
    order: Sequence[str] = (),
) -> tuple[Accuracy, ...]:
    totals: dict[str, list[int]] = {}
    for count in counts:
        found = cast(str, key(count))
        kept = totals.setdefault(found, [0, 0])
        kept[0] += count.checked
        kept[1] += count.right
    keys = [item for item in order if item in totals] + sorted(
        item for item in totals if item not in order
    )
    return tuple(
        Accuracy(item, cast(str, label(item)), totals[item][0], totals[item][1]) for item in keys
    )


def _document_label(kind: str) -> str:
    if kind == NO_DOCUMENT:
        return "Not from a page"
    return DOCUMENT_LABEL.get(cast(DocumentKind, kind), kind)


def _level_label(level: str) -> str:
    return LABEL.get(cast(Confidence, level), "No level given")


def accuracy(checks: Iterable[FieldCheck], since: datetime, until: datetime) -> AccuracyReport:
    """The accuracy numbers for the checks made from `since` up to (not including) `until`."""
    within = [check for check in checks if since <= check.at < until]
    return accuracy_of(check_counts(within), since, until)


def accuracy_of(counts: Iterable[CheckCount], since: datetime, until: datetime) -> AccuracyReport:
    """The accuracy numbers from the checks of the period added up (`check_counts`)."""
    found = [count for count in counts if count.checked]
    return AccuracyReport(
        since=since,
        until=until,
        overall=Accuracy(
            "all",
            "Every field",
            sum(count.checked for count in found),
            sum(count.right for count in found),
        ),
        by_field=_rows(
            found,
            lambda c: cast(CheckCount, c).field,
            field_label,
            [spec for spec in BY_NAME],
        ),
        by_document=_rows(found, lambda c: cast(CheckCount, c).document, _document_label),
        by_method=_rows(
            found,
            lambda c: cast(CheckCount, c).method,
            lambda m: METHOD_LABEL.get(cast(Method, m), m),
            list(METHODS),
        ),
        by_level=_rows(
            found,
            lambda c: cast(CheckCount, c).level or "none",
            _level_label,
            ["high", "medium", "low", "confirmed", "none"],
        ),
        by_source=_rows(
            found,
            lambda c: cast(CheckCount, c).source,
            lambda s: SOURCE_LABEL.get(cast(CheckSource, s), s),
            list(CHECK_SOURCES),
        ),
    )


# ---- the client's settings for learning, audits and opportunities ----------------------


@dataclass(frozen=True, slots=True)
class QualitySettings:
    audit_percent: float = 5.0
    """The share of orders done at Automatic that is sampled for a person to check."""
    audit_floor: int = 95
    """A team member whose audited accuracy is below this percent is shown with a warning."""
    learn_after: int = 3
    """A correction seen this many times from one sender and one label becomes a
    suggestion."""
    families_off: tuple[str, ...] = ()
    """Product families the client does not want suggested as sales opportunities."""
    seed: str = ""
    """The secret the audit sample is drawn with, made once per client."""


def clean_quality(settings: QualitySettings, families: Iterable[str]) -> QualitySettings:
    if not 0 <= settings.audit_percent <= 100:
        raise ValidationError("the audit share must be between 0 and 100 percent")
    if not 50 <= settings.audit_floor <= 100:
        raise ValidationError("the audit warning level must be between 50 and 100 percent")
    if not 2 <= settings.learn_after <= 50:
        raise ValidationError("a suggestion needs between 2 and 50 corrections")
    known = set(families)
    unknown = [item for item in settings.families_off if item not in known]
    if unknown:
        raise ValidationError(f"unknown product family: {unknown[0]}")
    return QualitySettings(
        audit_percent=round(float(settings.audit_percent), 1),
        audit_floor=int(settings.audit_floor),
        learn_after=int(settings.learn_after),
        families_off=tuple(dict.fromkeys(settings.families_off)),
        seed=settings.seed,
    )


def quality_json(settings: QualitySettings) -> dict[str, Any]:
    return {
        "audit_percent": settings.audit_percent,
        "audit_floor": settings.audit_floor,
        "learn_after": settings.learn_after,
        "families_off": list(settings.families_off),
        "seed": settings.seed,
    }


def quality_of(data: Mapping[str, Any]) -> QualitySettings:
    default = QualitySettings()
    off = data.get("families_off")
    return QualitySettings(
        audit_percent=float(data.get("audit_percent", default.audit_percent)),
        audit_floor=int(data.get("audit_floor", default.audit_floor)),
        learn_after=int(data.get("learn_after", default.learn_after)),
        families_off=tuple(str(item) for item in cast(list[Any], off))
        if isinstance(off, list)
        else (),
        seed=str(data.get("seed", "")),
    )


# ---- what is kept for learning ---------------------------------------------------------

LearningKind = Literal[
    "settings",
    "suggestion",
    "reader_hint",
    "golden_case",
    "audit",
    "summary",
    "opportunity",
]
LearningState = Literal["open", "approved", "dismissed", "done", "removed"]


@dataclass(frozen=True, slots=True)
class LearningItem:
    """One thing kept for learning and oversight. `data` holds no patient detail; `sealed`
    may, and is sealed where kept."""

    id: UUID
    tenant_id: UUID
    kind: LearningKind
    key: str
    state: LearningState
    created_at: datetime
    updated_at: datetime
    case_id: UUID | None = None
    by: UUID | None = None
    data: Mapping[str, Any] = field(default_factory=dict[str, Any])
    sealed: Mapping[str, Any] = field(default_factory=dict[str, Any])
