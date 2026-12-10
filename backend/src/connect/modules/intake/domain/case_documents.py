"""An order's Documents tab and the "What is waiting" summary at the top of the case.

The required-documents checklist says, for each document the order's rules ask for,
whether it is present (its pages and the day they came), missing, asked of the doctor
(since when) or expired. The waiting summary gives one line per thing the order waits on:
what, who it waits on, since when, and what Intake does next and when.

Plain functions over the case as kept: nothing here reads or changes storage.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.modules.intake.domain.case import Case, NeedsYou, RuleCheck
from connect.modules.intake.domain.orders import DOCUMENT_LABEL
from connect.modules.intake.domain.queue import AUTH_BY_FAX, AUTH_DOCTOR, REOPENED_WAIT
from connect.modules.intake.domain.workflow import REASON_LABEL

_LABEL: dict[str, str] = {str(key): label for key, label in DOCUMENT_LABEL.items()}

DocumentStatus = Literal["present", "missing", "asked", "expired"]

STATUS_LABEL: dict[DocumentStatus, str] = {
    "present": "Present",
    "missing": "Missing",
    "asked": "Asked of the doctor",
    "expired": "Expired",
}


@dataclass(frozen=True, slots=True)
class PageRef:
    """One page of a document on the order: which fax it is on (None for the order's own
    fax) and its number on that fax."""

    fax_id: UUID | None
    page: int


@dataclass(frozen=True, slots=True)
class ChecklistLine:
    """One required document and where it stands."""

    key: str
    label: str
    status: DocumentStatus
    pages: tuple[PageRef, ...] = ()
    received_at: datetime | None = None
    """When the newest of its pages came in. None when it is not present."""
    asked_at: datetime | None = None
    """When the doctor was asked for it, when Intake knows."""
    detail: str = ""
    hcpcs: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class WaitLine:
    """One thing the order waits on."""

    what: str
    waits_on: str
    since: datetime | None
    next_action: str
    next_at: datetime | None = None


def _asking(case: Case) -> bool:
    """Whether the doctor has been asked and the order still waits for the answer."""
    return bool(case.missing) and case.state not in ("done", "closed")


def _asked_for(label: str, missing: Sequence[str]) -> bool:
    wanted = label.strip().casefold()
    return bool(wanted) and any(wanted in line.casefold() for line in missing)


def checklist(
    case: Case, received: Mapping[UUID | None, datetime], asked_at: datetime | None = None
) -> tuple[ChecklistLine, ...]:
    """Each required document of the order's last qualification, in the rules' order.
    `received` says when each fax came, by its id (None: the order's own fax). A
    requirement a person marked counts as they marked it. Before the first qualification
    there is no checklist."""
    marks = case.marked

    def outcome_of(check: RuleCheck) -> str:
        mark = marks.get(check.id)
        return check.outcome if mark is None else ("pass" if mark else "fail")

    asking = _asking(case)
    lines: list[ChecklistLine] = []
    # A signature older than the rules allow: the prescription it is on has expired.
    expired = [
        check
        for check in case.checks
        if check.kind == "signed_within_days" and outcome_of(check) == "fail"
    ]
    for check in case.checks:
        if check.kind != "document":
            continue
        outcome = outcome_of(check)
        label = check.label or _LABEL.get(check.key, check.key)
        pages = tuple(
            PageRef(document.fax_id, page)
            for document in case.documents
            if document.kind == check.key
            for page in document.pages
        )
        came = [received[ref.fax_id] for ref in pages if ref.fax_id in received]
        if outcome == "pass":
            old = expired if check.key == "prescription" else []
            lines.append(
                ChecklistLine(
                    check.key,
                    label,
                    "expired" if old else "present",
                    pages,
                    max(came) if came else None,
                    detail=old[0].label if old else "",
                    hcpcs=check.hcpcs,
                )
            )
            continue
        asked = asking and _asked_for(label, case.missing)
        lines.append(
            ChecklistLine(
                check.key,
                label,
                "asked" if asked else "missing",
                pages,
                max(came) if came and pages else None,
                asked_at if asked else None,
                detail="Needs a person to look." if outcome == "needs_review" else "",
                hcpcs=check.hcpcs,
            )
        )
    if expired and not any(line.key == "prescription" for line in lines):
        for check in expired:
            lines.append(ChecklistLine(check.key, check.label, "expired", hcpcs=check.hcpcs))
    if asking:
        # What a person added to the request, or a requirement that is not a document.
        known = [line.label for line in lines]
        for index, wanted in enumerate(case.missing):
            if any(_asked_for(label, (wanted,)) for label in known):
                continue
            lines.append(ChecklistLine(f"asked:{index}", wanted, "asked", asked_at=asked_at))
    return tuple(lines)


_WAITS: dict[str, tuple[str, str, str]] = {
    # waiting_for: what, who it waits on, what Intake does next
    "doctor": ("Documents from the doctor", "The doctor's office", "Intake faxes a reminder"),
    "authorization": (
        "A decision on the prior authorization",
        "The payer",
        "Intake checks the status with the payer",
    ),
    AUTH_BY_FAX: (
        "The payer's reply by fax on the prior authorization",
        "The payer",
        "Intake looks for the reply again",
    ),
    AUTH_DOCTOR: (
        "What the payer asked the doctor for",
        "The doctor's office",
        "Intake faxes a reminder",
    ),
    "patient": ("The patient's answer", "The patient", "Intake reminds the patient"),
    "order_confirmed": ("The patient to confirm the order", "The patient", "Intake asks again"),
    "setup": ("The setup to be done", "Your team", "Nothing until someone marks setup as done"),
    "retry": ("Another try at an outside system", "An outside system", "Intake tries again"),
    "process_wait": ("A wait in your process", "Your process", "Your process goes on"),
    "browser_agent": ("A browser agent to finish", "A browser agent", "Intake looks again"),
    "fax": ("A fax to go out", "The fax service", "Intake checks the fax again"),
    REOPENED_WAIT: (
        "A reopened order to be checked again",
        "Your team",
        "Intake checks the order again",
    ),
    "follow_up": ("A follow-up", "Intake", "Intake follows up"),
}


def waiting_lines(
    case: Case,
    items: Sequence[NeedsYou],
    *,
    names: Mapping[UUID, str] | None = None,
    doctor: str = "",
    next_reminder: str = "",
) -> tuple[WaitLine, ...]:
    """One line per thing the order waits on, the oldest first: each open "Needs you" item
    (it waits on a person), then what the order itself waits for. `doctor` names the
    ordering doctor; `next_reminder` is the next planned reminder in words. Empty when
    nothing waits: the order is working, done or closed."""
    names = names or {}
    lines: list[WaitLine] = []
    for item in sorted(items, key=lambda item: item.created_at):
        if item.state != "open":
            continue
        who = names.get(item.assigned_to) if item.assigned_to is not None else None
        lines.append(
            WaitLine(
                what=f"{REASON_LABEL[item.reason]}: {item.detail}"[:300],
                waits_on=who or ("A team member" if item.assigned_to else "A person on your team"),
                since=item.created_at,
                next_action="Nothing happens until a person answers it.",
            )
        )
    if case.shadow and case.state == "needs_person" and not lines:
        lines.append(
            WaitLine(
                "Stopped in shadow: a person approves the next step",
                "A person on your team",
                case.updated_at,
                "Nothing happens until a person approves it.",
            )
        )
    if case.state == "waiting":
        what, who, then = _WAITS.get(
            case.waiting_for, ("Waiting", "Intake", "Intake looks at the order again")
        )
        if case.waiting_for in ("doctor", AUTH_DOCTOR):
            if case.missing:
                what = f"{what}: {'; '.join(case.missing)}"
            if doctor:
                who = f"{who} ({doctor})"
            if next_reminder:
                then = next_reminder
        lines.append(
            WaitLine(
                what=what[:300],
                waits_on=who,
                since=case.step_since or case.updated_at,
                next_action=then,
                next_at=case.wait_until,
            )
        )
    return tuple(lines)
