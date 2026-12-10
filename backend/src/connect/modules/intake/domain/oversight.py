"""Watching the AI's work after the fact: suggestions from corrections, audit samples of
orders done at Automatic, each team member's audited accuracy, and the Shadow comparison.

Everything here only proposes. A suggestion waits for a person to approve it; a warning
waits for a person to move a team member back; "ready" is a suggestion with the numbers
behind it. Nothing changes a client's settings, rules or readers by itself.
"""

from __future__ import annotations

import random
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from connect.modules.intake.domain.case import Activity, Case
from connect.modules.intake.domain.quality import FieldCheck, field_label
from connect.modules.intake.domain.workflow import (
    OWNER,
    STAGE_LABEL,
    TEAM,
    Autonomy,
    Settings,
    Stage,
    SubEmployee,
)

MEMBER_NAME: dict[SubEmployee, str] = {member.key: member.name for member in TEAM}

# ---- suggestions from corrections ----------------------------------------------------


def sender_key(sender: str) -> str:
    """Who a fax came from, as one key: the domain of an email address, or the digits of a
    fax number, or the words as given. Business contact, not patient data."""
    text = sender.strip().casefold()
    if "@" in text:
        return text.rsplit("@", 1)[1]
    digits = "".join(char for char in text if char.isdigit())
    if len(digits) >= 10:
        return digits[-10:]
    return " ".join(text.split())[:80]


@dataclass(frozen=True, slots=True)
class LabelSuggestion:
    """People corrected one field, from one sender, where the right value sat after the
    same label, at least `count` times."""

    key: str
    field: str
    sender: str
    label: str
    count: int
    cases: tuple[UUID, ...]

    @property
    def text(self) -> str:
        return (
            f"Faxes from {self.sender} put the {field_label(self.field).lower()} after "
            f"'{self.label}'. People corrected it {self.count} times. Add this label as a "
            "hint for the readers."
        )


def label_suggestions(
    checks: Iterable[FieldCheck], senders: Mapping[UUID, str], learn_after: int
) -> tuple[LabelSuggestion, ...]:
    """Corrections that repeat: the same field, the same sender, the same label, at least
    `learn_after` times. `senders` gives each fax's sender. A correction with no label, or
    from a fax with no sender, is not counted."""
    groups: dict[tuple[str, str, str], list[UUID]] = {}
    for check in checks:
        if check.right or not check.label or check.fax_id is None:
            continue
        sender = sender_key(senders.get(check.fax_id, ""))
        if not sender:
            continue
        group = groups.setdefault((check.field, sender, check.label.casefold()), [])
        if check.case_id not in group:
            group.append(check.case_id)
    found: list[LabelSuggestion] = []
    labels: dict[tuple[str, str, str], str] = {}
    for check in checks:
        if check.label and check.fax_id is not None:
            sender = sender_key(senders.get(check.fax_id, ""))
            labels.setdefault((check.field, sender, check.label.casefold()), check.label)
    for (name, sender, label), cases in sorted(groups.items()):
        if len(cases) >= learn_after:
            found.append(
                LabelSuggestion(
                    key=f"label:{name}:{sender}:{label}",
                    field=name,
                    sender=sender,
                    label=labels[(name, sender, label)],
                    count=len(cases),
                    cases=tuple(cases),
                )
            )
    return tuple(found)


@dataclass(frozen=True, slots=True)
class RuleSuggestion:
    """People marked one requirement against what Intake judged, at least `count` times."""

    key: str
    requirement: str
    label: str
    hcpcs: str
    rule_set_id: UUID | None
    met_by_people: int
    """Times a person said met where Intake said not met or needs review."""
    not_met_by_people: int
    """Times a person said not met where Intake said met."""
    cases: tuple[UUID, ...]

    @property
    def count(self) -> int:
        return self.met_by_people + self.not_met_by_people

    @property
    def text(self) -> str:
        parts: list[str] = []
        if self.met_by_people:
            parts.append(f"marked it met {self.met_by_people} times where Intake did not")
        if self.not_met_by_people:
            parts.append(f"marked it not met {self.not_met_by_people} times where Intake did")
        return (
            f"'{self.label}' for {self.hcpcs}: people {' and '.join(parts)}. Draft a new "
            "version of the rule set to review this requirement."
        )


def rule_suggestions(cases: Iterable[Case], learn_after: int) -> tuple[RuleSuggestion, ...]:
    """Requirements people keep deciding the other way from Intake. Each case counts once
    per requirement."""
    met: dict[tuple[str, str], list[UUID]] = {}
    not_met: dict[tuple[str, str], list[UUID]] = {}
    labels: dict[tuple[str, str], str] = {}
    sets: dict[tuple[str, str], UUID] = {}
    for case in cases:
        marked = case.marked
        for check in case.checks:
            decided = marked.get(check.id)
            if decided is None:
                continue
            judged = check.outcome == "pass"
            if decided == judged:
                continue
            for code in check.hcpcs or ("",):
                key = (check.id, code)
                labels.setdefault(key, check.label)
                target = met if decided else not_met
                group = target.setdefault(key, [])
                if case.id not in group:
                    group.append(case.id)
                tree = next(
                    (tree for tree in case.rule_trees if tree.hcpcs == code),
                    None,
                )
                if tree is not None:
                    sets.setdefault(key, tree.rule_set_id)
    found: list[RuleSuggestion] = []
    for key in sorted(set(met) | set(not_met)):
        yes, no = met.get(key, []), not_met.get(key, [])
        if len(yes) + len(no) < learn_after:
            continue
        requirement, code = key
        found.append(
            RuleSuggestion(
                key=f"rule:{requirement}:{code}",
                requirement=requirement,
                label=labels[key],
                hcpcs=code,
                rule_set_id=sets.get(key),
                met_by_people=len(yes),
                not_met_by_people=len(no),
                cases=tuple(dict.fromkeys((*yes, *no))),
            )
        )
    return tuple(found)


# ---- audit sampling at Automatic -----------------------------------------------------


def at_automatic(case: Case, settings: Settings) -> tuple[SubEmployee, ...]:
    """The team members who did a stage of this finished order themselves at Automatic:
    the stage's step was decided by code (not confirmed by a person), no person approved
    it or did it by hand, and the member is at Automatic now. The level at the time is not
    kept, so the level now is used."""
    if case.state != "done" or case.shadow:
        return ()
    found: list[SubEmployee] = []
    for step in case.steps:
        if step.level == "confirmed":
            continue
        if f"approved:{step.stage}" in case.marks or f"by_hand:{step.stage}" in case.marks:
            continue
        member = OWNER[step.stage]
        if settings.level(member) == "automatic" and member not in found:
            found.append(member)
    return tuple(found)


def sampled(case_id: UUID, percent: float, seed: str) -> bool:
    """Whether an order is in the audit sample. Drawn from a random source seeded with the
    client's secret and the order, so drawing again for the same order gives the same
    answer and no order is sampled twice."""
    if percent <= 0:
        return False
    if percent >= 100:
        return True
    return random.Random(f"{seed}:{case_id}").random() * 100 < percent


AuditVerdict = Literal["right", "wrong"]


@dataclass(frozen=True, slots=True)
class AuditResult:
    """What a person found when checking one order after the fact."""

    case_id: UUID
    members: tuple[SubEmployee, ...]
    """The team members who did a stage at Automatic."""
    wrong_members: tuple[SubEmployee, ...]
    wrong_fields: tuple[str, ...]

    def right_for(self, member: SubEmployee) -> bool:
        if member in self.wrong_members:
            return False
        # A wrong field is the reading's: the Order Processor read it.
        return not (member == "order_processor" and self.wrong_fields)


MIN_AUDITED = 3
"""A team member is warned about only after this many audited orders: one or two say too
little."""


@dataclass(frozen=True, slots=True)
class MemberAudit:
    member: SubEmployee
    name: str
    level: Autonomy
    audited: int
    right: int
    warning: bool
    """Audited accuracy below the client's level, with enough audits to say so."""

    @property
    def percent(self) -> float | None:
        return round(100 * self.right / self.audited, 1) if self.audited else None

    @property
    def advice(self) -> str:
        if not self.audited:
            return "No audits yet."
        words = f"{self.right} of {self.audited} audited orders right ({self.percent}%)."
        if self.warning:
            return f"{words} Below your level. A person may move it back to Suggest."
        if self.audited < MIN_AUDITED:
            return f"{words} Too few audits to judge yet."
        return words


def member_audits(
    results: Iterable[AuditResult], settings: Settings, floor: int
) -> tuple[MemberAudit, ...]:
    """Each team member's audited accuracy. A warning never moves anyone: a person does."""
    audited: dict[SubEmployee, int] = {}
    right: dict[SubEmployee, int] = {}
    for result in results:
        for member in result.members:
            audited[member] = audited.get(member, 0) + 1
            right[member] = right.get(member, 0) + int(result.right_for(member))
    found: list[MemberAudit] = []
    for member in TEAM:
        count = audited.get(member.key, 0)
        good = right.get(member.key, 0)
        level = settings.level(member.key)
        warning = count >= MIN_AUDITED and 100 * good < floor * count and level == "automatic"
        found.append(MemberAudit(member.key, member.name, level, count, good, warning))
    return tuple(found)


# ---- the Shadow comparison -----------------------------------------------------------

READY_FOR_SUGGEST = (20, 95.0)
"""At least this many comparisons, agreeing at least this often, for "Ready for Suggest"."""
READY_FOR_AUTOMATIC = (50, 99.0)
"""For "Ready for Automatic"."""


@dataclass(frozen=True, slots=True)
class Disagreement:
    case_id: UUID
    number: str
    what: str
    """The field or the requirement, by name. No values."""


@dataclass(frozen=True, slots=True)
class ShadowRow:
    member: SubEmployee
    name: str
    stage: Stage
    step: str
    level: Autonomy
    compared: int
    agreed: int
    disagreements: tuple[Disagreement, ...]
    ready: str
    """"Ready for Suggest", "Ready for Automatic" or empty: a suggestion only."""

    @property
    def percent(self) -> float | None:
        return round(100 * self.agreed / self.compared, 1) if self.compared else None

    @property
    def basis(self) -> str:
        if not self.compared:
            return "Nothing to compare yet: staff have not settled this step on a Shadow order."
        return (
            f"The AI and staff agreed on {self.agreed} of {self.compared} "
            f"({self.percent}%) on orders in Shadow."
        )


def shadow_cases(
    cases: Iterable[Case], activity: Iterable[Activity]
) -> dict[UUID, set[SubEmployee]]:
    """Which team members were in Shadow on which orders: the order stopped in Shadow, or a
    team member wrote a Shadow line on it."""
    found: dict[UUID, set[SubEmployee]] = {}
    known = {case.id: case for case in cases}
    for line in activity:
        if line.kind == "shadow" and line.case_id is not None and line.case_id in known:
            found.setdefault(line.case_id, set()).add(line.sub)
    for case in known.values():
        if case.shadow:
            found.setdefault(case.id, set()).add(case.owner)
    return found


def _ready(level: Autonomy, compared: int, agreed: int) -> str:
    if not compared:
        return ""
    share = 100 * agreed / compared
    if level in ("shadow", "suggest") and (
        compared >= READY_FOR_AUTOMATIC[0] and share >= READY_FOR_AUTOMATIC[1]
    ):
        return "Ready for Automatic"
    if level == "shadow" and compared >= READY_FOR_SUGGEST[0] and share >= READY_FOR_SUGGEST[1]:
        return "Ready for Suggest"
    return ""


def shadow_report(
    cases: Sequence[Case], in_shadow: Mapping[UUID, set[SubEmployee]], settings: Settings
) -> tuple[ShadowRow, ...]:
    """What the AI would have done on Shadow orders, against what staff did.

    Two steps can be compared from what is kept. Reading (Order Processor): each field the
    AI read that staff then settled on the order agrees when staff kept the AI's value.
    Qualification (Qualification Checker): each requirement staff marked agrees when the
    mark is what Intake judged. The other steps' work happens outside Intake while it is in
    Shadow, so there is nothing kept to compare yet; they are listed with no numbers."""
    rows: dict[tuple[SubEmployee, Stage], list[tuple[UUID, str, str, bool]]] = {
        ("order_processor", "read"): [],
        ("qualification_checker", "qualify"): [],
    }
    for case in cases:
        members = in_shadow.get(case.id)
        if not members:
            continue
        # Reading runs whatever the level: it is compared when its owner was in Shadow.
        if "order_processor" in members or settings.level("order_processor") == "shadow":
            for value in case.values:
                if value.source == "person" and value.was is not None:
                    rows[("order_processor", "read")].append(
                        (case.id, case.number, field_label(value.name), not value.changed)
                    )
        marked = case.marked
        if "qualification_checker" in members or (
            settings.level("qualification_checker") == "shadow"
        ):
            for check in case.checks:
                decided = marked.get(check.id)
                if decided is not None:
                    rows[("qualification_checker", "qualify")].append(
                        (case.id, case.number, check.label, decided == (check.outcome == "pass"))
                    )
    found: list[ShadowRow] = []
    for member in TEAM:
        stages: list[Stage] = [stage for stage, owner in OWNER.items() if owner == member.key]
        for stage in stages:
            if stage in ("sort", "order", "done", "handover", "schedule"):
                continue
            lines = rows.get((member.key, stage), [])
            seen: dict[tuple[UUID, str], bool] = {}
            numbers: dict[UUID, str] = {}
            for case_id, number, what, agree in lines:
                seen[(case_id, what)] = seen.get((case_id, what), True) and agree
                numbers[case_id] = number
            agreed = sum(1 for ok in seen.values() if ok)
            level = settings.level(member.key)
            found.append(
                ShadowRow(
                    member=member.key,
                    name=member.name,
                    stage=stage,
                    step=STAGE_LABEL[stage],
                    level=level,
                    compared=len(seen),
                    agreed=agreed,
                    disagreements=tuple(
                        Disagreement(case_id, numbers[case_id], what)
                        for (case_id, what), ok in seen.items()
                        if not ok
                    )[:50],
                    ready=_ready(level, len(seen), agreed),
                )
            )
    return tuple(found)
