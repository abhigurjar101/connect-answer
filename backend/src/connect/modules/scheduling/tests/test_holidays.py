"""Repeating holidays: a fixed or floating day, the day it is observed on a weekend, and
generating closed days for the branches without making one twice. Names are invented."""

from __future__ import annotations

import builtins
from dataclasses import replace
from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from connect.modules.scheduling.application.holidays import HolidayInput, HolidayRules
from connect.modules.scheduling.application.service import SchedulingService
from connect.modules.scheduling.domain.holidays import (
    HolidayRule,
    check_years,
    clean_rule,
    falls_on,
    observed_on,
)
from connect.modules.scheduling.tests.fakes import FixedBranches, MemorySchedulingStore
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
NORTH = UUID("44444444-4444-4444-8444-444444444444")
SOUTH = UUID("55555555-5555-4555-8555-555555555555")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)


def _rule(**values: object) -> HolidayRule:
    base = HolidayRule(
        id=UUID(int=1),
        tenant_id=TENANT,
        title="Holiday",
        kind="fixed",
        month=1,
        day=1,
        created_at=NOW,
    )
    return replace(base, **values)  # type: ignore[arg-type]


def test_fixed_and_floating_days_and_the_observed_rules() -> None:
    july = _rule(month=7, day=4)
    assert falls_on(july, 2026) == date(2026, 7, 4)  # a Saturday
    assert observed_on(july, 2026) == date(2026, 7, 4)
    assert observed_on(replace(july, observed="nearest_weekday"), 2026) == date(2026, 7, 3)
    assert observed_on(replace(july, observed="next_monday"), 2026) == date(2026, 7, 6)
    assert observed_on(replace(july, observed="previous_friday"), 2027) == date(2027, 7, 2)
    thanksgiving = _rule(kind="floating", month=11, day=None, weekday=3, occurrence=4)
    assert falls_on(thanksgiving, 2026) == date(2026, 11, 26)
    memorial = _rule(kind="floating", month=5, day=None, weekday=0, occurrence=5)
    assert falls_on(memorial, 2026) == date(2026, 5, 25)
    leap = _rule(month=2, day=29)
    assert falls_on(leap, 2027) is None and falls_on(leap, 2028) == date(2028, 2, 29)


@pytest.mark.parametrize(
    "wrong",
    [
        {"title": "  "},
        {"month": 13},
        {"day": 31, "month": 4},
        {"kind": "floating", "day": None, "weekday": 7, "occurrence": 1},
        {"kind": "floating", "day": None, "weekday": 1, "occurrence": None},
        {"observed": "whenever"},
    ],
)
def test_a_wrong_rule_is_refused(wrong: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        clean_rule(_rule(**wrong))


def test_years_are_checked() -> None:
    assert list(check_years(2026, 2027)) == [2026, 2027]
    for first, last in ((2027, 2026), (2026, 2040), (1990, 1991)):
        with pytest.raises(ValidationError):
            check_years(first, last)


class MemoryHolidays:
    def __init__(self) -> None:
        self.rows: dict[UUID, HolidayRule] = {}

    async def list(self, tenant_id: UUID) -> builtins.list[HolidayRule]:
        return [r for r in self.rows.values() if r.tenant_id == tenant_id]

    async def get(self, tenant_id: UUID, rule_id: UUID) -> HolidayRule | None:
        found = self.rows.get(rule_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def add(self, rule: HolidayRule) -> None:
        self.rows[rule.id] = rule

    async def save(self, rule: HolidayRule) -> None:
        self.rows[rule.id] = rule


def _rig() -> tuple[HolidayRules, SchedulingService]:
    service = SchedulingService(
        MemorySchedulingStore(),
        FixedBranches({NORTH: "America/Chicago", SOUTH: ""}),
        now=lambda: NOW,
    )
    return HolidayRules(MemoryHolidays(), service, now=lambda: NOW), service


async def test_generating_closes_each_branch_once_and_keeps_a_day_already_changed() -> None:
    holidays, service = _rig()
    rule = await holidays.add(
        TENANT, USER, HolidayInput(title=" New  Year ", kind="fixed", month=1, day=1)
    )
    assert rule.title == "New Year" and rule.created_by == USER
    # South already has its own change of hours on New Year's Day 2027.
    await service.add_hour_exception(
        TENANT, USER, "branch", SOUTH, day=date(2027, 1, 1), stretches=(), reason="Inventory"
    )
    made = await holidays.generate(
        TENANT, USER, first_year=2027, last_year=2028, branch_ids=[NORTH, SOUTH]
    )
    assert sum(item.added for item in made) == 3
    kept = await service.hour_exceptions(
        TENANT, "branch", SOUTH, date(2027, 1, 1), date(2027, 1, 1)
    )
    assert [item.reason for item in kept] == ["Inventory"]
    north = await service.hour_exceptions(
        TENANT, "branch", NORTH, date(2027, 1, 1), date(2028, 1, 31)
    )
    assert [(item.day, item.stretches, item.reason) for item in north] == [
        (date(2027, 1, 1), (), "New Year"),
        (date(2028, 1, 1), (), "New Year"),
    ]
    again = await holidays.generate(
        TENANT, USER, first_year=2027, last_year=2028, branch_ids=[NORTH, SOUTH]
    )
    assert not any(item.added for item in again)


async def test_a_rule_for_one_branch_and_removing_a_rule() -> None:
    holidays, _service = _rig()
    rule = await holidays.add(
        TENANT,
        USER,
        HolidayInput(
            title="Founders Day",
            kind="floating",
            month=3,
            weekday=4,
            occurrence=1,
            branch_id=NORTH,
        ),
    )
    made = await holidays.generate(
        TENANT, USER, first_year=2027, last_year=2027, branch_ids=[SOUTH], rule_id=rule.id
    )
    assert [(item.branch_id, item.day) for item in made] == [(NORTH, date(2027, 3, 5))]
    removed = await holidays.remove(TENANT, rule.id)
    assert removed.active is False
    with pytest.raises(ConflictError):
        await holidays.remove(TENANT, rule.id)
    with pytest.raises(NotFoundError):
        await holidays.generate(
            TENANT, USER, first_year=2027, last_year=2027, branch_ids=[], rule_id=rule.id
        )
    with pytest.raises(ValidationError):
        await holidays.add(
            TENANT,
            USER,
            HolidayInput(title="Elsewhere", kind="fixed", month=1, day=2, branch_id=UUID(int=9)),
        )
