"""What an HL7 version 2 message says about a person, an appointment, a result or charges,
and the messages written from the client's own records, as pure code.

Read: `ADT` `A04`, `A08`, `A28`, `A31` name a person (`PID`); `SIU` `S12` to `S15` an
appointment booked, moved, changed or cancelled (`SCH`, `AIS`, `AIG`, `AIL`, `AIP`); `ORU`
`R01` results (`OBR` with its `OBX` and `NTE`). Values are taken only where the standard
puts them; nothing is guessed, and what is missing stays "".

Written: `ADT^A04` (a person added) and `ADT^A08` (changed), `SIU^S12` to `S15`, `ORU^R01`
and `DFT^P03` (the charges of a delivered order), each with `MSH`, the person's `PID` and
the segments of its kind. The client's own id of the person is `PID-3` with the type `PI`;
the partner's own id, when the partner sent the person in, is a second `PID-3` with `MR`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from connect.modules.integrations.domain.hl7 import (
    Message,
    Party,
    Repeat,
    Segment,
    build,
    header,
    hl7_date,
    placed,
    read_date,
    read_timestamp,
    segment,
    timestamp,
)

PREFIX = "hl7."
"""Every HL7 message kind starts so: `hl7.adt.a04`, `hl7.siu.s12`, `hl7.oru.r01`."""
ADT_TAKEN: frozenset[str] = frozenset({"A04", "A08", "A28", "A31"})
SIU_TAKEN: frozenset[str] = frozenset({"S12", "S13", "S14", "S15"})
ORU_TAKEN: frozenset[str] = frozenset({"R01"})
GENDERS: Mapping[str, str] = {"M": "M", "F": "F", "O": "O"}
"""HL7 administrative sex to the client's gender codes; `U`, `A`, `N` are left blank."""
RESULT_STATUS: Mapping[str, str] = {
    "F": "final",
    "C": "corrected",
    "X": "cancelled",
    "P": "preliminary",
    "A": "preliminary",
    "R": "preliminary",
    "I": "preliminary",
    "S": "preliminary",
}
RESULT_CODE: Mapping[str, str] = {
    "final": "F",
    "corrected": "C",
    "cancelled": "X",
    "preliminary": "P",
}
SIU_STATUS: Mapping[str, str] = {
    "requested": "Pending",
    "booked": "Booked",
    "confirmed": "Booked",
    "en_route": "Started",
    "done": "Complete",
    "cancelled": "Cancelled",
    "no_show": "Noshow",
    "rescheduled": "Cancelled",
}
MINUTE_UNITS: Mapping[str, int] = {"MIN": 1, "M": 1, "S": 0, "H": 60, "HR": 60, "D": 1440}


def kind_of(message: Message) -> str:
    """`hl7.adt.a04`; `hl7.unknown` when the type is missing or not plain letters."""
    kind, trigger = message.message_type.lower(), message.trigger.lower()
    if not (kind.isalnum() and kind.isascii()) or not (trigger.isalnum() and trigger.isascii()):
        return f"{PREFIX}unknown"
    return f"{PREFIX}{kind}.{trigger}"[:60]


def taken(message: Message) -> bool:
    kind, trigger = message.message_type, message.trigger
    return (
        (kind == "ADT" and trigger in ADT_TAKEN)
        or (kind == "SIU" and trigger in SIU_TAKEN)
        or (kind == "ORU" and trigger in ORU_TAKEN)
    )


# ---- reading ----------------------------------------------------------------------------


def _number(rep: Sequence[str]) -> str:
    def at(i: int) -> str:
        return rep[i].strip() if len(rep) > i else ""

    if at(0):
        return at(0)
    return (at(5) + at(6)).strip()


def read_person(message: Message) -> dict[str, str]:
    """The person a message names (`PID`), with the contact fields' names. `external_id` is
    the partner's own id: the `MR` identifier of `PID-3`, else its first."""
    pid = message.first("PID")
    if pid is None:
        return {}
    external = ""
    for rep in range(1, pid.repetitions(3) + 1):
        value = pid.value(3, 1, rep=rep)
        if value and (pid.value(3, 5, rep=rep).upper() == "MR" or not external):
            external = value
            if pid.value(3, 5, rep=rep).upper() == "MR":
                break
    values = {
        "external_id": external,
        "last_name": pid.value(5, 1),
        "first_name": pid.value(5, 2),
        "middle_name": pid.value(5, 3),
        "dob": read_date(pid.value(7)),
        "gender": GENDERS.get(pid.value(8).upper(), ""),
        "address": pid.value(11, 1),
        "address2": pid.value(11, 2),
        "city": pid.value(11, 3),
        "state": pid.value(11, 4),
        "zip": pid.value(11, 5),
    }
    for rep in range(1, pid.repetitions(13) + 1):
        parts = pid.components(13, rep)
        use = parts[1].upper() if len(parts) > 1 else ""
        equipment = parts[2].upper() if len(parts) > 2 else ""
        if use == "NET" or equipment in ("INTERNET", "X.400"):
            email = parts[3] if len(parts) > 3 and parts[3] else (parts[0] if parts else "")
            values.setdefault("email", email.strip())
        elif equipment == "CP":
            values.setdefault("mobile", _number(parts))
        else:
            values.setdefault("phone", _number(parts))
    return {k: " ".join(v.split()) for k, v in values.items() if v and v.strip()}


@dataclass(frozen=True, slots=True)
class AppointmentFacts:
    """What an `SIU` message says of one appointment."""

    event: str
    """`S12` booked, `S13` moved, `S14` changed, `S15` cancelled."""
    external_id: str
    """The partner's own id of the appointment: the filler's (`SCH-2`), else the
    placer's (`SCH-1`)."""
    starts_at: datetime | None
    minutes: int
    reason: str = ""
    kind: str = ""
    status: str = ""
    resources: tuple[str, ...] = ()
    """The partner's own ids of the people, groups and places it is with."""


def _minutes(value: str, units: str) -> int:
    try:
        amount = float(value)
    except ValueError:
        return 0
    unit = (units or "MIN").upper()
    if unit == "S":
        return max(0, round(amount / 60))
    return max(0, round(amount * MINUTE_UNITS.get(unit, 0)))


def read_appointment(message: Message, zone: timezone | None = None) -> AppointmentFacts:
    """A time without an offset is read in `zone` (the connection's), else UTC."""
    sch = message.first("SCH")
    external = ""
    starts: datetime | None = None
    minutes = 0
    reason = kind = status = ""
    if sch is not None:
        external = sch.value(2) or sch.value(1)
        starts = read_timestamp(sch.value(11, 4), zone)
        minutes = _minutes(sch.value(9), sch.value(10, 1))
        reason = sch.value(7, 2) or sch.value(7, 1) or sch.value(6, 2) or sch.value(6, 1)
        kind = sch.value(8, 2) or sch.value(8, 1)
        status = sch.value(25, 1)
        if minutes == 0 and starts is not None:
            ends = read_timestamp(sch.value(11, 5), zone)
            if ends is not None and ends > starts:
                minutes = int((ends - starts).total_seconds() // 60)
    resources: list[str] = []
    for name, start_field, id_field in (("AIS", 4, 0), ("AIG", 8, 3), ("AIL", 6, 3), ("AIP", 6, 3)):
        for found in message.all(name):
            if starts is None:
                starts = read_timestamp(found.value(start_field), zone)
            if minutes == 0:
                duration, unit = (
                    (found.value(7), found.value(8, 1))
                    if name == "AIS"
                    else (found.value(start_field + 3), found.value(start_field + 4, 1))
                )
                minutes = _minutes(duration, unit)
            if id_field and (resource := found.value(id_field)):
                resources.append(f"{name}:{resource}")
            if name == "AIS" and not kind:
                kind = found.value(3, 2) or found.value(3, 1)
    return AppointmentFacts(
        event=message.trigger,
        external_id=external,
        starts_at=starts,
        minutes=minutes,
        reason=" ".join(reason.split())[:200],
        kind=" ".join(kind.split())[:120],
        status=status,
        resources=tuple(dict.fromkeys(resources)),
    )


@dataclass(frozen=True, slots=True)
class Observation:
    code: str
    name: str
    value: str
    value_type: str = ""
    units: str = ""
    reference_range: str = ""
    flag: str = ""
    """`H` high, `L` low, `A` abnormal, `N` normal..."""
    status: str = ""
    observed_at: str = ""
    """ISO time, or ""."""


@dataclass(frozen=True, slots=True)
class ResultFacts:
    """One ordered test and what was found (`OBR` and its `OBX`)."""

    external_id: str
    """The partner's own id of the result: the filler order number, else the placer's."""
    placer_order: str
    filler_order: str
    test_code: str
    test_name: str
    status: str
    """`final`, `preliminary`, `corrected` or `cancelled`."""
    observed_at: datetime | None
    reported_at: datetime | None
    observations: tuple[Observation, ...] = ()
    notes: tuple[str, ...] = ()


def _value(obx: Segment) -> str:
    kind = obx.value(2).upper()
    reps = [obx.components(5, rep) for rep in range(1, obx.repetitions(5) + 1)]
    texts: list[str] = []
    for parts in reps:
        if kind in ("CE", "CWE", "CNE") and len(parts) > 1 and parts[1]:
            texts.append(parts[1])
        elif kind == "SN":
            texts.append("".join(parts))
        else:
            texts.append(" ".join(p for p in parts if p))
    return " ".join(" ".join(texts).split())[:2000]


def read_results(message: Message, zone: timezone | None = None) -> list[ResultFacts]:
    """Each `OBR` with its `OBX` and `NTE`, in order. An order number the `OBR` does not
    give is taken from the `ORC` just before it."""
    orders: list[Segment | None] = []
    current: Segment | None = None
    for part in message.segments:
        if part.name == "ORC":
            current = part
        elif part.name == "OBR":
            orders.append(current)
            current = None
    found: list[ResultFacts] = []
    for number, group in enumerate(message.groups("OBR"), start=1):
        obr = group[0]
        orc = orders[number - 1] if number <= len(orders) else None
        placer = obr.value(2) or (orc.value(2) if orc else "")
        filler = obr.value(3) or (orc.value(3) if orc else "")
        observations: list[Observation] = []
        notes: list[str] = []
        for part in group[1:]:
            if part.name == "OBX":
                moment = read_timestamp(part.value(14), zone)
                observations.append(
                    Observation(
                        code=part.value(3, 1)[:60],
                        name=(part.value(3, 2) or part.value(3, 1))[:200],
                        value=_value(part),
                        value_type=part.value(2)[:3],
                        units=(part.value(6, 1) or part.value(6, 2))[:40],
                        reference_range=part.value(7)[:60],
                        flag=part.value(8)[:5],
                        status=part.value(11)[:1],
                        observed_at=moment.isoformat() if moment else "",
                    )
                )
            elif part.name == "NTE":
                text = " ".join(part.value(3, rep=rep) for rep in range(1, part.repetitions(3) + 1))
                if text.strip():
                    notes.append(" ".join(text.split())[:2000])
        found.append(
            ResultFacts(
                external_id=filler or placer or f"{message.control_id}-{number}",
                placer_order=placer[:120],
                filler_order=filler[:120],
                test_code=obr.value(4, 1)[:60],
                test_name=(obr.value(4, 2) or obr.value(4, 1))[:200],
                status=RESULT_STATUS.get(obr.value(25).upper(), "final"),
                observed_at=read_timestamp(obr.value(7), zone),
                reported_at=read_timestamp(obr.value(22), zone),
                observations=tuple(observations),
                notes=tuple(notes),
            )
        )
    return found


# ---- writing ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PersonOut:
    """The person a message is about, as the client has them."""

    contact_id: str
    values: Mapping[str, str]
    """The contact's fields: names, `dob` (ISO), `gender`, phones, `email`, the address."""
    partner_id: str = ""
    """The partner's own id of the person, when it sent the person in."""


def pid(person: PersonOut, party: Party) -> Segment:
    v = person.values
    ids: list[str | Sequence[str]] = [
        [person.contact_id, "", "", party.sending_application or "CONNECT", "PI"]
    ]
    if person.partner_id:
        ids.append([person.partner_id, "", "", party.receiving_application, "MR"])
    phones: list[str | Sequence[str]] = []
    if v.get("phone"):
        phones.append([v["phone"], "PRN", "PH"])
    if v.get("mobile"):
        phones.append([v["mobile"], "PRN", "CP"])
    if v.get("email"):
        phones.append(["", "NET", "Internet", v["email"]])
    return segment(
        "PID",
        "1",
        "",
        Repeat(tuple(ids)),
        "",
        [v.get("last_name", ""), v.get("first_name", ""), v.get("middle_name", "")],
        "",
        hl7_date(v.get("dob", "")),
        v.get("gender", "") if v.get("gender", "") in ("M", "F", "O") else "U",
        "",
        "",
        [
            v.get("address", ""),
            v.get("address2", ""),
            v.get("city", ""),
            v.get("state", ""),
            v.get("zip", ""),
        ],
        "",
        Repeat(tuple(phones)),
    )


def adt_message(
    party: Party, *, event: str, control_id: str, at: datetime, person: PersonOut
) -> str:
    """`ADT^A04` (added) or `ADT^A08` (changed)."""
    return build(
        [
            header(
                party,
                message_type="ADT",
                trigger=event,
                structure="ADT_A01",
                control_id=control_id,
                at=at,
            ),
            segment("EVN", "", timestamp(at)),
            pid(person, party),
            segment("PV1", "1", "N"),
        ]
    )


@dataclass(frozen=True, slots=True)
class AppointmentOut:
    appointment_id: str
    starts_at: datetime
    minutes: int
    status: str
    """The client's own status (`booked`, `cancelled`...)."""
    partner_id: str = ""
    purpose: str = ""
    kind: str = ""
    resource_id: str = ""
    resource_name: str = ""


def siu_message(
    party: Party,
    *,
    event: str,
    control_id: str,
    at: datetime,
    appointment: AppointmentOut,
    person: PersonOut,
) -> str:
    """`SIU^S12` (booked), `S13` (moved), `S14` (changed) or `S15` (cancelled)."""
    a = appointment
    ends = a.starts_at + timedelta(minutes=a.minutes)
    segments = [
        header(
            party,
            message_type="SIU",
            trigger=event,
            structure="SIU_S12",
            control_id=control_id,
            at=at,
        ),
        placed(
            "SCH",
            {
                1: [a.appointment_id, party.sending_application],
                2: [a.partner_id, party.receiving_application] if a.partner_id else "",
                6: ["", a.purpose] if a.purpose else "",
                7: ["", a.purpose] if a.purpose else "",
                8: ["", a.kind] if a.kind else "",
                9: str(a.minutes),
                10: "MIN",
                11: ["", "", "", timestamp(a.starts_at), timestamp(ends)],
                25: SIU_STATUS.get(a.status, "Booked"),
            },
        ),
        pid(person, party),
        segment("RGS", "1"),
        placed(
            "AIS",
            {
                1: "1",
                3: ["", a.kind or a.purpose or "Appointment"],
                4: timestamp(a.starts_at),
                7: str(a.minutes),
                8: "MIN",
            },
        ),
    ]
    if a.resource_id:
        segments.append(
            placed(
                "AIG",
                {
                    1: "1",
                    3: [a.resource_id, a.resource_name],
                    8: timestamp(a.starts_at),
                    11: str(a.minutes),
                    12: "MIN",
                },
            )
        )
    return build(segments)


def oru_message(
    party: Party,
    *,
    control_id: str,
    at: datetime,
    result: ResultFacts,
    result_id: str,
    person: PersonOut,
) -> str:
    """`ORU^R01` with one `OBR` and its `OBX` and `NTE`."""
    r = result
    code = RESULT_CODE.get(r.status, "F")
    segments = [
        header(
            party,
            message_type="ORU",
            trigger="R01",
            structure="ORU_R01",
            control_id=control_id,
            at=at,
        ),
        pid(person, party),
        segment("ORC", "RE", r.placer_order, [result_id, party.sending_application]),
        placed(
            "OBR",
            {
                1: "1",
                2: r.placer_order,
                3: [result_id, party.sending_application],
                4: [r.test_code, r.test_name],
                7: timestamp(r.observed_at) if r.observed_at else "",
                22: timestamp(r.reported_at or at),
                25: code,
            },
        ),
    ]
    for number, o in enumerate(r.observations, start=1):
        segments.append(
            placed(
                "OBX",
                {
                    1: str(number),
                    2: o.value_type or ("NM" if _numeric(o.value) else "ST"),
                    3: [o.code, o.name],
                    5: o.value,
                    6: o.units,
                    7: o.reference_range,
                    8: o.flag,
                    11: o.status or code,
                },
            )
        )
    for number, note in enumerate(r.notes, start=1):
        segments.append(segment("NTE", str(number), "", note))
    return build(segments)


def _numeric(value: str) -> bool:
    try:
        float(value)
    except ValueError:
        return False
    return True


@dataclass(frozen=True, slots=True)
class ChargeOut:
    charge_id: str
    code: str
    units: int
    amount_cents: int
    service_from: str
    """ISO date."""
    modifiers: tuple[str, ...] = ()
    currency: str = "USD"


@dataclass(frozen=True, slots=True)
class ChargesOut:
    order_id: str
    order_number: str
    charges: tuple[ChargeOut, ...] = field(default_factory=tuple[ChargeOut, ...])


def _money(cents: int, currency: str) -> list[str]:
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return [f"{sign}{cents // 100}.{cents % 100:02d}", currency or "USD"]


def dft_message(
    party: Party,
    *,
    control_id: str,
    at: datetime,
    person: PersonOut,
    charges: ChargesOut,
) -> str:
    """`DFT^P03`: one `FT1` per charge of the order, coded with HCPCS."""
    segments = [
        header(
            party,
            message_type="DFT",
            trigger="P03",
            structure="DFT_P03",
            control_id=control_id,
            at=at,
        ),
        segment("EVN", "P03", timestamp(at)),
        pid(person, party),
    ]
    for number, c in enumerate(charges.charges, start=1):
        unit = c.amount_cents // c.units if c.units else c.amount_cents
        segments.append(
            placed(
                "FT1",
                {
                    1: str(number),
                    2: c.charge_id,
                    4: hl7_date(c.service_from),
                    5: timestamp(at),
                    6: "CG",
                    7: [c.code, "", "HCPCS"],
                    10: str(c.units),
                    11: _money(c.amount_cents, c.currency),
                    12: _money(unit, c.currency),
                    23: [charges.order_number, party.sending_application],
                    25: [c.code, "", "HCPCS"],
                    26: Repeat(tuple(c.modifiers)),
                },
            )
        )
    return build(segments)
