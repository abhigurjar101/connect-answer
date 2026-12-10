"""Checks run ahead keep the payer and member they were run for when saved (B1). Synthetic
data only."""

from __future__ import annotations

from connect.modules.intake.domain.case import AheadCheck
from connect.modules.intake.infrastructure.repository import (
    _ahead,  # pyright: ignore[reportPrivateUsage]
    _ahead_json,  # pyright: ignore[reportPrivateUsage]
)
from connect.modules.intake.tests.fakes import NOW


def test_a_saved_check_keeps_its_payer_and_member() -> None:
    check = AheadCheck("eligibility", NOW, True, "active", payer_id="P-1", member_id="M-1")
    [back] = _ahead(_ahead_json([check]))
    assert back == check
    assert not back.for_same("P-2", "M-1")


def test_a_check_saved_before_the_payer_was_recorded_reads_as_unknown() -> None:
    [old] = _ahead([["eligibility", NOW.isoformat(), True, "active"]])
    assert (old.payer_id, old.member_id) == (None, None)
    assert old.for_same("P-2", "M-9")
