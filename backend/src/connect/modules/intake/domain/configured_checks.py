"""GF11: the Configured checks stage, as plain data and decisions.

The stage runs, just before Review, the checks the organization already configures for its
orders (the order checks of the order type, the payer's checks, the Check Studio's choices,
the approved custom checks and the knowledge list checks) on the order Intake made. Today
Intake moves its order with the order's own checks switched off (`save_order`,
`run_checks=False`, pinned by `test_order_moves_skip_checks.py`); that stays so. This stage
runs the same checks beside it, read only, and turns what they find into work for a person.

- Each result is a `Finding`: the check, its severity (`error` is mandatory, `warning`
  advisory, `information` recorded only), its outcome, where it came from (the rule
  reference) and the facts it read (the evidence, by name, never a patient's value).
- `decide` says what the stage does at the team member's level: at Shadow it only reports
  what it would have stopped; at Suggest and Automatic a mandatory failure, or a mandatory
  check that needs a person's review, stops the order for a person; an advisory one warns
  and the order goes on.
- One "Needs you" item per open finding (`item_choices`, `item_words`), found again by the
  finding's key carried on its choices (`finding_of`), so running the stage again after a
  correction never raises the same item twice.
- `ConfiguredRun` is kept on the case, so the case page and Ready to review show it.

Nothing here reads a database or another module: the host gathers the results
(`composition/intake/configured_checks.py`) through the orders and rules services.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast, get_args
from uuid import UUID

from connect.modules.intake.domain.confidence import Confidence
from connect.modules.intake.domain.workflow import AUTONOMY_LEVELS, Autonomy, Stage

Severity = Literal["error", "warning", "information"]
SEVERITIES: tuple[Severity, ...] = get_args(Severity)
FindingOutcome = Literal["pass", "fail", "needs_review", "skipped"]
OUTCOMES: tuple[FindingOutcome, ...] = get_args(FindingOutcome)

SEVERITY_LABEL: dict[Severity, str] = {
    "error": "Mandatory",
    "warning": "Advisory",
    "information": "Information",
}
OUTCOME_LABEL: dict[FindingOutcome, str] = {
    "pass": "Pass",
    "fail": "Fail",
    "needs_review": "Needs review",
    "skipped": "Not run",
}

ACCEPTED = "configured_ok:"
"""Mark `configured_ok:<finding key>`: a person accepted an open finding and let the order
go on. The stage does not stop for that finding again on this order."""

RECHECK = "configured_recheck"
ACCEPT = "configured_accept"
SEEN = "configured_seen"
"""The choices on a finding's item. `RECHECK`: the order was corrected, run the checks
again. `ACCEPT`: a person accepts the finding (with a note saying why) and the order goes on.
`SEEN`: an advisory finding was looked at; the order never waited for it."""

PREVIEW_MAX = 50
"""The most orders the preview reads at once."""
PREVIEW_DEFAULT = 20


@dataclass(frozen=True, slots=True)
class Finding:
    """One configured check's result on the order."""

    key: str
    """Unique on the order: `order.<check>`, `custom.<key>` or `list.<key>`."""
    label: str
    severity: Severity
    outcome: FindingOutcome
    source: str
    """Where the check came from, in words: "Order type", "Payer", "Check Studio",
    "Mandatory lock", "Healthcare Core", "Custom check", "Knowledge list"."""
    detail: str = ""
    """What the check found, in its own words. Never a patient's value."""
    rule_set_id: UUID | None = None
    """The approved rule set the check comes from, when it is one (custom checks)."""
    rule_version: int = 0
    rule_name: str = ""
    fields: tuple[str, ...] = ()
    """The facts the check read, by name (`order.items`, `payer.class`): the evidence."""

    @property
    def mandatory(self) -> bool:
        return self.severity == "error"

    @property
    def open(self) -> bool:
        """Failed, or waiting for a person's review: never a pass."""
        return self.outcome in ("fail", "needs_review")

    @property
    def counts(self) -> bool:
        """An open finding a person hears about: mandatory or advisory, not information."""
        return self.open and self.severity in ("error", "warning")

    @property
    def reference(self) -> str:
        """ "Custom check 'No portable concentrator' version 2", "Payer checks"."""
        if self.rule_set_id is not None:
            name = f" '{self.rule_name}'" if self.rule_name else ""
            version = f" version {self.rule_version}" if self.rule_version else ""
            return f"{self.source}{name}{version}"
        return self.source

    @property
    def action(self) -> str:
        """What a person should do, in a sentence."""
        if self.outcome == "needs_review":
            what = ", ".join(self.fields) if self.fields else "the value the check reads"
            return (
                f"Fill in {what} on the order, then check again; or confirm the rule by hand "
                "and accept it with a note."
            )
        if self.mandatory:
            return (
                "Correct the order so it meets the rule, then check again. Accept it with a "
                "note only when the rule does not apply to this order."
            )
        return "Look at it before the order is reviewed. It does not stop the order."


@dataclass(frozen=True, slots=True)
class ConfiguredResults:
    """What the host's checks said about one order. `frozen`: the order is completed, so its
    order and payer checks did not run (custom checks still did)."""

    findings: tuple[Finding, ...] = ()
    frozen: bool = False
    payer_fallback: str = ""
    """The payer id the checks read from the case (Intake's payer resolution) because the
    patient has no policy on file. Empty: the payer came from the policy, as before."""


Act = Literal["report", "stop", "go"]
"""`report`: at Shadow, only said; `stop`: a mandatory finding waits for a person; `go`: the
order goes on (advisory findings raise items that do not stop it)."""


@dataclass(frozen=True, slots=True)
class Decision:
    act: Act
    blocking: tuple[Finding, ...]
    """Open mandatory findings no person accepted."""
    warnings: tuple[Finding, ...]
    """Open advisory findings no person accepted."""
    accepted: tuple[Finding, ...]
    """Open findings a person accepted on this order."""


def accepted_keys(marks: Iterable[str]) -> frozenset[str]:
    return frozenset(m.removeprefix(ACCEPTED) for m in marks if m.startswith(ACCEPTED))


def decide(findings: Sequence[Finding], level: Autonomy, marks: Iterable[str] = ()) -> Decision:
    """What the stage does with the findings at this level."""
    accepted = accepted_keys(marks)
    counted = [f for f in findings if f.counts]
    blocking = tuple(f for f in counted if f.mandatory and f.key not in accepted)
    warnings = tuple(f for f in counted if not f.mandatory and f.key not in accepted)
    taken = tuple(f for f in counted if f.key in accepted)
    if level == "shadow":
        act: Act = "report"
    elif blocking:
        act = "stop"
    else:
        act = "go"
    return Decision(act, blocking, warnings, taken)


@dataclass(frozen=True, slots=True)
class ConfiguredRun:
    """The last run of the stage on the case: when, at which level, what each check said,
    and what the stage did."""

    at: datetime
    level: Autonomy
    act: Act
    findings: tuple[Finding, ...] = ()
    accepted: tuple[str, ...] = ()
    """Keys of the findings a person had accepted at this run."""
    frozen: bool = False
    by_person: bool = False
    """True when a person's answer ran it again."""
    payer_fallback: str = ""
    """The payer id read from the case because the patient had no policy on file."""

    @property
    def blocking(self) -> tuple[Finding, ...]:
        return tuple(
            f for f in self.findings if f.counts and f.mandatory and f.key not in self.accepted
        )

    @property
    def warnings(self) -> tuple[Finding, ...]:
        return tuple(
            f for f in self.findings if f.counts and not f.mandatory and f.key not in self.accepted
        )

    @property
    def summary(self) -> str:
        """ "5 checks: 1 mandatory stops the order, 1 advisory warns." """
        counted = [f for f in self.findings if f.severity != "information"]
        if not counted:
            return "No configured check applies to this order."
        parts: list[str] = []
        stop = len(self.blocking)
        warn = len(self.warnings)
        if stop:
            verb = "would stop" if self.act == "report" else "stops"
            parts.append(f"{stop} mandatory {verb} the order")
        if warn:
            verb = "would warn" if self.act == "report" else "warns"
            parts.append(f"{warn} advisory {verb}")
        if self.accepted:
            parts.append(f"{len(self.accepted)} accepted by a person")
        head = f"{len(counted)} check{'s' if len(counted) != 1 else ''}"
        if not parts:
            return f"{head}: every one passed."
        return f"{head}: {', '.join(parts)}."


def finding_ref(key: str) -> str:
    """What an item's choices carry to name its finding."""
    return f"configured:{key}"


def finding_of(seen: Iterable[Iterable[str]]) -> str:
    """The finding key an item was raised for, from what its choices carry (each choice's
    `seen`). Empty for any other item."""
    for values in seen:
        for value in values:
            if value.startswith("configured:"):
                return value.removeprefix("configured:")
    return ""


def item_choices(finding: Finding) -> tuple[tuple[str, str], ...]:
    """The (key, label) choices of a finding's item, before "Close this case" for a
    mandatory one. Each carries `finding_ref` (the engine builds them)."""
    if finding.mandatory:
        return ((RECHECK, "Fixed: check again"), (ACCEPT, "Accept and go on (say why)"))
    return ((SEEN, "Seen"),)


def item_words(finding: Finding, *, shadow: bool = False) -> str:
    """The item's text: the check, the rule reference, the evidence and the recommended
    action. At most 1000 characters."""
    kind = SEVERITY_LABEL[finding.severity].lower()
    said = OUTCOME_LABEL[finding.outcome].lower()
    parts = [f"{finding.label}: {said} ({kind} check)."]
    parts.append(f"Rule: {finding.reference}.")
    if finding.detail:
        parts.append(f"Found: {finding.detail.rstrip('.')}.")
    if finding.fields:
        parts.append(f"Evidence read: {', '.join(finding.fields)}.")
    if shadow:
        parts.append("Shadow: reported only; the order was not stopped.")
    else:
        parts.append(f"Recommended: {finding.action}")
    return " ".join(parts)[:1000]


def rating(decision: Decision) -> tuple[Confidence, str]:
    """The stage's confidence and its reason, once it lets the order go on. An advisory
    finding left open is medium, so an order at Automatic stops at Review for a person."""
    if decision.warnings:
        names = ", ".join(f.label for f in decision.warnings[:3])
        more = f" and {len(decision.warnings) - 3} more" if len(decision.warnings) > 3 else ""
        return "medium", f"Advisory checks warn: {names}{more}."
    if decision.accepted:
        return "confirmed", "A person accepted the open checks."
    return "high", "Every configured check passed."


# ---- the preview --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PreviewOrder:
    """What the stage would have said about one recent order, computed now and kept
    nowhere."""

    case_id: UUID
    case_number: str
    order_id: UUID
    stage: Stage
    act: Act
    """What the stage would do at the level it would run at."""
    blocking: tuple[Finding, ...]
    warnings: tuple[Finding, ...]
    checked: int
    """Configured checks that applied (information left out)."""
    frozen: bool = False


@dataclass(frozen=True, slots=True)
class Preview:
    level: Autonomy
    orders: tuple[PreviewOrder, ...] = ()
    looked_at: int = 0
    """Cases read to find the orders (some have no order yet)."""
    failed: int = 0
    """Orders whose checks could not be read now; never counted as clean."""

    @property
    def would_stop(self) -> int:
        return sum(1 for order in self.orders if order.blocking)

    @property
    def would_warn(self) -> int:
        return sum(1 for order in self.orders if order.warnings and not order.blocking)

    @property
    def clean(self) -> int:
        return sum(1 for order in self.orders if not order.blocking and not order.warnings)

    def fired(self) -> tuple[tuple[str, str, Severity, int], ...]:
        """Each check that would raise an item, with how many orders: (key, label,
        severity, count), the most first."""
        counts: dict[str, tuple[str, Severity, int]] = {}
        for order in self.orders:
            for finding in (*order.blocking, *order.warnings):
                label, severity, count = counts.get(
                    finding.key, (finding.label, finding.severity, 0)
                )
                counts[finding.key] = (label, severity, count + 1)
        return tuple(
            sorted(
                ((key, label, severity, n) for key, (label, severity, n) in counts.items()),
                key=lambda row: (-row[3], row[1]),
            )
        )


def clean_last(value: int) -> int:
    """How many recent orders the preview reads: 1 to `PREVIEW_MAX`."""
    return max(1, min(PREVIEW_MAX, value))


# ---- kept with the case ---------------------------------------------------------------------


def finding_json(finding: Finding) -> dict[str, Any]:
    return {
        "key": finding.key,
        "label": finding.label,
        "severity": finding.severity,
        "outcome": finding.outcome,
        "source": finding.source,
        "detail": finding.detail,
        "rule_set_id": str(finding.rule_set_id) if finding.rule_set_id else None,
        "rule_version": finding.rule_version,
        "rule_name": finding.rule_name,
        "fields": list(finding.fields),
    }


def _pick[T: str](value: object, choices: tuple[T, ...], default: T) -> T:
    for choice in choices:
        if choice == value:
            return choice
    return default


def finding_from(raw: object) -> Finding | None:
    if not isinstance(raw, Mapping):
        return None
    data = cast(Mapping[str, Any], raw)
    key = str(data.get("key") or "")
    if not key:
        return None
    rule = data.get("rule_set_id")
    try:
        rule_set_id = UUID(str(rule)) if rule else None
    except ValueError:
        rule_set_id = None
    return Finding(
        key=key,
        label=str(data.get("label") or key),
        severity=_pick(data.get("severity"), SEVERITIES, "information"),
        outcome=_pick(data.get("outcome"), OUTCOMES, "skipped"),
        source=str(data.get("source") or ""),
        detail=str(data.get("detail") or ""),
        rule_set_id=rule_set_id,
        rule_version=int(data.get("rule_version") or 0),
        rule_name=str(data.get("rule_name") or ""),
        fields=tuple(str(f) for f in cast(list[Any], data.get("fields") or [])),
    )


def run_json(run: ConfiguredRun | None) -> dict[str, Any] | None:
    if run is None:
        return None
    return {
        "at": run.at.isoformat(),
        "level": run.level,
        "act": run.act,
        "findings": [finding_json(f) for f in run.findings],
        "accepted": list(run.accepted),
        "frozen": run.frozen,
        "by_person": run.by_person,
        **({"payer_fallback": run.payer_fallback} if run.payer_fallback else {}),
    }


_ACTS: tuple[Act, ...] = get_args(Act)


def run_from(raw: object) -> ConfiguredRun | None:
    if not isinstance(raw, Mapping):
        return None
    data = cast(Mapping[str, Any], raw)
    try:
        at = datetime.fromisoformat(str(data.get("at")))
    except ValueError:
        return None
    return ConfiguredRun(
        at=at,
        level=_pick(data.get("level"), AUTONOMY_LEVELS, "shadow"),
        act=_pick(data.get("act"), _ACTS, "report"),
        findings=tuple(
            found
            for item in cast(list[Any], data.get("findings") or [])
            if (found := finding_from(item)) is not None
        ),
        accepted=tuple(str(k) for k in cast(list[Any], data.get("accepted") or [])),
        frozen=bool(data.get("frozen")),
        by_person=bool(data.get("by_person")),
        payer_fallback=str(data.get("payer_fallback") or ""),
    )


@dataclass(frozen=True, slots=True)
class SwitchView:
    """The organization's switch, as the settings card shows it."""

    on: bool
    level: Autonomy
    """The level the stage runs at: the Qualification Checker's."""
