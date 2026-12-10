"""The member ID the payer returned keeps where in its answer it came from (feature audit
2026-12-07, wave 3 verification, C0475). Invented values."""

from __future__ import annotations

from connect.modules.coverage.tests.check_fakes import neutral_document
from connect.modules.coverage.tests.test_verdict import verdict


def test_a_member_id_that_differs_keeps_the_place_it_was_read_from() -> None:
    found = verdict(neutral_document(member_id="SYN9999999"))
    assert found.certainty("identity") == "no"
    (suggestion,) = found.suggestions
    assert (suggestion.field, suggestion.proposed, suggestion.record) == (
        "member_id",
        "SYN9999999",
        "policy",
    )
    assert suggestion.where.endswith(".memberId")
    answer = found.answer("identity")
    assert answer is not None
    assert suggestion.where in answer.sources


def test_a_member_id_that_matches_is_still_traced_to_the_answer() -> None:
    found = verdict(neutral_document())
    answer = found.answer("identity")
    assert answer is not None and answer.certainty == "yes"
    assert any(source.endswith(".memberId") for source in answer.sources)
