"""An order's prior authorization at a glance: the documents the payer's rules ask for and
whether each is on the order, and each authorization's steps from the documents to the
payer's decision.

Code decides everything here, from what is recorded. The documents a request needs are the
packet's (`required_kinds`), found on the order the way the packet finds them
(`packet_parts`), so the checklist and the packet never disagree. Each step's time comes
from the authorization or its log; a time that was not recorded is left empty, never
guessed. "Under review" starts only from a recorded submission or a "pending" answer.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.modules.coverage.domain.authorizations import (
    DECIDED,
    WAITING,
    AuthLogLine,
    Authorization,
)
from connect.modules.coverage.domain.verification_note import (
    masked_member_id as masked_member_id,
)
from connect.modules.intake.domain.authorization import PacketSource, packet_parts
from connect.modules.intake.domain.orders import DOCUMENT_LABEL, DocumentKind

# ---- the documents checklist -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RequiredDocument:
    """One document a request needs, and whether it is on the order."""

    kind: DocumentKind
    pages: int
    """Pages of it on the order. 0 when it is missing."""
    dated: str = ""
    """ISO date written on the document, when Intake knows it: the date the doctor signed
    the prescription. Empty for the others."""
    received_at: datetime | None = None
    """When the first fax with it arrived. None when it is missing or the fax is not
    found."""

    @property
    def label(self) -> str:
        return DOCUMENT_LABEL[self.kind]

    @property
    def on_order(self) -> bool:
        return self.pages > 0


@dataclass(frozen=True, slots=True)
class DocumentChecklist:
    documents: tuple[RequiredDocument, ...]
    from_rules: bool
    """True when the order's rules name the documents; False when none does and the
    packet's usual documents are listed: the prescription, notes and study."""

    @property
    def have(self) -> int:
        return sum(1 for document in self.documents if document.on_order)

    @property
    def need(self) -> int:
        return len(self.documents)

    @property
    def complete(self) -> bool:
        return self.have == self.need

    @property
    def words(self) -> str:
        return f"{self.have} of {self.need} on the order"


def document_checklist(
    kinds: Sequence[DocumentKind],
    sources: Sequence[PacketSource],
    *,
    rule_documents: Iterable[str],
    dated: Mapping[DocumentKind, str],
    received: Mapping[UUID, datetime],
) -> DocumentChecklist:
    """Each document kind in `kinds` (from `required_kinds`), with its pages on the order as
    the packet finds them, its date when known and when its fax arrived."""
    found: list[RequiredDocument] = []
    for kind in kinds:
        parts = packet_parts(sources, (kind,))
        times = [received[part.fax_id] for part in parts if part.fax_id in received]
        found.append(
            RequiredDocument(
                kind=kind,
                pages=sum(len(part.pages) for part in parts),
                dated=dated.get(kind, "") if parts else "",
                received_at=min(times) if times else None,
            )
        )
    return DocumentChecklist(
        documents=tuple(found), from_rules=bool(set(rule_documents) & set(kinds))
    )


# ---- the timeline of one authorization ---------------------------------------------------

StepKey = Literal["documents", "submitted", "review", "decision"]
STEP_KEYS: tuple[StepKey, ...] = ("documents", "submitted", "review", "decision")
STEP_LABEL: dict[StepKey, str] = {
    "documents": "Documents collected",
    "submitted": "Submitted",
    "review": "Under review",
    "decision": "Decision",
}
StepState = Literal["done", "current", "to_come"]
Result = Literal["", "approved", "denied", "more_info", "review", "cancelled"]

NO_TIME = "No time is recorded."


@dataclass(frozen=True, slots=True)
class Step:
    key: StepKey
    state: StepState
    at: datetime | None = None
    """When it happened, from the authorization or its log. None when not recorded."""
    on: str = ""
    """ISO date, when only the day is known (the payer's decision date)."""
    detail: str = ""

    @property
    def label(self) -> str:
        return STEP_LABEL[self.key]


@dataclass(frozen=True, slots=True)
class Timeline:
    authorization: Authorization
    current: bool
    """The authorization being worked now."""
    steps: tuple[Step, ...]
    result: Result
    """The decision: approved, denied, more_info, review (an answer a person reads),
    cancelled. Empty while there is none."""
    result_words: str


def submitted_at(auth: Authorization, lines: Sequence[AuthLogLine]) -> datetime | None:
    """When the request was submitted: the authorization's own time, or else the first log
    line that sent it or says the payer has it. None when none is recorded."""
    if auth.submitted_at is not None:
        return auth.submitted_at
    for line in lines:
        if line.action in ("submitted", "fax_sent") or (
            line.action != "checked" and line.status in WAITING
        ):
            return line.at
    return None


def result_words(auth: Authorization, result: Result) -> str:
    """The decision in plain words. Dates are ISO; screens show them in the reader's
    format."""
    if result == "approved":
        parts = ["Approved"]
        if auth.number:
            parts.append(f"number {auth.number}")
        if auth.starts or auth.ends:
            parts.append(f"{auth.starts or '?'} to {auth.ends or '?'}")
        if auth.units is not None:
            parts.append(f"{auth.units} unit{'s' if auth.units != 1 else ''}")
        return ", ".join(parts) + "."
    if result == "denied":
        return "Denied." + (f" Payer's reason: {auth.denial_reason}" if auth.denial_reason else "")
    if result == "more_info":
        return "More information needed." + (
            f" Payer asked for: {auth.asked_for}" if auth.asked_for else ""
        )
    if result == "review":
        return "Payer's answer to read. Read it, then record the decision."
    if result == "cancelled":
        return "Cancelled."
    return ""


def _sent(at: datetime | None) -> Step:
    return Step("submitted", "done", at=at, detail="" if at else NO_TIME)


def timeline(
    auth: Authorization,
    log: Iterable[AuthLogLine],
    *,
    current: bool = False,
    checklist: DocumentChecklist | None = None,
    review_since: datetime | None = None,
) -> Timeline:
    """The four steps of one authorization, from its status and its log.

    `checklist` is given for the current authorization only: a draft waits at "Documents
    collected" until every document is on the order. `review_since` is when a person was
    asked to read the payer's answer, for the current authorization only."""
    lines = sorted((line for line in log if line.authorization_id == auth.id), key=_at)
    sent = submitted_at(auth, lines)
    pending = next((line.at for line in lines if line.status == "pending"), None)
    review_at = pending or sent
    documents_words = checklist.words if checklist is not None else ""
    documents_done = Step("documents", "done", detail=documents_words)
    status = auth.status

    if status == "drafted":
        if checklist is not None and checklist.complete:
            steps = (
                documents_done,
                Step("submitted", "current", detail="Ready to send to the payer."),
                Step("review", "to_come"),
                Step("decision", "to_come"),
            )
        else:
            steps = (
                Step("documents", "current", detail=documents_words),
                Step("submitted", "to_come"),
                Step("review", "to_come"),
                Step("decision", "to_come"),
            )
        return Timeline(auth, current, steps, "", "")

    if status in WAITING:
        if sent is None and pending is None:
            steps = (
                documents_done,
                Step("submitted", "current", detail="No submission is recorded. Log it."),
                Step("review", "to_come"),
                Step("decision", "to_come"),
            )
            return Timeline(auth, current, steps, "", "")
        if current and review_since is not None:
            steps = (
                documents_done,
                _sent(sent),
                Step("review", "done", at=review_at),
                Step("decision", "current", at=review_since, detail=result_words(auth, "review")),
            )
            return Timeline(auth, current, steps, "review", result_words(auth, "review"))
        steps = (
            documents_done,
            _sent(sent),
            Step("review", "current", at=review_at, detail="Waiting for the payer's decision."),
            Step("decision", "to_come"),
        )
        return Timeline(auth, current, steps, "", "")

    if status == "more_info":
        asked = next((line.at for line in reversed(lines) if line.status == "more_info"), None)
        words = result_words(auth, "more_info")
        steps = (
            documents_done,
            _sent(sent),
            Step("review", "done", at=review_at),
            Step("decision", "current", at=asked, detail=words),
        )
        return Timeline(auth, current, steps, "more_info", words)

    if status in DECIDED:
        result: Result = "approved" if status == "approved" else "denied"
        decided = next((line.at for line in lines if line.status == status), None)
        words = result_words(auth, result)
        steps = (
            documents_done,
            _sent(sent),
            Step("review", "done", at=review_at),
            Step("decision", "done", at=decided, on=auth.decided_on, detail=words),
        )
        return Timeline(auth, current, steps, result, words)

    # Cancelled: the steps it reached are done; the others were not reached.
    skipped = "Not reached: the request was cancelled."
    steps = (
        Step("documents", "done") if sent else Step("documents", "to_come", detail=skipped),
        _sent(sent) if sent else Step("submitted", "to_come", detail=skipped),
        Step("review", "done", at=review_at)
        if review_at
        else Step("review", "to_come", detail=skipped),
        Step("decision", "done", at=auth.updated_at, detail=result_words(auth, "cancelled")),
    )
    return Timeline(auth, current, steps, "cancelled", result_words(auth, "cancelled"))


def timelines(
    auths: Sequence[Authorization],
    log: Sequence[AuthLogLine],
    *,
    current_id: UUID | None,
    checklist: DocumentChecklist | None = None,
    review_since: datetime | None = None,
) -> tuple[Timeline, ...]:
    """One timeline per authorization: the current one first, then the others newest
    first. A resubmission, an appeal and a renewal each have their own."""
    ordered = sorted(auths, key=lambda auth: (auth.created_at, str(auth.id)), reverse=True)
    ordered.sort(key=lambda auth: auth.id != current_id)
    return tuple(
        timeline(
            auth,
            log,
            current=auth.id == current_id,
            checklist=checklist if auth.id == current_id else None,
            review_since=review_since if auth.id == current_id else None,
        )
        for auth in ordered
    )


def _at(line: AuthLogLine) -> datetime:
    return line.at


# The summary lines show the member ID masked by `masked_member_id`, which is coverage's
# (`coverage/domain/verification_note.py`), so the verification note masks it the same way.
