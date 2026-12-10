"""What the case header, the ready page and the patient link show beside the steps
(client wireframes, pages 3, 10 and 11 to 14). Plain functions over data the order already
has; nothing here asks an outside system.

- `ack_status`: whether the patient's "we received your order" text went, and if not, why.
- `clean_order`: the clean order check, one line per check, from the kept results.
- `step_minutes`: the time each patient step takes, and the total, from the steps present.
- `sender_number`: the fax number in a fax's sender, when there is one.
- `OPENED`: the mark kept when a patient opened the link a message carried.

No line here is a percentage or a model's score (decision P11).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.messages import SentMessage
from connect.modules.intake.domain.orders import Order

OPENED = "opened:"
"""Mark `opened:<message id>`: the patient opened the link this message carried, for the
first time. Written once the patient proved who they are, so a link preview made by a phone
or a mail scanner does not count. No tracking pixel is used."""

SENDING = frozenset({"queued", "sent", "delivered"})
ACK_KIND = "order_received"
"""The patient's acknowledgement text: "we received your order"."""

AckState = Literal["sent", "waiting", "not_sent", "off"]


@dataclass(frozen=True, slots=True)
class AckStatus:
    state: AckState
    words: str
    """"Sent", "Not sent: no consent on file", ... The time is in `at`."""
    at: datetime | None = None
    opened: bool = False


_NOT_SENT: dict[str, str] = {
    "no_consent": "Not sent: no consent on file",
    "held": "Not sent: held by Shadow",
    "not_connected": "Not sent: patient messaging is not connected",
    "failed": "Not sent: it failed",
    "cancelled": "Not sent: cancelled",
}


def opened_ids(marks: Iterable[str]) -> frozenset[UUID]:
    found: set[UUID] = set()
    for mark in marks:
        if mark.startswith(OPENED):
            try:
                found.add(UUID(mark.removeprefix(OPENED)))
            except ValueError:
                continue
    return frozenset(found)


def ack_status(
    messages: Sequence[SentMessage], *, turned_on: bool, opened: frozenset[UUID] = frozenset()
) -> AckStatus:
    """The acknowledgement text as the case header says it. A message that went wins over
    one that did not; otherwise the newest says why it did not go."""
    mine = sorted(
        (m for m in messages if m.kind == ACK_KIND and m.audience == "patient"),
        key=lambda m: m.created_at,
        reverse=True,
    )
    went = next((m for m in mine if m.status in SENDING), None)
    if went is not None:
        return AckStatus("sent", "Sent", went.sent_at or went.created_at, went.id in opened)
    if not mine:
        if not turned_on:
            return AckStatus("off", "Not sent: turned off in your settings")
        return AckStatus("not_sent", "Not sent yet")
    last = mine[0]
    if last.status == "scheduled":
        return AckStatus("waiting", "Not sent yet: outside the contact hours", last.send_at)
    if last.status == "blocked":
        return AckStatus("not_sent", f"Not sent: {last.problem or 'refused by the consent check'}")
    return AckStatus("not_sent", _NOT_SENT.get(last.status, "Not sent"))


_DIGITS = re.compile(r"(?<!\d)(\d{10})(?!\d)")


def sender_number(sender: str) -> str:
    """The 10-digit fax number at the start of a fax's sender ("5550100199 (fax@...)"), or
    empty when the sender is only an email address or a name."""
    match = _DIGITS.search(sender.split("(", 1)[0])
    return match[1] if match else ""


# ---- the clean order check ----------------------------------------------------------

CheckState = Literal["ok", "problem", "open"]
"""`ok` passes, `problem` stops a clean order, `open` is not known yet."""


@dataclass(frozen=True, slots=True)
class CleanLine:
    key: str
    label: str
    state: CheckState
    words: str


def _outcomes(case: Case, *, documents: bool) -> list[str]:
    marks = case.marked
    found: list[str] = []
    for check in case.checks:
        if not check.counts or (check.kind == "document") != documents:
            continue
        mark = marks.get(check.id)
        found.append(check.outcome if mark is None else ("pass" if mark else "fail"))
    return found


def _documents(case: Case) -> CleanLine:
    outcomes = _outcomes(case, documents=True)
    label = "Required documents"
    if not outcomes:
        if case.checks or case.checks_run:
            return CleanLine("documents", label, "ok", "None required")
        return CleanLine("documents", label, "open", "Not checked yet")
    missing = sum(outcome != "pass" for outcome in outcomes)
    if missing:
        return CleanLine("documents", label, "problem", f"{missing} missing")
    return CleanLine("documents", label, "ok", "Complete")


def _rules(case: Case) -> CleanLine:
    outcomes = _outcomes(case, documents=False)
    label = "Qualification rules"
    if not outcomes:
        if case.checks or case.checks_run:
            return CleanLine("rules", label, "ok", "No rules apply")
        return CleanLine("rules", label, "open", "Not checked yet")
    if "fail" in outcomes:
        return CleanLine("rules", label, "problem", "Fail")
    if "needs_review" in outcomes:
        return CleanLine("rules", label, "open", "Needs review")
    return CleanLine("rules", label, "ok", "Pass")


def _rx(case: Case) -> CleanLine:
    label = "Rx valid"
    run = case.checks_run
    if run is None or not run.rx.items:
        return CleanLine("rx", label, "open", "Not checked yet")
    if run.rx.blocking:
        return CleanLine("rx", label, "problem", run.rx.summary)
    if run.rx.not_checked:
        return CleanLine("rx", label, "open", run.rx.summary)
    if run.rx.warnings:
        # A warning (the length of need) never stops a clean order.
        return CleanLine(
            "rx", label, "ok", "Valid - " + "; ".join(i.problem for i in run.rx.warnings)
        )
    return CleanLine("rx", label, "ok", "Valid")


def _same_similar(case: Case, order: Order | None) -> CleanLine:
    label = "Same or Similar"
    found = case.same_similar_check
    if found is not None:
        if found.similar_found:
            return CleanLine("same_similar", label, "problem", found.result_label)
        return CleanLine("same_similar", label, "ok", found.result_label)
    if order is not None and order.same_similar:
        return CleanLine("same_similar", label, "open", order.same_similar)
    return CleanLine("same_similar", label, "open", "Not checked yet")


def _eligibility(case: Case) -> CleanLine:
    label = "Eligibility"
    coverage = case.coverage
    if coverage is None:
        return CleanLine("eligibility", label, "open", "Not checked yet")
    if not coverage.active:
        return CleanLine("eligibility", label, "problem", "Not active")
    if coverage.covered is False:
        return CleanLine("eligibility", label, "problem", "Active, item not covered")
    return CleanLine("eligibility", label, "ok", "Active")


def _prior_auth(order: Order | None) -> CleanLine:
    label = "Prior auth"
    if order is None or not order.items:
        return CleanLine("prior_auth", label, "open", "Not known yet")
    needs = [item.authorization_required for item in order.items]
    if any(needs):
        if order.authorization_number:
            return CleanLine("prior_auth", label, "ok", "Approved")
        return CleanLine("prior_auth", label, "open", "Required, not approved yet")
    if all(need is False for need in needs):
        return CleanLine("prior_auth", label, "ok", "Not required")
    return CleanLine("prior_auth", label, "open", "Not in the fee schedule")


def _configured(case: Case) -> CleanLine | None:
    """GF11: the Configured checks stage's last run, only once it ran on the order."""
    run = case.configured_checks
    if run is None:
        return None
    label = "Configured checks"
    if run.blocking:
        state: CheckState = "open" if run.act == "report" else "problem"
        return CleanLine("configured", label, state, run.summary)
    if run.warnings:
        return CleanLine("configured", label, "open", run.summary)
    return CleanLine("configured", label, "ok", run.summary)


def clean_order(case: Case, order: Order | None) -> tuple[CleanLine, ...]:
    """The six checks of a clean order, each with its state, from what the order holds:
    the kept rule checks with a person's marks, the Rx checklist, the Same or Similar
    result, the coverage and the authorization. GF11 adds a seventh, the configured checks,
    only on an order the Configured checks stage ran on."""
    lines = (
        _documents(case),
        _rules(case),
        _rx(case),
        _same_similar(case, order),
        _eligibility(case),
        _prior_auth(order),
    )
    configured = _configured(case)
    return lines if configured is None else (*lines, configured)


def clean(lines: Sequence[CleanLine]) -> bool:
    return all(line.state == "ok" for line in lines)


# ---- time per patient step ------------------------------------------------------------

STEP_MINUTES: dict[str, int] = {
    "confirm": 1,
    "card": 1,
    "setup": 1,
    "payment": 1,
}
"""Minutes a patient step takes. The paperwork takes `PAPER_MINUTES` per document."""
PAPER_MINUTES = 1


def step_minutes(key: str, state: str, papers: int) -> int:
    """Minutes for one step. A step with nothing to do (`info`) takes none."""
    if state == "info":
        return 0
    if key == "paperwork":
        return max(papers, 1) * PAPER_MINUTES
    return STEP_MINUTES.get(key, 1)


def minutes_words(minutes: int) -> str:
    if minutes <= 0:
        return ""
    return f"About {minutes} minute{'s' if minutes != 1 else ''}"
