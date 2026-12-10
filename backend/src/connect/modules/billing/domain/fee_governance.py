"""How an organization governs its fee schedules and contracts (t_0107).

- **Approval before a version applies.** A per-organization switch, off for every
  organization. While it is on, a schedule's new version waits until a second person (not
  the one who saved it) approves it; pricing goes on using the version before. Switching it
  on needs its preview (what would now wait) and is written to the audit log.
- **Contract precedence.** When two contracts for the same payer, plan, entity and branch
  overlap, `warn` (the default, as it always was) only warns; `latest_effective` says the
  one that started last governs; `priority` says the one with the lowest priority number
  governs. Contracts still never change a price.
- **Column maps.** A saved mapping from a spreadsheet's own column names to the columns the
  fee import reads, so a payer's file imports as it is. The fixed names keep working.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Literal, get_args
from uuid import UUID

from connect.modules.billing.domain.contracts import Contract
from connect.modules.billing.domain.pricing import FeeVersion
from connect.modules.billing.domain.pricing_extras import LINE_COLUMNS
from connect.platform.common.errors import ConflictError, ValidationError

Precedence = Literal["warn", "latest_effective", "priority"]
PRECEDENCES: tuple[Precedence, ...] = get_args(Precedence)
PRECEDENCE_LABEL: dict[Precedence, str] = {
    "warn": "Warn only (no contract governs; today's behavior)",
    "latest_effective": "The contract that started last governs",
    "priority": "The contract with the lowest priority number governs",
}

Decision = Literal["approved", "rejected"]
MAX_NOTE = 500
MAX_MAP_NAME = 80
IGNORE = ""
"""A file column mapped to nothing is left out of the import."""


@dataclass(frozen=True, slots=True)
class PricingSettings:
    tenant_id: UUID
    versions_need_approval: bool = False
    contract_precedence: Precedence = "warn"
    updated_at: datetime | None = None
    updated_by: UUID | None = None


def precedence_of(value: object) -> Precedence:
    for found in PRECEDENCES:
        if found == value:
            return found
    raise ValidationError("contract precedence is warn, latest_effective or priority")


@dataclass(frozen=True, slots=True)
class VersionDecision:
    version_id: UUID
    tenant_id: UUID
    decision: Decision
    decided_by: UUID
    decided_at: datetime
    note: str = ""


def decide(
    version: FeeVersion, *, by: UUID, at: datetime, approve: bool, note: str
) -> VersionDecision:
    """A second person's decision on a version that waits. The person who saved it may not
    approve it; a version that needed no approval, or was decided, is not decided again."""
    if not version.needs_approval:
        raise ConflictError("this version did not need approval: it is already in use")
    if version.decision:
        raise ConflictError(f"this version was already {version.decision}")
    if approve and version.created_by is not None and version.created_by == by:
        raise ValidationError("a second person approves a version, not the one who saved it")
    text = " ".join(note.split())
    if len(text) > MAX_NOTE:
        raise ValidationError(f"a note is at most {MAX_NOTE} characters")
    if not approve and not text:
        raise ValidationError("say why the version is rejected")
    return VersionDecision(
        version_id=version.id,
        tenant_id=version.tenant_id,
        decision="approved" if approve else "rejected",
        decided_by=by,
        decided_at=at,
        note=text,
    )


def with_decision(version: FeeVersion, found: VersionDecision | None) -> FeeVersion:
    if found is None:
        return version
    return replace(
        version,
        decision=found.decision,
        decided_by=found.decided_by,
        decided_at=found.decided_at,
        decision_note=found.note,
    )


@dataclass(frozen=True, slots=True)
class WaitingSource:
    """Who saved versions recently, and how many: with the switch on they would wait."""

    source: str
    versions: int


@dataclass(frozen=True, slots=True)
class ApprovalPreview:
    """What switching approval on would change. Reads only."""

    turning_on: bool
    schedules: int
    recent_versions: int
    """Versions saved in the last `days` days; with the switch on each would have waited."""
    days: int
    by_source: tuple[WaitingSource, ...]
    waiting_now: int
    """Versions already waiting (when switching off: they stay waiting until decided)."""
    notes: tuple[str, ...] = ()


def approval_preview(
    versions: Sequence[FeeVersion], *, schedules: int, turning_on: bool, since: datetime, days: int
) -> ApprovalPreview:
    recent = [v for v in versions if v.created_at >= since]
    counts: dict[str, int] = {}
    for version in recent:
        source = version.by_module or ("a person" if version.created_by else "the system")
        counts[source] = counts.get(source, 0) + 1
    notes: list[str] = []
    if turning_on:
        notes.append("New versions wait for a second person; pricing keeps the version before.")
        if "intake" in counts:
            notes.append("Prices saved on Intake's fee schedule screen would wait too.")
    else:
        notes.append("New versions apply when saved, as before.")
    return ApprovalPreview(
        turning_on=turning_on,
        schedules=schedules,
        recent_versions=len(recent),
        days=days,
        by_source=tuple(WaitingSource(k, v) for k, v in sorted(counts.items())),
        waiting_now=sum(1 for v in versions if v.state == "waiting"),
        notes=tuple(notes),
    )


# ---- contract precedence --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Governing:
    """Which contract governs a payer (plan, entity, branch) on a day."""

    day: date
    precedence: Precedence
    in_force: tuple[Contract, ...]
    governing: Contract | None
    conflict: bool
    """More than one contract is in force and the precedence names none (`warn`)."""
    why: str


def _same_reach(one: Contract, other: Contract) -> bool:
    return (one.payer_id, one.plan_id, one.billing_entity_id, one.branch_id) == (
        other.payer_id,
        other.plan_id,
        other.billing_entity_id,
        other.branch_id,
    )


def governing(
    contracts: Sequence[Contract],
    *,
    payer_id: str,
    day: date,
    precedence: Precedence,
    plan_id: str = "",
    billing_entity_id: str = "",
    branch_id: UUID | None = None,
) -> Governing:
    """The contract that governs. Only the newest version of each family counts."""
    newest: dict[UUID, Contract] = {}
    for contract in contracts:
        kept = newest.get(contract.family_id)
        if kept is None or contract.version > kept.version:
            newest[contract.family_id] = contract
    probe = Contract(
        id=UUID(int=0),
        tenant_id=UUID(int=0),
        family_id=UUID(int=0),
        version=1,
        payer_id=payer_id,
        name="",
        effective_from=day,
        created_at=datetime.min,
        updated_at=datetime.min,
        plan_id=" ".join(plan_id.split()).upper(),
        billing_entity_id=billing_entity_id.strip(),
        branch_id=branch_id,
    )
    live = sorted(
        (c for c in newest.values() if _same_reach(c, probe) and c.covers(day)),
        key=lambda c: (c.effective_from, c.name.casefold()),
    )
    if not live:
        return Governing(day, precedence, (), None, False, "no contract is in force")
    if len(live) == 1:
        return Governing(day, precedence, tuple(live), live[0], False, "the only one in force")
    if precedence == "latest_effective":
        chosen = max(live, key=lambda c: (c.effective_from, c.version))
        return Governing(
            day, precedence, tuple(live), chosen, False, "it started last of those in force"
        )
    if precedence == "priority":
        ranked = [c for c in live if c.priority is not None]
        if ranked:
            chosen = min(ranked, key=lambda c: (c.priority or 0, c.effective_from))
            ties = [c for c in ranked if c.priority == chosen.priority]
            if len(ties) == 1:
                return Governing(
                    day,
                    precedence,
                    tuple(live),
                    chosen,
                    False,
                    f"it has the lowest priority number ({chosen.priority})",
                )
        return Governing(
            day,
            precedence,
            tuple(live),
            None,
            True,
            "two or more are in force and no single one has the lowest priority",
        )
    return Governing(
        day, precedence, tuple(live), None, True, "two or more are in force: a warning only"
    )


# ---- column maps --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ImportMap:
    id: UUID
    tenant_id: UUID
    name: str
    columns: Mapping[str, str] = field(default_factory=dict[str, str])
    """The file's column name (lower case, spaces collapsed) -> an import column, or empty to
    leave it out."""
    created_at: datetime | None = None
    created_by: UUID | None = None
    updated_at: datetime | None = None
    updated_by: UUID | None = None


def header_key(value: str) -> str:
    return " ".join(value.split()).lower()


def clean_columns(columns: Mapping[str, str]) -> dict[str, str]:
    """Each file column once, each to a column the import reads (or to nothing). Two file
    columns may not fill the same import column. A file column the map does not name keeps
    its own name, so a file with the fixed names needs no map."""
    found: dict[str, str] = {}
    used: dict[str, str] = {}
    if len(columns) > 60:
        raise ValidationError("a column map has at most 60 columns")
    for raw, target in columns.items():
        name = header_key(raw)
        if not name or len(name) > 80:
            raise ValidationError("a file column is named, at most 80 characters")
        goal = header_key(target)
        if goal and goal not in LINE_COLUMNS:
            raise ValidationError(f"{goal[:30]} is not a column the fee import reads")
        if goal and goal in used:
            raise ValidationError(f"{used[goal]} and {name} both fill {goal}")
        if goal:
            used[goal] = name
        found[name] = goal
    return found


def clean_import_map(found: ImportMap) -> ImportMap:
    name = " ".join(found.name.split())
    if not name:
        raise ValidationError("give the column map a name")
    if len(name) > MAX_MAP_NAME:
        raise ValidationError(f"a name is at most {MAX_MAP_NAME} characters")
    return replace(found, name=name, columns=clean_columns(found.columns))
