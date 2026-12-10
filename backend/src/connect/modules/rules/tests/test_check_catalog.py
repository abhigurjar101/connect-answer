"""The check catalog, the seven-stage map and the custom check building blocks, as pure
code. All values are invented."""

from __future__ import annotations

from collections import Counter
from datetime import date

import pytest

from connect.modules.rules.domain.catalog import (
    BY_KEY,
    CATALOG,
    PROCESS_FACTS,
    STAGE_COUNTS,
    mandatory_order_checks,
    search,
)
from connect.modules.rules.domain.custom import clean_custom_check, evaluate
from connect.modules.rules.domain.stages import (
    INTAKE_STAGE_MAP,
    StageFacts,
    gate,
    milestones,
    stage_map,
)
from connect.platform.common.errors import ValidationError

# The master prompt's library, per stage: (mandatory, recommended, optional).
CLASSES = {
    1: (2, 10, 4),
    2: (1, 12, 3),
    3: (1, 28, 3),
    4: (3, 12, 3),
    5: (5, 8, 4),
    6: (1, 13, 4),
    7: (0, 18, 5),
}


def test_the_catalog_has_the_140_checks_of_the_library() -> None:
    assert len(CATALOG) == len(BY_KEY) == 140
    assert Counter(c.stage for c in CATALOG) == STAGE_COUNTS
    for stage, (m, r, o) in CLASSES.items():
        counts = Counter(c.klass for c in CATALOG if c.stage == stage)
        assert (counts["M"], counts["R"], counts["O"]) == (m, r, o), stage


def test_every_entry_says_what_carries_it_out_or_that_nothing_does_yet() -> None:
    for check in CATALOG:
        assert check.label and check.description and check.owner and check.inputs
        if check.impl.kind == "process":
            assert check.impl.key in PROCESS_FACTS
        if check.impl.kind == "none":
            assert check.impl.key == "" and not check.impl.available
        for dependency in check.depends_on:
            assert dependency in BY_KEY
    assert any(not c.impl.available for c in CATALOG)


def test_defaults_mandatory_and_recommended_on_optional_off() -> None:
    for check in CATALOG:
        assert check.default_on == (check.klass != "O")
        assert check.default_severity == {"M": "error", "R": "warning", "O": "off"}[check.klass]


def test_search_filters_by_words_stage_class_and_availability() -> None:
    assert {c.key for c in search("authorization resolved", stage=5)} == {"s5.auth_resolved"}
    assert all(c.klass == "M" for c in search(klass="M"))
    assert all(c.stage == 7 and c.impl.available for c in search(stage=7, available=True))


def test_the_mandatory_order_check_is_authorization() -> None:
    assert mandatory_order_checks() == frozenset({"authorization_present"})


def test_intake_keeps_its_fifteen_stages_mapped_to_the_seven() -> None:
    # GF11 added "checks" (Configured checks), mapped to Qualification resolved.
    assert len(INTAKE_STAGE_MAP) == 15
    assert set(INTAKE_STAGE_MAP.values()) == set(range(1, 8))


def test_a_mandatory_failure_stops_qualification_despite_a_high_score() -> None:
    facts = StageFacts(
        order_status="open",
        has_items=True,
        qualification="met",
        mandatory_failed=("s5.auth_resolved",),
        score=0.98,
    )
    resolved = milestones(facts)[1]
    assert resolved.key == "qualification_resolved" and resolved.state == "not_reached"
    assert "no score overrides it" in resolved.detail
    assert not gate(facts.mandatory_failed, 0.98, 0.8)
    assert gate((), 0.98, 0.8) and not gate((), 0.5, 0.8)


def test_a_delivery_alone_does_not_make_an_order_billing_ready() -> None:
    delivered = StageFacts(order_status="done", has_items=True, delivery="delivered")
    found = {m.key: m for m in milestones(delivered)}
    assert found["billing_ready"].state == "not_reached"
    assert found["claim_paid"].state == "not_reached"
    ready = StageFacts(
        order_status="done", has_items=True, delivery="delivered", claim_statuses=("ready",)
    )
    assert {m.key: m for m in milestones(ready)}["billing_ready"].state == "reached"
    paid = StageFacts(order_status="done", delivery="delivered", claim_statuses=("void", "paid"))
    found = {m.key: m for m in milestones(paid)}
    assert found["claim_paid"].state == "reached"
    part = StageFacts(order_status="done", claim_statuses=("partly_paid",))
    assert {m.key: m for m in milestones(part)}["claim_paid"].state == "partly"


def test_the_map_follows_intakes_case_and_runs_stages_in_parallel() -> None:
    facts = StageFacts(
        order_status="open", has_items=True, intake_stage="qualify", intake_state="open"
    )
    found = stage_map(facts)
    states = {v.number: v.state for v in found.stages}
    assert states[1] == states[2] == "done"
    assert states[3] == "in_progress" and states[4] == "not_started"
    assert found.current == (3,)
    # Delivery planned while billing has a claim: two stages in progress.
    later = stage_map(
        StageFacts(
            order_status="open", has_items=True, delivery="planned", claim_statuses=("draft",)
        )
    )
    assert {6, 7} <= set(later.current)
    stopped = stage_map(StageFacts(order_status="cancelled", has_items=True))
    assert {v.state for v in stopped.stages if v.number >= 6} == {"stopped"}


def test_an_order_entered_by_a_person_is_not_tracked_for_intake_stages() -> None:
    found = stage_map(StageFacts(order_status="open", has_items=True))
    states = {v.number: v.state for v in found.stages}
    assert states[3] == states[5] == "not_tracked"
    assert milestones(StageFacts(order_status="open", has_items=True))[0].state == "reached"
    assert milestones(StageFacts(order_status="open", has_items=True))[1].state == "unknown"


def _body(block: dict[str, object], severity: str = "error") -> dict[str, object]:
    return {
        "key": "signed_first",
        "label": "Signed first",
        "stage": 3,
        "severity": severity,
        "block": block,
    }


def test_a_date_comparison_checks_two_dates_and_never_passes_on_a_missing_one() -> None:
    body = clean_custom_check(
        _body(
            {
                "type": "date_compare",
                "left": "intake.signed_date",
                "op": "on_or_before",
                "right": "delivery.delivered_on",
            }
        )
    )
    ok = evaluate(
        body, {"intake.signed_date": date(2026, 11, 1), "delivery.delivered_on": date(2026, 11, 3)}
    )
    assert ok.outcome == "pass" and ok.severity == "error"
    late = evaluate(
        body, {"intake.signed_date": "2026-11-05", "delivery.delivered_on": date(2026, 11, 3)}
    )
    assert late.outcome == "fail"
    missing = evaluate(body, {"intake.signed_date": date(2026, 11, 1)})
    assert missing.outcome == "needs_review" and "delivery.delivered_on" in missing.detail
    within = clean_custom_check(
        _body(
            {
                "type": "date_compare",
                "left": "order.order_date",
                "op": "within_days",
                "right": "today",
                "days": 30,
            }
        )
    )
    assert (
        evaluate(
            within, {"order.order_date": date(2026, 11, 20), "today": date(2026, 12, 6)}
        ).outcome
        == "pass"
    )


def test_a_number_calculation_and_a_cross_document_comparison() -> None:
    calc = clean_custom_check(
        _body(
            {
                "type": "number_calc",
                "terms": ["order.item_quantity_total"],
                "compare": "at_most",
                "value": 3,
            }
        )
    )
    assert evaluate(calc, {"order.item_quantity_total": 2.0}).outcome == "pass"
    assert evaluate(calc, {"order.item_quantity_total": 4.0}).outcome == "fail"
    same = clean_custom_check(
        _body(
            {
                "type": "field_compare",
                "left": "documents.prescription.physician_npi",
                "right": "documents.cmn.physician_npi",
                "match": "equal",
            }
        )
    )
    values = {
        "documents.prescription.physician_npi": "1000000004",
        "documents.cmn.physician_npi": "1000000004",
    }
    result = evaluate(same, values)
    assert result.outcome == "pass" and "1000000004" not in result.detail
    assert evaluate(same, values | {"documents.cmn.physician_npi": "1000000012"}).outcome == "fail"


def test_a_custom_check_is_structured_data_only() -> None:
    with pytest.raises(ValidationError):
        clean_custom_check(_body({"type": "python", "code": "print(1)"}))
    with pytest.raises(ValidationError):
        clean_custom_check(
            _body(
                {
                    "type": "date_compare",
                    "left": "order.item_count",
                    "op": "before",
                    "right": "today",
                }
            )
        )
    with pytest.raises(ValidationError):
        clean_custom_check({"key": "Bad Key", "label": "x", "stage": 3, "block": {}})


def test_fulfillment_complete_is_its_own_milestone_apart_from_billing_ready() -> None:
    """Audit C0109: delivered is not billing ready, and a completed order with no delivery
    recorded has not reached fulfillment."""
    delivered = StageFacts(order_status="done", has_items=True, delivery="delivered")
    found = {m.key: m for m in milestones(delivered)}
    assert list(found) == [
        "intake_complete",
        "qualification_resolved",
        "fulfillment_complete",
        "billing_ready",
        "claim_paid",
    ]
    assert found["fulfillment_complete"].state == "reached"
    assert found["billing_ready"].state == "not_reached"
    planned = StageFacts(order_status="open", has_items=True, delivery="planned")
    assert {m.key: m for m in milestones(planned)}["fulfillment_complete"].state == "partly"
    closed = StageFacts(order_status="done", has_items=True)
    assert {m.key: m for m in milestones(closed)}["fulfillment_complete"].state == "unknown"
    cancelled = StageFacts(order_status="cancelled", has_items=True)
    assert {m.key: m for m in milestones(cancelled)}["fulfillment_complete"].state == "not_reached"
