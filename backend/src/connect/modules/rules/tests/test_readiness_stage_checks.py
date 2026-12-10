"""Stage 5 of the check library: financial clearance and the readiness review (feature
audit 2026-12-07, wave 3 verification, C0271 and C0276)."""

from __future__ import annotations

from connect.modules.rules.domain.catalog import BY_KEY, search


def test_financial_clearance_is_listed_and_says_nothing_carries_it_out_yet() -> None:
    check = BY_KEY["s5.financial_clearance"]
    assert (check.stage, check.klass, check.owner) == (5, "R", "billing")
    # Honest: no existing check performs it, so it can never show as passing.
    assert check.impl.kind == "none" and not check.impl.available
    assert check.default_severity == "warning"
    assert check.key in {c.key for c in search("financial clearance", available=False)}
    assert check.key not in {c.key for c in search("financial clearance", available=True)}


def test_the_readiness_review_is_carried_by_intakes_review_stage_before_scheduling() -> None:
    check = BY_KEY["s5.readiness_review"]
    assert (check.stage, check.klass) == (5, "R")
    assert (check.impl.kind, check.impl.key) == ("intake_stage", "review")
    assert check.impl.available
    assert "before it is scheduled" in check.description
