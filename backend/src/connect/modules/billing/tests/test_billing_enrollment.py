"""An 834 enrollment file turned into steps a person chooses: end a policy, change its
dates, nothing to do, or a member with no policy here. Invented names and ids."""

from __future__ import annotations

from datetime import date
from uuid import UUID

from connect.integrations.ports import EnrollmentMember
from connect.modules.billing.application.enrollment import (
    EnrolledPolicy,
    apply_steps,
    plan,
    plan_step,
)

TENANT = UUID(int=1)
BY = UUID(int=2)
POLICY = UUID(int=3)
PERSON = UUID(int=4)
TODAY = date(2026, 12, 3)


class Policies:
    def __init__(self) -> None:
        self.known = {"MEM0001": [EnrolledPolicy(POLICY, PERSON, "2026-01-01", "")]}
        self.done: list[tuple[str, UUID, str, str]] = []

    async def matches(self, tenant_id: UUID, member_id: str) -> list[EnrolledPolicy]:
        return self.known.get(member_id, [])

    async def end(self, tenant_id: UUID, by: UUID, policy_id: UUID, ends: str) -> None:
        self.done.append(("end", policy_id, "", ends))

    async def set_dates(
        self, tenant_id: UUID, by: UUID, policy_id: UUID, starts: str, ends: str
    ) -> None:
        self.done.append(("dates", policy_id, starts, ends))


def test_each_maintenance_code_becomes_a_step() -> None:
    found = [EnrolledPolicy(POLICY, PERSON, "2026-01-01", "")]
    ended = plan_step(
        0,
        EnrollmentMember("MEM0001", "Sample", maintenance="024", coverage_end=date(2026, 11, 30)),
        found,
        TODAY,
    )
    assert ended.action == "end" and ended.ends == "2026-11-30"
    assert "0001" in ended.member and "MEM0001" not in ended.member
    no_end = plan_step(1, EnrollmentMember("MEM0001", "Sample", maintenance="024"), found, TODAY)
    assert no_end.ends == "2026-12-03"
    same = plan_step(
        2, EnrollmentMember("MEM0001", "Sample", coverage_start=date(2026, 1, 1)), found, TODAY
    )
    assert same.action == "none"
    moved = plan_step(
        3,
        EnrollmentMember("MEM0001", "Sample", maintenance="001", coverage_start=date(2026, 2, 1)),
        found,
        TODAY,
    )
    assert moved.action == "dates" and moved.starts == "2026-02-01"
    assert plan_step(4, EnrollmentMember("NOPE", "Other"), [], TODAY).action == "no_match"
    assert plan_step(5, EnrollmentMember("MEM0001", "Sample"), found * 2, TODAY).action == "several"


async def test_only_the_chosen_steps_are_done() -> None:
    policies = Policies()
    members = [
        EnrollmentMember("MEM0001", "Sample", maintenance="024", coverage_end=date(2026, 12, 31)),
        EnrollmentMember("MEM0002", "Nobody"),
    ]
    steps = await plan(policies, TENANT, members, TODAY)
    assert [s.action for s in steps] == ["end", "no_match"]
    assert await apply_steps(policies, TENANT, BY, steps, []) == []
    done = await apply_steps(policies, TENANT, BY, steps, [0, 1])
    assert [s.index for s in done] == [0]
    assert policies.done == [("end", POLICY, "", "2026-12-31")]
