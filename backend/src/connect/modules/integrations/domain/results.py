"""Results a lab or a health system sent for a patient (an `ORU` message), or a person typed,
an HL7 connection's settings, and the log of acknowledgements.

A result belongs to a contact and, when the outside system named an order the client sent
it, to that order. What it says (the test, each observation, the notes) is sealed where it
is stored. A corrected result does not change the earlier one: it is kept as a new result
that replaces it, so both stay. A result is never deleted.

An HL7 connection's settings are plain values (`clean_settings` refuses a secret): how it is
reached (`mllp` over TCP, or `https`), the names in `MSH`, the zone of times without an
offset, which people's records go out, and what a booking from the feed is made with.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from typing import Any, Literal, get_args
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from connect.modules.integrations.domain.hl7_records import Observation, ResultFacts
from connect.modules.integrations.domain.records import clean_text
from connect.platform.common.errors import ValidationError

ResultStatus = Literal["preliminary", "final", "corrected", "cancelled"]
RESULT_STATUSES: tuple[ResultStatus, ...] = get_args(ResultStatus)
ResultSource = Literal["feed", "person"]
AckDirection = Literal["in", "out"]
"""`in`: an acknowledgement a partner sent for a message the client sent; `out`: one the
client sent for a message it received."""
Transport = Literal["mllp", "https"]
TRANSPORTS: tuple[Transport, ...] = get_args(Transport)
SendScope = Literal["linked", "all"]
SEND_SCOPES: tuple[SendScope, ...] = get_args(SendScope)
UpdatePeople = Literal["linked", "confirm_each"]
UPDATE_PEOPLE: tuple[UpdatePeople, ...] = get_args(UpdatePeople)
MODES = ("in_person", "delivery", "phone", "video")
HL7_ADAPTER = "hl7"
MAX_OBSERVATIONS = 200
MAX_NOTE = 2000


@dataclass(frozen=True, slots=True)
class Result:
    id: UUID
    tenant_id: UUID
    contact_id: UUID
    status: ResultStatus
    facts: ResultFacts
    """The test, what was found and the notes. Sealed where it is stored."""
    source: ResultSource
    created_at: datetime
    order_id: UUID | None = None
    connection_id: UUID | None = None
    inbound_id: UUID | None = None
    replaces_id: UUID | None = None
    """The earlier result of the same test this one corrects."""
    created_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class AckRecord:
    id: UUID
    tenant_id: UUID
    connection_id: UUID
    direction: AckDirection
    code: str
    """`AA`, `AE`, `AR` (`CA`, `CE`, `CR`), or "" when no answer could be read."""
    control_id: str
    """The control id of the message it answers."""
    at: datetime
    message_id: UUID | None = None
    text: str = ""
    raw: str = ""
    """The acknowledgement as sent or received. Sealed where it is stored."""


@dataclass(frozen=True, slots=True)
class Hl7Settings:
    transport: Transport = "mllp"
    host: str = ""
    port: int = 0
    tls: bool = True
    url: str = ""
    listen_port: int = 0
    """The port the client listens on for this partner's messages (MLLP); 0: none."""
    time_zone: str = "UTC"
    send_scope: SendScope = "linked"
    """`linked`: only the records of people the partner sent in; `all`: every person."""
    confirm_matches: bool = True
    """A person on file matched by identifiers (not yet by the partner's own id) is
    confirmed by a person before anything is applied."""
    update_people: UpdatePeople = "linked"
    """`linked`: a person's details are updated from the feed once their match was
    confirmed; `confirm_each`: every change waits for a person."""
    resource_id: UUID | None = None
    """The resource an appointment from the feed is booked with; none: it is a request a
    person books."""
    appointment_type_id: UUID | None = None
    appointment_mode: str = "in_person"
    appointment_minutes: int = 30
    extra: Mapping[str, Any] = field(default_factory=dict[str, Any])

    @property
    def zone(self) -> tzinfo:
        try:
            return ZoneInfo(self.time_zone)
        except ZoneInfoNotFoundError, ValueError:
            return UTC

    def fixed_zone(self, at: datetime) -> timezone:
        """The zone as a fixed offset on that day, for reading times without one."""
        offset = at.astimezone(self.zone).utcoffset() or timedelta(0)
        return timezone(offset)


def _text(settings: Mapping[str, Any], name: str, default: str = "") -> str:
    value = settings.get(name, default)
    return str(value).strip() if value is not None else default


def _int(settings: Mapping[str, Any], name: str, default: int, low: int, high: int) -> int:
    value = settings.get(name, default)
    if value in (None, ""):
        return default
    try:
        number = int(str(value))
    except ValueError:
        raise ValidationError(f"the setting {name} is a whole number") from None
    if number < low or number > high:
        raise ValidationError(f"the setting {name} is from {low} to {high}")
    return number


def _bool(settings: Mapping[str, Any], name: str, default: bool) -> bool:
    value = settings.get(name, default)
    if isinstance(value, bool):
        return value
    if str(value).strip().lower() in ("true", "yes", "1"):
        return True
    if str(value).strip().lower() in ("false", "no", "0", ""):
        return False
    raise ValidationError(f"the setting {name} is true or false")


def _uuid(settings: Mapping[str, Any], name: str) -> UUID | None:
    value = _text(settings, name)
    if not value:
        return None
    try:
        return UUID(value)
    except ValueError:
        raise ValidationError(f"the setting {name} is an id") from None


def _choice[T: str](
    settings: Mapping[str, Any], name: str, options: tuple[T, ...], default: T
) -> T:
    value = _text(settings, name, default) or default
    for option in options:
        if option == value:
            return option
    raise ValidationError(f"the setting {name} is one of " + ", ".join(options))


def hl7_settings(settings: Mapping[str, Any]) -> Hl7Settings:
    """Read and check an HL7 connection's settings. A wrong one is refused in words."""
    transport: Transport = _choice(settings, "transport", TRANSPORTS, TRANSPORTS[0])
    host = _text(settings, "host")
    url = _text(settings, "url")
    if host and (len(host) > 253 or any(c in host for c in " /:@")):
        raise ValidationError("the setting host is a host name or address, without a port")
    if url and not url.startswith("https://"):
        raise ValidationError("the setting url starts with https://")
    zone_name = _text(settings, "time_zone", "UTC") or "UTC"
    try:
        ZoneInfo(zone_name)
    except ZoneInfoNotFoundError, ValueError:
        raise ValidationError(
            "the setting time_zone is a time zone such as America/Chicago"
        ) from None
    mode = _text(settings, "appointment_mode", "in_person") or "in_person"
    if mode not in MODES:
        raise ValidationError("the setting appointment_mode is one of " + ", ".join(MODES))
    return Hl7Settings(
        transport=transport,
        host=host,
        port=_int(settings, "port", 0, 0, 65535),
        tls=_bool(settings, "tls", True),
        url=url[:500],
        listen_port=_int(settings, "listen_port", 0, 0, 65535),
        time_zone=zone_name,
        send_scope=_choice(settings, "send_scope", SEND_SCOPES, SEND_SCOPES[0]),
        confirm_matches=_bool(settings, "confirm_matches", True),
        update_people=_choice(settings, "update_people", UPDATE_PEOPLE, UPDATE_PEOPLE[0]),
        resource_id=_uuid(settings, "resource_id"),
        appointment_type_id=_uuid(settings, "appointment_type_id"),
        appointment_mode=mode,
        appointment_minutes=_int(settings, "appointment_minutes", 30, 5, 1440),
        extra=dict(settings),
    )


def clean_result(facts: ResultFacts) -> ResultFacts:
    """A result typed by a person: a test name, at most 200 observations, each with a name
    and a value."""
    name = clean_text(facts.test_name, limit=200, what="the test", required=True)
    if len(facts.observations) > MAX_OBSERVATIONS:
        raise ValidationError(f"a result has at most {MAX_OBSERVATIONS} observations")
    observations: list[Observation] = []
    for item in facts.observations:
        observations.append(
            Observation(
                code=clean_text(item.code, limit=60, what="an observation's code"),
                name=clean_text(item.name, limit=200, what="an observation", required=True),
                value=clean_text(item.value, limit=2000, what="a value", required=True),
                value_type=clean_text(item.value_type, limit=3, what="a value type"),
                units=clean_text(item.units, limit=40, what="the units"),
                reference_range=clean_text(item.reference_range, limit=60, what="a range"),
                flag=clean_text(item.flag, limit=5, what="a flag"),
                status=clean_text(item.status, limit=1, what="a status"),
                observed_at=item.observed_at,
            )
        )
    if facts.status not in RESULT_STATUSES:
        raise ValidationError("a result is preliminary, final, corrected or cancelled")
    return ResultFacts(
        external_id=clean_text(facts.external_id, limit=120, what="an outside id"),
        placer_order=clean_text(facts.placer_order, limit=120, what="an order number"),
        filler_order=clean_text(facts.filler_order, limit=120, what="a lab's number"),
        test_code=clean_text(facts.test_code, limit=60, what="the test code"),
        test_name=name,
        status=facts.status,
        observed_at=facts.observed_at,
        reported_at=facts.reported_at,
        observations=tuple(observations),
        notes=tuple(
            clean_text(note, limit=MAX_NOTE, what="a note") for note in facts.notes if note.strip()
        ),
    )
