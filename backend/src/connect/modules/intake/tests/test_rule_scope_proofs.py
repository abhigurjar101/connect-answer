"""Two limits on Intake's rules, proved (feature audit 2026-12-07, wave 3 verification):
the drafted Medicare sets never ask for a CMN by themselves (a historical CMN field is not
read as a current Medicare requirement; a person sets the flag), and a payer's own rule set
applies to that payer only. Invented data only."""

from __future__ import annotations

from uuid import UUID

from connect.modules.intake.application.qualification_rules import seed_body
from connect.modules.intake.domain.lcd_seeds import SEEDS
from connect.modules.intake.domain.rules import Requirement, RuleSet, rules_for

PRESCRIPTION = Requirement("document", "prescription", "A signed prescription")


def test_no_drafted_medicare_set_asks_for_a_cmn_by_itself() -> None:
    for seed in SEEDS:
        assert "cmn" not in seed_body(seed, None), seed.lcd.id


def test_a_payers_own_set_applies_to_that_payer_only() -> None:
    base = RuleSet(UUID(int=1), "medicare", "E0601", "", 1, (PRESCRIPTION,))
    acme = RuleSet(UUID(int=2), "client", "E0601", "ACME", 1, (PRESCRIPTION,))
    every = RuleSet(UUID(int=3), "client", "E0601", "", 1, (PRESCRIPTION,))
    assert rules_for("E0601", "ACME", [base, acme, every]) == (base, acme)
    # Another payer gets the client's set for every payer, never ACME's.
    assert rules_for("E0601", "BETA", [base, acme, every]) == (base, every)
    assert rules_for("E0601", "BETA", [acme]) == ()
