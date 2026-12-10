"""Who may see a patient's full name and date of birth on a list of orders (W6).

Decided 30 November 2026: the work list and the board show each patient's full name and
date of birth to the people allowed to see them; everyone else, and every wider place (the
live view, overview screens, exports, the doctor fax, patient messages), keeps initials.
Since 1 December 2026 (P29) the permission `intake.patient_identity` alone decides who is
allowed; working orders no longer shows names by itself. The
decision is made on the server, per request, so a browser that may not see a name never
receives one. A list that does show full names writes an audit entry: who, which list,
how many patients and which filters were used. Never a name, a date of birth or a search.
An open list that refreshes is written again only when what it shows changes, or after
`REPEAT_SECONDS`.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from typing import Protocol
from uuid import UUID

from connect.modules.contacts.domain.people import parse_date
from connect.modules.intake.domain.case import Case
from connect.platform.audit import AuditLog, AuditRecord

SHOWN_ACTION = "intake.list.identity_shown"
REPEAT_SECONDS = 15 * 60
"""A list a person keeps open refreshes every few seconds. The same person seeing the same
list with the same filters and the same number of patients is written again only after this
long; any change is written at once."""
_MAX_REMEMBERED = 10_000

_last_written: dict[tuple[UUID, UUID, str], tuple[float, tuple[int, str]]] = {}
"""(tenant, person, list) -> (when, what was shown), for this process. Several processes may
each write once in the window, which errs on the side of more entries, never fewer."""


class IdentityGrants(Protocol):
    """Whether the person's grants allow full patient identity on a list."""

    async def allowed(self, user_id: UUID) -> bool: ...


@dataclass(frozen=True, slots=True)
class PatientIdentity:
    name: str
    """First and last name as read on the order, or empty."""
    dob: str
    """Date of birth as MM/DD/YYYY, or as written when it is not a date, or empty."""

    @property
    def shown(self) -> bool:
        return bool(self.name or self.dob)


def forget_written() -> None:
    """Forget which lists were written, so the next one is written at once. For tests."""
    _last_written.clear()


def us_date(value: str) -> str:
    """A date as MM/DD/YYYY. A value that is not a date is kept as written."""
    iso = parse_date(value)
    if not iso:
        return value.strip()
    return date.fromisoformat(iso).strftime("%m/%d/%Y")


def identity_of(case: Case) -> PatientIdentity:
    """The patient's full name as written on the order (the stored value is folded to
    lower case for matching) and the date of birth as MM/DD/YYYY."""
    name = " ".join(
        part
        for part in (
            case.written("patient_first_name").strip(),
            case.written("patient_last_name").strip(),
        )
        if part
    )
    return PatientIdentity(name=name, dob=us_date(case.value("patient_dob")))


def patients_counted(shown: Iterable[PatientIdentity]) -> int:
    """How many patients a list showed: one per name and date of birth, so two orders for
    the same patient count once. Kept only as a number."""
    return len({(item.name.casefold(), item.dob) for item in shown if item.shown})


class ListIdentity:
    """The check and the audit entry for one signed-in person's lists."""

    def __init__(
        self,
        grants: IdentityGrants,
        audit: AuditLog,
        tenant_id: UUID,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._grants = grants
        self._audit = audit
        self._tenant_id = tenant_id
        self._clock = clock

    async def allowed(self, user_id: UUID) -> bool:
        return await self._grants.allowed(user_id)

    async def shown(
        self, user_id: UUID, list_name: str, patients: int, filters: Iterable[str]
    ) -> None:
        """One entry for one list a person was shown with full names. `filters` are the
        names of the filters used, never their values. Nothing is written when no patient
        was shown in full."""
        if patients <= 0:
            return
        used = ",".join(sorted(set(filters)))
        key = (self._tenant_id, user_id, list_name)
        now = self._clock()
        earlier = _last_written.get(key)
        if (
            earlier is not None
            and earlier[1] == (patients, used)
            and now - earlier[0] < REPEAT_SECONDS
        ):
            return
        if len(_last_written) >= _MAX_REMEMBERED:
            _last_written.clear()
        _last_written[key] = (now, (patients, used))
        await self._audit.record(
            AuditRecord(
                actor_kind="user",
                actor_id=user_id,
                action=SHOWN_ACTION,
                target_type="intake_list",
                target_id=list_name,
                detail={
                    "tenant": str(self._tenant_id),
                    "list": list_name,
                    "patients": patients,
                    "filters": used,
                },
            )
        )
