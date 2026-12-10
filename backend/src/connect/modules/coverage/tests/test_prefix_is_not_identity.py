"""A member ID's prefix is a signal, never proof of the payer (feature audit 2026-12-07,
wave 3 verification). All names and numbers are invented."""

from __future__ import annotations

from connect.modules.coverage.domain.payers import Payer, match_payers


def test_a_matching_prefix_alone_never_names_a_payer() -> None:
    blue = Payer("BCBS1", "Blue Advantage HMO", member_prefixes=("XQB",))
    # The written name is nothing like the payer's: the prefix alone does not match it.
    assert match_payers("Sunrise Workers Fund", [blue], member_id="XQB123456789") == ()
    assert match_payers("", [blue], member_id="XQB123456789") == ()


def test_a_prefix_never_beats_a_payer_named_on_the_document() -> None:
    blue = Payer("BCBS1", "Blue Advantage HMO", member_prefixes=("XQB",))
    named = Payer("SUN01", "Sunrise Health Plan")
    found = match_payers("Sunrise Health Plan", [blue, named], member_id="XQB123456789")
    assert [g.payer.payer_id for g in found] == ["SUN01"]
    assert found[0].reasons == ("name",)
