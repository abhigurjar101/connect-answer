"""What an alert is, and how a check's findings become open and resolved alerts.

A check looks at the system and returns a finding for each thing that is wrong now. An
alert opens the first time a finding appears, stays open while it keeps appearing, and
resolves itself when it stops. Staff can acknowledge an open alert to show someone is on
it; that does not close it.

Titles and details are shown to staff. Keep customer data and secrets out of them.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

Severity = Literal["critical", "warning", "info"]

# Every rule a check may report, with the name staff see.
RULES: dict[str, str] = {
    "delivery.failed": "Message not delivered",
    "delivery.stalled": "Worker not delivering",
    "database.unprotected": "Database safety",
    "approval.waiting": "Approval waiting too long",
    "invitation.expired": "Invitation expired",
    "signin.repeated_failures": "Repeated failed sign-ins",
    "payment.uncertain": "Charge result unknown",
    "payment.past_due": "Payment failed",
    "trial.ending": "Trial ending without a card",
    "ai_usage.near_limit": "AI usage near the monthly limit",
    "ai_usage.at_limit": "AI usage reached the monthly limit",
}


@dataclass(frozen=True, slots=True)
class Finding:
    rule: str
    # Tells one finding of a rule from another, and stays the same from run to run.
    key: str
    severity: Severity
    title: str
    detail: str
    tenant_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class Alert:
    id: UUID
    rule: str
    key: str
    severity: Severity
    title: str
    detail: str
    tenant_id: UUID | None
    first_seen_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None
    acknowledged_at: datetime | None
    acknowledged_email: str

    @property
    def state(self) -> str:
        if self.resolved_at is not None:
            return "resolved"
        return "acknowledged" if self.acknowledged_at is not None else "open"


class AlertStore(Protocol):
    async def open_keys(self, rule: str) -> set[str]: ...

    async def raise_(self, finding: Finding, *, now: datetime) -> None:
        """Open an alert for this finding, or refresh the one already open."""
        ...

    async def resolve(self, rule: str, keys: set[str], *, now: datetime) -> None: ...


@dataclass(frozen=True, slots=True)
class Outcome:
    opened: int
    resolved: int


async def reconcile(
    store: AlertStore, *, rules: Iterable[str], findings: Iterable[Finding], now: datetime
) -> Outcome:
    """Bring the open alerts of `rules` in line with `findings`.

    Pass every rule that was checked, including one that found nothing, so its old alerts
    resolve. Leave out a rule whose check could not run, so its alerts stay as they are.
    """
    by_rule: dict[str, dict[str, Finding]] = {rule: {} for rule in rules}
    for finding in findings:
        if finding.rule not in by_rule or finding.rule not in RULES:
            raise ValueError(f"finding for a rule that was not checked: {finding.rule}")
        by_rule[finding.rule][finding.key] = finding
    opened = resolved = 0
    for rule, found in by_rule.items():
        before = await store.open_keys(rule)
        for finding in found.values():
            await store.raise_(finding, now=now)
        gone = before - set(found)
        if gone:
            await store.resolve(rule, gone, now=now)
        opened += len(set(found) - before)
        resolved += len(gone)
    return Outcome(opened=opened, resolved=resolved)
