"""An 834 enrollment file, turned into proposed changes to the organization's policies.

A payer or a plan sponsor sends an 834 to say who is covered, from when and until when. It
arrives as a claim file does (uploaded by a person, or fetched). Each member is matched to
the person's policy by member id. What it says is shown as a step a person chooses: end a
policy (maintenance 024), change its dates (001, 021, 030), or nothing to do. A member with
no policy here is listed for a person to add by hand; nothing creates a person or a policy
by itself. The policy changes are coverage's own, done through `EnrollmentPolicies`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal, Protocol
from uuid import UUID

from connect.integrations.ports import EnrollmentMember

StepAction = Literal["end", "dates", "none", "no_match", "several"]

MAINTENANCE = {
    "001": "Change",
    "021": "Add",
    "024": "End",
    "025": "Reinstate",
    "030": "Audit",
}


@dataclass(frozen=True, slots=True)
class EnrolledPolicy:
    policy_id: UUID
    contact_id: UUID
    starts: str
    ends: str


class EnrollmentPolicies(Protocol):
    async def matches(self, tenant_id: UUID, member_id: str) -> list[EnrolledPolicy]:
        """The active policies carrying this member id."""
        ...

    async def end(self, tenant_id: UUID, by: UUID, policy_id: UUID, ends: str) -> None: ...

    async def set_dates(
        self, tenant_id: UUID, by: UUID, policy_id: UUID, starts: str, ends: str
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class EnrollmentStep:
    index: int
    member: str
    """The member's name and the last four of the member id: enough for a person to know
    whom it is about."""
    maintenance: str
    action: StepAction
    note: str
    policy_id: UUID | None = None
    contact_id: UUID | None = None
    starts: str = ""
    ends: str = ""


def _iso(day: date | None) -> str:
    return day.isoformat() if day is not None else ""


def _who(member: EnrollmentMember) -> str:
    name = " ".join(p for p in (member.first_name, member.last_name) if p)
    tail = member.member_id[-4:] if member.member_id else ""
    return f"{name} (member id ending {tail})" if tail else name


def plan_step(
    index: int, member: EnrollmentMember, found: Sequence[EnrolledPolicy], today: date
) -> EnrollmentStep:
    """What one member asks of the policies found for its member id."""
    code = member.maintenance or "021"
    who = _who(member)
    words = MAINTENANCE.get(code, code)
    if not found:
        return EnrollmentStep(
            index, who, words, "no_match", "No active policy has this member id: add it by hand."
        )
    if len(found) > 1:
        return EnrollmentStep(
            index, who, words, "several", "More than one policy has this member id: change by hand."
        )
    policy = found[0]
    if code == "024":
        ends = _iso(member.coverage_end) or today.isoformat()
        if policy.ends and policy.ends <= ends:
            return EnrollmentStep(
                index,
                who,
                words,
                "none",
                "The policy already ends then.",
                policy_id=policy.policy_id,
                contact_id=policy.contact_id,
            )
        return EnrollmentStep(
            index,
            who,
            words,
            "end",
            f"End the policy on {ends}.",
            starts=policy.starts,
            ends=ends,
            policy_id=policy.policy_id,
            contact_id=policy.contact_id,
        )
    starts = _iso(member.coverage_start) or policy.starts
    ends = _iso(member.coverage_end) or ("" if code == "025" else policy.ends)
    if starts == policy.starts and ends == policy.ends:
        return EnrollmentStep(
            index,
            who,
            words,
            "none",
            "The policy already says this.",
            policy_id=policy.policy_id,
            contact_id=policy.contact_id,
        )
    return EnrollmentStep(
        index,
        who,
        words,
        "dates",
        f"Dates from {starts or 'not known'} to {ends or 'open'}"
        f" (now {policy.starts or 'not known'} to {policy.ends or 'open'}).",
        starts=starts,
        ends=ends,
        policy_id=policy.policy_id,
        contact_id=policy.contact_id,
    )


async def plan(
    policies: EnrollmentPolicies, tenant_id: UUID, members: Sequence[EnrollmentMember], today: date
) -> list[EnrollmentStep]:
    steps: list[EnrollmentStep] = []
    for index, member in enumerate(members):
        found = await policies.matches(tenant_id, member.member_id) if member.member_id else []
        steps.append(plan_step(index, member, found, today))
    return steps


async def apply_steps(
    policies: EnrollmentPolicies,
    tenant_id: UUID,
    by: UUID,
    steps: Sequence[EnrollmentStep],
    chosen: Sequence[int],
) -> list[EnrollmentStep]:
    """Does the chosen steps; others are left. Returns what was done."""
    wanted = set(chosen)
    done: list[EnrollmentStep] = []
    for step in steps:
        if step.index not in wanted or step.policy_id is None:
            continue
        if step.action == "end":
            await policies.end(tenant_id, by, step.policy_id, step.ends)
        elif step.action == "dates":
            await policies.set_dates(tenant_id, by, step.policy_id, step.starts, step.ends)
        else:
            continue
        done.append(step)
    return done
