"""The X12 syntax every transaction shares: delimiters, segments, the ISA/GS/ST envelope,
amounts and dates. Written from the public structure of ASC X12 005010; no data values
are ever put in an error message or a log line."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation

from connect.integrations.ports import EdiEnvelope

ELEMENT = "*"
COMPONENT = ":"
REPETITION = "^"
TERMINATOR = "~"
_RESERVED = str.maketrans(dict.fromkeys("*:^~\r\n\t", " "))


def clean(value: object) -> str:
    """A data value safe to put between delimiters: the delimiters and line breaks become
    spaces, the ends are trimmed."""
    return " ".join(str(value).translate(_RESERVED).split())


def amount(cents: int) -> str:
    """X12 decimal: no trailing zeros, a minus sign when negative."""
    sign = "-" if cents < 0 else ""
    whole, part = divmod(abs(cents), 100)
    if part == 0:
        return f"{sign}{whole}"
    return f"{sign}{whole}.{part:02d}".rstrip("0")


def cents_of(value: str) -> int | None:
    """An X12 decimal as cents (rounded half up); None when it is not a number."""
    text = value.strip()
    if not text:
        return None
    try:
        found = Decimal(text)
    except InvalidOperation:
        return None
    if not found.is_finite():
        return None
    return int((found * 100).to_integral_value(rounding="ROUND_HALF_UP"))


def ccyymmdd(value: date) -> str:
    return value.strftime("%Y%m%d")


def date_of(value: str) -> date | None:
    text = value.strip()
    if len(text) != 8 or not text.isdigit():
        return None
    try:
        return date(int(text[:4]), int(text[4:6]), int(text[6:]))
    except ValueError:
        return None


def at_midnight(value: date) -> datetime:
    return datetime(value.year, value.month, value.day, tzinfo=UTC)


def date_range(qualifier: str, value: str) -> tuple[date | None, date | None]:
    """A DTP's D8 or RD8 value as (from, to)."""
    if qualifier == "RD8" and "-" in value:
        start, _, end = value.partition("-")
        return date_of(start), date_of(end)
    found = date_of(value)
    return found, found


# ---- writing -------------------------------------------------------------------------------


@dataclass
class SegmentWriter:
    """Collects segments; trailing empty elements and components are dropped."""

    segments: list[str] = field(default_factory=list[str])

    def add(self, *elements: str | tuple[str, ...]) -> None:
        parts: list[str] = []
        for element in elements:
            if isinstance(element, tuple):
                components = [clean(part) for part in element]
                while components and not components[-1]:
                    components.pop()
                parts.append(COMPONENT.join(components))
            else:
                parts.append(clean(element))
        while len(parts) > 1 and not parts[-1]:
            parts.pop()
        self.segments.append(ELEMENT.join(parts))

    def __len__(self) -> int:
        return len(self.segments)


def _fixed(value: str, width: int) -> str:
    return clean(value)[:width].ljust(width)


def write_interchange(
    envelope: EdiEnvelope,
    *,
    functional_code: str,
    transaction: SegmentWriter,
) -> str:
    """One interchange holding one group holding one transaction: ISA, GS, the transaction's
    own ST..SE (its segments given without ST and SE: they are added here), GE, IEA.

    `transaction` must start with its implementation reference in segment 0 as
    `ST*<id>*<control>*<version>`. The control number is the envelope's for ISA13 and
    GS06; the transaction's ST02 is `0001`."""
    control = envelope.control_number
    if not 1 <= control <= 999_999_999:
        raise ValueError("The control number must be between 1 and 999,999,999.")
    if not envelope.sender_id.strip() or not envelope.receiver_id.strip():
        raise ValueError("The sender and receiver ids are needed for the envelope.")
    created = envelope.created_at
    version = transaction.segments[0].split(ELEMENT)[3]
    usage = "T" if envelope.usage == "test" else "P"
    isa = ELEMENT.join(
        [
            "ISA",
            "00",
            " " * 10,
            "00",
            " " * 10,
            _fixed(envelope.sender_qualifier or "ZZ", 2),
            _fixed(envelope.sender_id, 15),
            _fixed(envelope.receiver_qualifier or "ZZ", 2),
            _fixed(envelope.receiver_id, 15),
            created.strftime("%y%m%d"),
            created.strftime("%H%M"),
            REPETITION,
            "00501",
            f"{control:09d}",
            "0",
            usage,
            COMPONENT,
        ]
    )
    body = list(transaction.segments)
    body.append(ELEMENT.join(["SE", str(len(body) + 1), "0001"]))
    gs = ELEMENT.join(
        [
            "GS",
            functional_code,
            clean(envelope.sender_id),
            clean(envelope.receiver_id),
            created.strftime("%Y%m%d"),
            created.strftime("%H%M"),
            str(control),
            "X",
            version,
        ]
    )
    segments = [isa, gs, *body, f"GE*1*{control}", f"IEA*1*{control:09d}"]
    return TERMINATOR.join(segments) + TERMINATOR


# ---- reading -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Delimiters:
    element: str
    component: str
    repetition: str
    terminator: str


@dataclass(frozen=True, slots=True)
class Segment:
    """One segment: its id and elements (element 1 is `elements[1]`). `position` counts from
    the start of its transaction (ST is 1), as a 999 does."""

    elements: tuple[str, ...]
    component: str
    position: int = 0

    @property
    def id(self) -> str:
        return self.elements[0]

    def get(self, index: int) -> str:
        return self.elements[index].strip() if index < len(self.elements) else ""

    def parts(self, index: int) -> list[str]:
        """Element `index` split into its components."""
        return [part.strip() for part in self.get(index).split(self.component)]


@dataclass(frozen=True, slots=True)
class Transaction:
    """One ST..SE with the group and interchange it came in."""

    kind: str
    """ST01: 837, 835, 999, 277, 276, 834."""
    version: str
    """ST03, or GS08 when ST03 is empty: 005010X222A1 and so on."""
    control: str
    segments: tuple[Segment, ...]
    group_control: str
    interchange_control: str


@dataclass
class Parsed:
    delimiters: Delimiters | None = None
    interchange_control: str = ""
    created: date | None = None
    transactions: list[Transaction] = field(default_factory=list[Transaction])
    has_ta1: bool = False
    problems: list[str] = field(default_factory=list[str])


def detect(text: str) -> Delimiters | None:
    """The delimiters from the ISA segment: the element separator is the fourth character,
    ISA11 the repetition separator, ISA16's first character the component separator and the
    character after it the segment terminator."""
    if not text.startswith("ISA") or len(text) < 106:
        return None
    element = text[3]
    if element.isalnum() or element.isspace():
        return None
    fields = text.split(element, 16)
    if len(fields) < 17 or len(fields[16]) < 2:
        return None
    component = fields[16][0]
    terminator = fields[16][1]
    if terminator in "\r\n":
        terminator = "\n"
    repetition = fields[11][:1] if len(fields[11]) == 1 else ""
    return Delimiters(element, component, repetition, terminator)


def _segments_of(text: str, delimiters: Delimiters) -> list[list[str]]:
    found: list[list[str]] = []
    for raw in text.split(delimiters.terminator):
        line = raw.strip("\r\n\t ")
        if line:
            found.append(line.split(delimiters.element))
    return found


def parse(text: str) -> Parsed:
    """Every transaction in a file. Never raises: what is wrong becomes a problem line."""
    parsed = Parsed()
    body = text.lstrip("﻿ \r\n\t")
    delimiters = detect(body)
    if delimiters is None:
        parsed.problems.append("This is not an X12 file: it does not start with a valid ISA.")
        return parsed
    parsed.delimiters = delimiters
    rows = _segments_of(body, delimiters)
    interchange = ""
    groups_seen = 0
    group_control = ""
    group_version = ""
    transactions_in_group = 0
    current: list[Segment] | None = None
    st: list[str] = []
    for row in rows:
        tag = row[0].strip().upper()
        if tag == "ISA":
            interchange = row[13].strip() if len(row) > 13 else ""
            parsed.interchange_control = parsed.interchange_control or interchange
            if parsed.created is None and len(row) > 9:
                stamp = row[9].strip()
                if len(stamp) == 6 and stamp.isdigit():
                    parsed.created = date_of("20" + stamp)
            groups_seen = 0
        elif tag == "TA1":
            parsed.has_ta1 = True
        elif tag == "GS":
            group_control = row[6].strip() if len(row) > 6 else ""
            group_version = row[8].strip() if len(row) > 8 else ""
            transactions_in_group = 0
            groups_seen += 1
        elif tag == "ST":
            if current is not None:
                parsed.problems.append("A transaction has no SE trailer.")
            st = [part.strip() for part in row]
            current = [Segment(tuple(row), delimiters.component, 1)]
            transactions_in_group += 1
        elif tag == "SE":
            if current is None:
                parsed.problems.append("An SE trailer has no ST before it.")
                continue
            current.append(Segment(tuple(row), delimiters.component, len(current) + 1))
            stated = row[1].strip() if len(row) > 1 else ""
            if stated != str(len(current)):
                parsed.problems.append(
                    f"Transaction {st[2] if len(st) > 2 else '?'}: SE says {stated or 'nothing'}"
                    f" segments, it has {len(current)}."
                )
            control = row[2].strip() if len(row) > 2 else ""
            if len(st) > 2 and control != st[2]:
                parsed.problems.append("A transaction's SE control number does not match its ST.")
            parsed.transactions.append(
                Transaction(
                    kind=st[1] if len(st) > 1 else "",
                    version=(st[3] if len(st) > 3 and st[3] else group_version),
                    control=st[2] if len(st) > 2 else "",
                    segments=tuple(current),
                    group_control=group_control,
                    interchange_control=interchange,
                )
            )
            current = None
        elif tag == "GE":
            stated = row[1].strip() if len(row) > 1 else ""
            if stated != str(transactions_in_group):
                parsed.problems.append(
                    f"GE says {stated or 'nothing'} transactions, the group has "
                    f"{transactions_in_group}."
                )
            if len(row) > 2 and row[2].strip() != group_control:
                parsed.problems.append("A GE control number does not match its GS.")
        elif tag == "IEA":
            stated = row[1].strip() if len(row) > 1 else ""
            if stated != str(groups_seen):
                parsed.problems.append(
                    f"IEA says {stated or 'nothing'} groups, the interchange has {groups_seen}."
                )
            if len(row) > 2 and row[2].strip() != interchange:
                parsed.problems.append("The IEA control number does not match the ISA.")
        elif current is not None:
            current.append(Segment(tuple(row), delimiters.component, len(current) + 1))
        else:
            parsed.problems.append(f"A {tag[:3]} segment is outside any transaction.")
    if current is not None:
        parsed.problems.append("The file ends inside a transaction (no SE).")
    if not rows or rows[-1][0].strip().upper() != "IEA":
        parsed.problems.append("The file has no IEA trailer: it may be cut short.")
    return parsed
