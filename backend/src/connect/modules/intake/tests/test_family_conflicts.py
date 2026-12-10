"""Family deductible conflicts on one benefits answer (wave 2). Invented amounts only."""

from __future__ import annotations

from connect.modules.intake.domain.accuracy import family_conflicts


def test_amounts_that_disagree_are_conflicts() -> None:
    facts = {
        "eligibility.deductible_remaining_minor": 60000,
        "eligibility.deductible_total_minor": 50000,
        "eligibility.family_deductible_remaining_minor": 10000,
        "eligibility.family_deductible_total_minor": 40000,
    }
    found = family_conflicts(facts)
    assert len(found) == 2
    assert any("individual deductible left" in f for f in found)
    assert any("more than the family deductible" in f for f in found)


def test_missing_figures_are_never_a_conflict() -> None:
    assert family_conflicts({}) == ()
    assert family_conflicts({"eligibility.family_deductible_remaining_minor": 10000}) == ()
