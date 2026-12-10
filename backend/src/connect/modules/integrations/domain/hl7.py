"""HL7 version 2 messages as pure code: reading and writing the pipe-and-hat encoding (ER7),
written from the published HL7 v2.5.1 structure, with no outside package.

A message is segments separated by a carriage return. The first is `MSH`, whose field 1 is
the field separator itself and field 2 the other encoding characters: component (`^`),
repetition (`~`), escape (`\\`) and subcomponent (`&`). A field may repeat; a repetition
has components; a component has subcomponents. Text that holds a separator is escaped
(`\\F\\`, `\\S\\`, `\\T\\`, `\\R\\`, `\\E\\`, and `\\Xhh\\` for any character by its hex).

Reading never guesses: a message with no `MSH` first, an unknown separator or a segment
name that is not three capitals or digits is refused with `Hl7Problem`. Every value read
is unescaped text; every value written is escaped. Positions are 1-based, as the standard
numbers them (`PID-5-1` is the family name).

An acknowledgement (`ACK`) answers a message: `MSA-1` is `AA` (taken), `AE` (an error,
the sender may correct and send again) or `AR` (refused), and `MSA-2` is the control id
of the message it answers. A message is acknowledged when it is kept, before it is
applied ("original mode"); anything unclear in applying it goes to a person here and is
never sent back as a refusal.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Literal

VERSION = "2.5.1"
SEGMENT_END = "\r"
DEFAULT_ENCODING = "^~\\&"
_SEGMENT_NAME = re.compile(r"^[A-Z][A-Z0-9]{2}$")
_TIMESTAMP = re.compile(
    r"^(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?(?:\.(\d{1,4}))?([+-]\d{4})?$"
)
MAX_MESSAGE = 1_000_000
"""A message longer than this many characters is refused: no feed sends one so large."""

AckCode = Literal["AA", "AE", "AR", "CA", "CE", "CR"]
ACK_CODES: tuple[AckCode, ...] = ("AA", "AE", "AR", "CA", "CE", "CR")
ACCEPTED: frozenset[str] = frozenset({"AA", "CA"})
REFUSED: frozenset[str] = frozenset({"AR", "CR"})


class Hl7Problem(ValueError):
    """The text is not an HL7 version 2 message, in words without its values."""


@dataclass(frozen=True, slots=True)
class Encoding:
    field: str = "|"
    component: str = "^"
    repetition: str = "~"
    escape: str = "\\"
    subcomponent: str = "&"

    @property
    def characters(self) -> str:
        """`MSH-2`: component, repetition, escape and subcomponent."""
        return self.component + self.repetition + self.escape + self.subcomponent

    @classmethod
    def of(cls, separator: str, characters: str) -> Encoding:
        if len(separator) != 1 or len(characters) < 4:
            raise Hl7Problem("the MSH segment does not give its encoding characters")
        chosen = cls(separator, characters[0], characters[1], characters[2], characters[3])
        used = [separator, *characters[:4]]
        if len(set(used)) != 5 or any(c.isalnum() or c in "\r\n" for c in used):
            raise Hl7Problem("the MSH segment's encoding characters are not usable")
        return chosen


Component = tuple[str, ...]
"""Subcomponents, unescaped."""
Repetition = tuple[Component, ...]
Field = tuple[Repetition, ...]


def escape(text: str, encoding: Encoding) -> str:
    """Text written into a field: each separator and the escape character escaped; a line
    break becomes `\\.br\\`; other control characters by their hex."""
    out: list[str] = []
    e = encoding.escape
    names = {
        encoding.field: "F",
        encoding.component: "S",
        encoding.subcomponent: "T",
        encoding.repetition: "R",
        encoding.escape: "E",
    }
    for char in text.replace("\r\n", "\n"):
        if char in names:
            out.append(f"{e}{names[char]}{e}")
        elif char in "\r\n":
            out.append(f"{e}.br{e}")
        elif ord(char) < 32:
            out.append(f"{e}X{ord(char):02X}{e}")
        else:
            out.append(char)
    return "".join(out)


def unescape(text: str, encoding: Encoding) -> str:
    """Text read from a field. An escape this code does not know is kept as it was."""
    e = encoding.escape
    if e not in text:
        return text
    named = {
        "F": encoding.field,
        "S": encoding.component,
        "T": encoding.subcomponent,
        "R": encoding.repetition,
        "E": encoding.escape,
        ".br": "\n",
    }
    out: list[str] = []
    i = 0
    while i < len(text):
        char = text[i]
        end = text.find(e, i + 1) if char == e else -1
        if char != e or end < 0:
            out.append(char)
            i += 1
            continue
        body = text[i + 1 : end]
        if body in named:
            out.append(named[body])
        elif body.startswith("X") and len(body) > 1 and len(body) % 2 == 1:
            try:
                out.append(bytes.fromhex(body[1:]).decode("latin-1"))
            except ValueError:
                out.append(text[i : end + 1])
        else:
            out.append(text[i : end + 1])
        i = end + 1
    return "".join(out)


@dataclass(frozen=True, slots=True)
class Segment:
    """One segment. `fields[0]` is field 1. In `MSH`, field 1 is the field separator and
    field 2 the encoding characters, each kept as one value."""

    name: str
    fields: tuple[Field, ...] = ()

    def field(self, number: int) -> Field:
        if number < 1 or number > len(self.fields):
            return ()
        return self.fields[number - 1]

    def repetitions(self, number: int) -> int:
        return len(self.field(number))

    def value(self, number: int, component: int = 1, sub: int = 1, rep: int = 1) -> str:
        """One value by its position; "" when the message does not give it."""
        found = self.field(number)
        if rep < 1 or rep > len(found):
            return ""
        components = found[rep - 1]
        if component < 1 or component > len(components):
            return ""
        subs = components[component - 1]
        if sub < 1 or sub > len(subs):
            return ""
        return subs[sub - 1]

    def components(self, number: int, rep: int = 1) -> tuple[str, ...]:
        """The first subcomponent of each component of one repetition."""
        found = self.field(number)
        if rep < 1 or rep > len(found):
            return ()
        return tuple(c[0] if c else "" for c in found[rep - 1])


@dataclass(frozen=True, slots=True)
class Message:
    segments: tuple[Segment, ...]
    encoding: Encoding = field(default_factory=Encoding)

    def __post_init__(self) -> None:
        if not self.segments or self.segments[0].name != "MSH":
            raise Hl7Problem("an HL7 message starts with an MSH segment")

    @property
    def msh(self) -> Segment:
        return self.segments[0]

    def all(self, name: str) -> list[Segment]:
        return [s for s in self.segments if s.name == name]

    def first(self, name: str) -> Segment | None:
        for segment in self.segments:
            if segment.name == name:
                return segment
        return None

    def get(self, path: str) -> str:
        """`PID-5-1`, `MSH-9-2` or `PID-3-1-1`: the first segment of that name."""
        parts = path.split("-")
        segment = self.first(parts[0])
        if segment is None or len(parts) < 2:
            return ""
        numbers = [int(p) for p in parts[1:4]]
        while len(numbers) < 3:
            numbers.append(1)
        return segment.value(numbers[0], numbers[1], numbers[2])

    @property
    def message_type(self) -> str:
        """`ADT`, `SIU`, `ORU`, `DFT`, `ACK`..."""
        return self.msh.value(9, 1).upper()

    @property
    def trigger(self) -> str:
        """`A04`, `S12`, `R01`..."""
        return self.msh.value(9, 2).upper()

    @property
    def control_id(self) -> str:
        """`MSH-10`: the sender's own id of this message."""
        return self.msh.value(10)

    @property
    def version(self) -> str:
        return self.msh.value(12)

    @property
    def sent_at(self) -> datetime | None:
        return read_timestamp(self.msh.value(7))

    def groups(self, starts: str) -> Iterator[list[Segment]]:
        """The segments from each `starts` segment up to the next one (an `OBR` and its
        `OBX` and `NTE`)."""
        current: list[Segment] | None = None
        for segment in self.segments:
            if segment.name == starts:
                if current is not None:
                    yield current
                current = [segment]
            elif current is not None:
                current.append(segment)
        if current is not None:
            yield current

    def encode(self) -> str:
        return SEGMENT_END.join(encode_segment(s, self.encoding) for s in self.segments) + (
            SEGMENT_END
        )


def _split_field(text: str, encoding: Encoding) -> Field:
    if text == "":
        return ()
    reps: list[Repetition] = []
    for rep in text.split(encoding.repetition):
        comps: list[Component] = []
        for comp in rep.split(encoding.component):
            comps.append(
                tuple(unescape(sub, encoding) for sub in comp.split(encoding.subcomponent))
            )
        reps.append(tuple(comps))
    return tuple(reps)


def parse(text: str) -> Message:
    """Read one message. Segments may end with a carriage return, a line feed or both; a
    blank line is skipped."""
    if len(text) > MAX_MESSAGE:
        raise Hl7Problem("the message is too long")
    body = text.lstrip("﻿ \t\r\n")
    if not body.startswith("MSH") or len(body) < 8:
        raise Hl7Problem("an HL7 message starts with an MSH segment")
    separator = body[3]
    lines = [line for line in re.split(r"\r\n|\r|\n", body) if line.strip()]
    header = lines[0]
    characters = header[4:].split(separator, 1)[0]
    encoding = Encoding.of(separator, characters)
    segments: list[Segment] = []
    for line in lines:
        parts = line.split(separator)
        name = parts[0].strip()
        if not _SEGMENT_NAME.match(name):
            raise Hl7Problem("a segment's name is three capital letters or digits")
        if name == "MSH" and not segments:
            fields: list[Field] = [(((separator,),),), (((characters,),),)]
            fields.extend(_split_field(p, encoding) for p in parts[2:])
        else:
            fields = [_split_field(p, encoding) for p in parts[1:]]
        while fields and not fields[-1]:
            fields.pop()
        segments.append(Segment(name, tuple(fields)))
    return Message(tuple(segments), encoding)


def _encode_field(value: Field, encoding: Encoding) -> str:
    return encoding.repetition.join(
        encoding.component.join(
            encoding.subcomponent.join(escape(sub, encoding) for sub in comp) for comp in rep
        )
        for rep in value
    )


def encode_segment(segment: Segment, encoding: Encoding) -> str:
    if segment.name == "MSH":
        rest = [_encode_field(f, encoding) for f in segment.fields[2:]]
        return encoding.field.join(["MSH", encoding.characters, *rest])
    return encoding.field.join(
        [segment.name, *(_encode_field(f, encoding) for f in segment.fields)]
    )


# ---- building ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Repeat:
    """Several repetitions of one field."""

    values: tuple[str | Sequence[str], ...]


type Value = str | Sequence[str] | Repeat | None
"""A field to write: text (one component), a list of components (a component made of
subcomponents is given with `sub`), or several repetitions."""


def _as_field(value: Value) -> Field:
    if value is None or value == "":
        return ()
    if isinstance(value, Repeat):
        reps = [r for v in value.values if (r := _as_field(v))]
        return tuple(rep for f in reps for rep in f)
    if isinstance(value, str):
        return (((value,),),)
    comps: list[Component] = []
    for comp in value:
        comps.append(tuple(comp.split("\x00")) if "\x00" in comp else (comp,))
    while comps and comps[-1] == ("",):
        comps.pop()
    return (tuple(comps),) if comps else ()


def sub(*parts: str) -> str:
    """A component made of subcomponents, for a list given to `segment`."""
    return "\x00".join(parts)


def segment(name: str, *values: Value) -> Segment:
    """A segment from its fields in order, field 1 first. For `MSH`, give fields from
    `MSH-3` on: fields 1 and 2 are the encoding's."""
    if not _SEGMENT_NAME.match(name):
        raise Hl7Problem("a segment's name is three capital letters or digits")
    fields = [_as_field(v) for v in values]
    if name == "MSH":
        enc = Encoding()
        fields = [(((enc.field,),),), (((enc.characters,),),), *fields]
    while fields and not fields[-1]:
        fields.pop()
    return Segment(name, tuple(fields))


def placed(name: str, values: Mapping[int, Value]) -> Segment:
    """A segment from its fields by number (`{1: "1", 25: "F"}`); the others are empty."""
    if not values:
        return segment(name)
    last = max(values)
    return segment(name, *(values.get(number) for number in range(1, last + 1)))


def timestamp(moment: datetime) -> str:
    """`YYYYMMDDHHMMSS+ZZZZ`; a time without a zone is taken as UTC."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    offset = moment.utcoffset() or timedelta(0)
    minutes = int(offset.total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    minutes = abs(minutes)
    return moment.strftime("%Y%m%d%H%M%S") + f"{sign}{minutes // 60:02d}{minutes % 60:02d}"


def hl7_date(value: str | date) -> str:
    """An ISO date (`1961-02-03`) as `19610203`; "" stays ""."""
    if isinstance(value, date):
        return value.strftime("%Y%m%d")
    return value.replace("-", "")[:8] if value else ""


def read_timestamp(value: str, default_zone: timezone | None = None) -> datetime | None:
    """A `DTM` as a time. Without an offset it is in `default_zone` (UTC when none). None
    when it is not a time."""
    text = value.strip()
    found = _TIMESTAMP.match(text)
    if not found:
        return None
    year, month, day, hour, minute, second, _fraction, offset = found.groups()
    try:
        moment = datetime(
            int(year),
            int(month or 1),
            int(day or 1),
            int(hour or 0),
            int(minute or 0),
            int(second or 0),
        )
    except ValueError:
        return None
    if offset:
        sign = 1 if offset[0] == "+" else -1
        delta = timedelta(hours=int(offset[1:3]), minutes=int(offset[3:5]))
        return moment.replace(tzinfo=timezone(sign * delta))
    return moment.replace(tzinfo=default_zone or UTC)


def read_date(value: str) -> str:
    """A `DT` or the date of a `DTM` as an ISO date; "" when it is not a full date."""
    text = value.strip()[:8]
    if len(text) != 8 or not text.isdigit():
        return ""
    try:
        return date(int(text[:4]), int(text[4:6]), int(text[6:8])).isoformat()
    except ValueError:
        return ""


@dataclass(frozen=True, slots=True)
class Party:
    """Who sends and who receives (`MSH-3` to `MSH-6`)."""

    sending_application: str = "CONNECT"
    sending_facility: str = ""
    receiving_application: str = ""
    receiving_facility: str = ""
    processing_id: str = "P"
    """`P` production, `T` training, `D` debugging."""

    @classmethod
    def of(cls, settings: Mapping[str, object]) -> Party:
        def text(name: str, default: str = "") -> str:
            value = settings.get(name)
            return str(value).strip()[:180] if isinstance(value, str) and value.strip() else default

        processing = text("processing_id", "P").upper()
        return cls(
            sending_application=text("sending_application", "CONNECT"),
            sending_facility=text("sending_facility"),
            receiving_application=text("receiving_application"),
            receiving_facility=text("receiving_facility"),
            processing_id=processing if processing in ("P", "T", "D") else "P",
        )


def header(
    party: Party,
    *,
    message_type: str,
    trigger: str,
    structure: str,
    control_id: str,
    at: datetime,
) -> Segment:
    return segment(
        "MSH",
        party.sending_application,
        party.sending_facility,
        party.receiving_application,
        party.receiving_facility,
        timestamp(at),
        "",
        [message_type, trigger, structure],
        control_id,
        party.processing_id,
        VERSION,
    )


def build(segments: Sequence[Segment]) -> str:
    return Message(tuple(segments)).encode()


# ---- acknowledgements -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Ack:
    code: str
    """`AA`, `AE`, `AR` (or the commit codes `CA`, `CE`, `CR`)."""
    control_id: str
    """`MSA-2`: the control id of the message it answers."""
    text: str = ""

    @property
    def accepted(self) -> bool:
        return self.code in ACCEPTED

    @property
    def refused(self) -> bool:
        return self.code in REFUSED


def acknowledge(
    message: Message,
    code: AckCode,
    *,
    control_id: str,
    at: datetime,
    text: str = "",
) -> str:
    """The `ACK` answering `message`, sent back to whoever sent it."""
    msh = message.msh
    segments = [
        segment(
            "MSH",
            msh.value(5) or "CONNECT",
            msh.value(6),
            msh.value(3),
            msh.value(4),
            timestamp(at),
            "",
            ["ACK", message.trigger, "ACK"],
            control_id,
            msh.value(11) or "P",
            message.version or VERSION,
        ),
        segment("MSA", code, message.control_id, text[:80]),
    ]
    if code not in ACCEPTED and text:
        severity = "E"
        segments.append(
            segment(
                "ERR",
                "",
                "",
                ["207", "Application internal error", "HL70357"],
                severity,
                "",
                "",
                "",
                text[:250],
            )
        )
    return build(segments)


def refuse_unreadable(raw: str, *, control_id: str, at: datetime, text: str) -> str:
    """An `ACK` with `AR` for text that could not be read as a message: the control id it
    answers is taken from the first line when one can be found."""
    answered = ""
    first = raw.lstrip().split("\r", 1)[0].split("\n", 1)[0]
    if first.startswith("MSH") and len(first) > 4:
        parts = first.split(first[3])
        answered = parts[9] if len(parts) > 9 else ""
    return build(
        [
            segment(
                "MSH",
                "CONNECT",
                "",
                "",
                "",
                timestamp(at),
                "",
                ["ACK", "", "ACK"],
                control_id,
                "P",
                VERSION,
            ),
            segment("MSA", "AR", answered[:199], text[:80]),
        ]
    )


def read_ack(raw: str) -> Ack:
    """The answer of a partner to a message sent. `Hl7Problem` when it is not an `ACK` with
    an `MSA` segment."""
    message = parse(raw)
    msa = message.first("MSA")
    if msa is None:
        raise Hl7Problem("the answer has no MSA segment")
    code = msa.value(1).upper()
    if code not in ACK_CODES:
        raise Hl7Problem("the answer's acknowledgement code is not one HL7 defines")
    err = message.first("ERR")
    words = msa.value(3) or (err.value(8) if err else "") or (err.value(3, 2) if err else "")
    return Ack(code=code, control_id=msa.value(2), text=words[:300])
