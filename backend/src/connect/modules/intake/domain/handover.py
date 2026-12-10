"""What the hand-over did in the client's own order system, kept on the order for the
"What was done in your order system" card.

Kept with the order's details (sealed with them), beside the order's id in that system. It
names no patient: whether the patient was found or created, the order's id and address
there, how many documents went, and whether the order read back the same, with the names
of the fields that differed (never their values).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields, is_dataclass
from typing import Literal, cast

PatientDone = Literal["found", "created", ""]

READ_BACK_LABEL: dict[str, str] = {
    "first_name": "Patient first name",
    "last_name": "Patient last name",
    "birth_date": "Date of birth",
    "member_id": "Member ID",
    "payer_id": "Payer",
    "physician_npi": "Ordering doctor NPI",
    "lines": "Items",
    "authorization_number": "Authorization number",
    "same_or_similar": "Same or Similar",
}
"""The fields of an order read back from the client's system, by name, as a person reads
them."""


@dataclass(frozen=True, slots=True)
class HandoverRecord:
    at: str
    """ISO time the order was read back."""
    external_id: str = ""
    """The order's id in the client's system."""
    url: str = ""
    """The order's page there, when the connector knows its address."""
    patient: PatientDone = ""
    """Whether the patient was found or created there. Empty when the connector does not
    say."""
    documents_attached: int | None = None
    """None when the connector does not say."""
    already_entered: bool = False
    """The order was already there under our key, so nothing new was made."""
    matched: bool = True
    """The order read back the same as was sent."""
    differences: tuple[str, ...] = ()
    """The fields that read back differently, as `READ_BACK_LABEL` names them."""


def compared(order: object) -> dict[str, object]:
    """The fields of an order (a dataclass) that a read-back compares, by name. Fields the
    compare leaves out (the files attached) are left out here too."""
    if not is_dataclass(order) or isinstance(order, type):
        return {}
    return {item.name: getattr(order, item.name) for item in fields(order) if item.compare}


def read_back_differences(sent: object, back: object) -> tuple[str, ...]:
    """The names of the fields that differ between the order sent and the one read back,
    in the order of `READ_BACK_LABEL`. A field outside it is named by its own name."""
    one, two = compared(sent), compared(back)
    names = [name for name in READ_BACK_LABEL if name in one or name in two]
    names += [name for name in sorted(set(one) | set(two)) if name not in READ_BACK_LABEL]
    return tuple(
        READ_BACK_LABEL.get(name, name) for name in names if one.get(name) != two.get(name)
    )


def handover_from(data: object) -> HandoverRecord | None:
    """A kept record as it reads back from JSON. None when there is none or it is not one."""
    if not isinstance(data, Mapping):
        return None
    raw = cast(Mapping[str, object], data)
    at = raw.get("at")
    if not isinstance(at, str) or not at:
        return None
    patient = raw.get("patient")
    documents = raw.get("documents_attached")
    differences = raw.get("differences")
    return HandoverRecord(
        at=at,
        external_id=str(raw.get("external_id") or ""),
        url=str(raw.get("url") or ""),
        patient="found" if patient == "found" else "created" if patient == "created" else "",
        documents_attached=documents
        if isinstance(documents, int) and not isinstance(documents, bool)
        else None,
        already_entered=raw.get("already_entered") is True,
        matched=raw.get("matched") is not False,
        differences=tuple(str(name) for name in cast(Sequence[object], differences))
        if isinstance(differences, (list, tuple))
        else (),
    )
