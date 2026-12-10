"""The family deductible in the benefits checks (wave 2): a met family deductible covers
each member, and a missing figure is never read as zero. Invented amounts only."""

from __future__ import annotations

from connect.modules.coverage.domain.verdict import Money, deductible_left


def _ded(level: str, remaining: int | None, total: int | None = 300000) -> Money:
    return Money("deductible", level, "in", total_cents=total, remaining_cents=remaining)


def test_the_smaller_amount_left_applies_when_both_are_given() -> None:
    assert deductible_left([_ded("individual", 80000), _ded("family", 0)], "in") == (0, "family")
    assert deductible_left([_ded("individual", 20000), _ded("family", 90000)], "in") == (
        20000,
        "individual",
    )


def test_one_amount_alone() -> None:
    assert deductible_left([_ded("individual", 50000)], "in") == (50000, "individual")
    assert deductible_left([_ded("family", 0)], "in") == (0, "family")
    # A family amount still to meet says nothing of the individual's.
    assert deductible_left([_ded("family", 90000)], "in") == (None, "")
    assert deductible_left([], "in") == (None, "")
    assert deductible_left([_ded("individual", None)], "in") == (None, "")
