"""How a coverage eligibility check is given back to Intake through its port: answered with
code's decision, still with the payer, for a person, or not known to the payer. All names
and numbers are invented."""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID

from connect.composition.coverage.eligibility import outcome_of
from connect.modules.coverage.domain.answer import NormalisedAnswer, Traced
from connect.modules.coverage.domain.checks import Check, CheckState, ConfidenceReason

NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)


def _check(state: CheckState, **changes: object) -> Check:
    base = Check(
        id=UUID("88888888-8888-4888-8888-888888888881"),
        tenant_id=UUID("11111111-1111-4111-8111-111111111111"),
        state=state,
        payer_id="SYN01",
        source_payer_id="SYN01",
        source="fake",
        service_types=("12",),
        service_date=date(2026, 11, 27),
        requested_at=NOW,
        updated_at=NOW,
    )
    from dataclasses import replace

    return replace(base, **changes)  # pyright: ignore[reportArgumentType]


def test_an_answer_carries_codes_decision() -> None:
    answer = NormalisedAnswer(
        coverage="active",
        copay_cents=Traced(500, "x"),
        dme_covered=Traced(True, "y"),
        plan_name=Traced("Synthetic Gold", "z"),
    )
    found = outcome_of(
        _check(
            "complete",
            answer=answer,
            decision="unclear",
            reasons=(ConfidenceReason("identity_matches", False, 20, "Name differs."),),
            simulated=True,
        )
    )
    assert found.state == "answered" and not found.clear and found.reasons == ("Name differs.",)
    assert found.answer is not None and found.answer.active and found.answer.copay_cents == 500
    assert found.answer.covered is True and found.answer.simulated
    assert outcome_of(_check("complete", answer=answer, decision="clear")).clear


def test_other_states() -> None:
    assert outcome_of(_check("in_progress")).state == "pending"
    assert outcome_of(_check("payer_error")).state == "pending"
    waiting = outcome_of(_check("waiting_for_details", note="Patient date of birth is missing"))
    assert waiting.state == "needs_person" and "birth" in waiting.detail
    assert outcome_of(_check("rejected", note="The payer rejected the request.")).state == (
        "not_found"
    )
    refused = outcome_of(
        _check("rejected", note="The provider rejected it.", problems=("request:50",))
    )
    assert refused.state == "rejected" and refused.check_id is not None
    assert refused.detail == (
        "The eligibility request was rejected: payer code 50 (Provider ineligible for inquiries)."
    )
    unknown = outcome_of(_check("complete", answer=NormalisedAnswer(coverage="unknown")))
    assert unknown.state == "not_found"
