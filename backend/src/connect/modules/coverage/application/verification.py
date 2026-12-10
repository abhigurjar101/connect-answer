"""The insurance verification note of an eligibility check: its preview, and saving it to
the order the check was made for.

The note is written by code from the check (`domain/verification_note.py`). A person may
change its words before saving; the saved note then says who edited it. It is kept as a
note of kind `insurance_verification` on the record the check was made for: the Intake
case when Intake asked, else the order. The check's history gets a line saying it was
saved, with no patient detail.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from connect.modules.coverage.application.check_ports import PeopleNames, SavedNote
from connect.modules.coverage.domain.checks import Check, CheckState
from connect.modules.coverage.domain.verification_note import (
    MAX_TEXT,
    check_marker,
    edited_by,
    is_edited,
)

INTAKE_CASE = "intake_case"
ORDER = "order"
AI_CHECKER = "Intake (Eligibility Checker)"
"""Who checked, for a check Intake's Eligibility Checker asked."""
SAVABLE: frozenset[CheckState] = frozenset({"complete", "rejected", "payer_error", "needs_person"})
"""States a note may be saved in: an answer, a refusal, or a payer that did not answer."""


@dataclass(frozen=True, slots=True)
class NoteTarget:
    """The record a check's note is saved on, as a type and an id."""

    record_type: str
    record_id: UUID


@dataclass(frozen=True, slots=True)
class VerificationNoteView:
    check_id: UUID
    text: str
    """The note as code writes it."""
    target: NoteTarget | None
    can_save: bool
    why_not: str = ""
    """Why it cannot be saved, when it cannot."""
    saved: SavedNote | None = None
    """The newest note saved from this check, when one was."""
    saved_by: str = ""
    """Who saved it, by name; the AI employee when nobody did."""
    edited: bool = False
    edited_by: str = ""


def note_target(check: Check) -> NoteTarget | None:
    """The Intake case the check was made for, else its order, else none."""
    if check.asked_for_type == INTAKE_CASE and check.asked_for_id is not None:
        return NoteTarget(INTAKE_CASE, check.asked_for_id)
    if check.order_id is not None:
        return NoteTarget(ORDER, check.order_id)
    return None


def why_not_saved(check: Check, target: NoteTarget | None, *, connected: bool) -> str:
    if target is None:
        return "This check is not for an order, so there is no order to save the note to."
    if check.state not in SAVABLE:
        return "The check is not finished. Save the note once the payer has answered."
    if not connected:
        return "Order notes cannot be kept here."
    return ""


def clean_text(text: str) -> str:
    """A note's words as kept: line ends made plain, spaces at line ends dropped."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(line.rstrip() for line in lines).strip()


def too_long(text: str) -> bool:
    return len(text) > MAX_TEXT


async def name_of(names: PeopleNames | None, tenant_id: UUID, user_id: UUID | None) -> str:
    if user_id is None or user_id.int == 0:
        return ""
    if names is None:
        return "a team member"
    return await names.name(tenant_id, user_id) or "a team member"


async def checked_by(check: Check, names: PeopleNames | None) -> str:
    """Who checked: the person who recorded a manual result, Intake's Eligibility Checker,
    the person who asked, or a scheduled re-check."""
    if check.manual is not None:
        return await name_of(names, check.tenant_id, check.manual.by) or "A team member"
    if check.reason == "intake" or check.asked_for_type == INTAKE_CASE:
        return AI_CHECKER
    if check.requested_by is not None:
        return await name_of(names, check.tenant_id, check.requested_by) or "A team member"
    if check.reason == "batch":
        return "Connect Answer (batch of checks)"
    return "Connect Answer (scheduled re-check)"


async def view_of(
    check: Check,
    text: str,
    target: NoteTarget | None,
    why_not: str,
    saved: SavedNote | None,
    names: PeopleNames | None,
) -> VerificationNoteView:
    return VerificationNoteView(
        check_id=check.id,
        text=text,
        target=target,
        can_save=not why_not,
        why_not=why_not,
        saved=saved,
        saved_by=(await name_of(names, check.tenant_id, saved.by) or AI_CHECKER)
        if saved is not None
        else "",
        edited=saved is not None and is_edited(saved.text),
        edited_by=edited_by(saved.text) if saved is not None else "",
    )


def marked(text: str, check_id: UUID) -> str:
    """The note with the line naming its check, put back when a person removed it."""
    marker = check_marker(check_id)
    return text if marker in text else f"{text}\n{marker}"
