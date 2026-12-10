"""Trying a process on past orders: what would differ, from what is kept, never guessed.
All data is invented."""

from __future__ import annotations

import copy
from typing import Any
from uuid import UUID

from connect.modules.intake.domain.process import TEMPLATE_BY_KEY, process_of
from connect.modules.intake.domain.process_try import PastOrder, stop_reason, try_process


def _body(**parts: Any) -> dict[str, Any]:
    body = copy.deepcopy(dict(TEMPLATE_BY_KEY["standard"].body))
    body.update(parts)
    return body


def _order(**changes: Any) -> PastOrder:
    found: dict[str, Any] = {
        "case_id": UUID(int=1),
        "number": "IN-000001",
        "stage": "authorization",
        "state": "waiting",
        "ran": frozenset({"qualify", "eligibility", "same_similar"}),
        "marks": frozenset[str](),
        "facts": {"payer.id": "SHP01"},
    }
    found.update(changes)
    return PastOrder(**found)


STOP = {
    "key": "stop_shp",
    "name": "Check this payer",
    "at": "entering",
    "step": "authorization",
    "when": {"all": [{"fact": "payer.id", "op": "is", "value": "SHP01"}]},
    "then": [{"kind": "stop_for_person", "reason": "Check the payer"}],
}


def test_the_built_in_process_changes_nothing() -> None:
    result = try_process(process_of(_body()), [_order()])
    assert result.totals.tried == 1 and result.totals.differ == 0


def test_a_skip_a_stop_and_a_message_are_reported() -> None:
    rules = [
        {
            "key": "skip",
            "name": "Skip it",
            "at": "entering",
            "step": "same_similar",
            "then": [{"kind": "skip_step"}],
        },
        STOP,
        {
            "key": "tell",
            "name": "Tell",
            "at": "finished",
            "step": "eligibility",
            "then": [{"kind": "send_message", "template": "order_received"}],
        },
    ]
    [difference] = try_process(process_of(_body(rules=rules)), [_order()]).differences
    assert difference.steps_skipped == ("Same or Similar",)
    assert difference.stops_added == ("Check the payer",)
    assert difference.messages and "rule 'Tell'" in difference.messages[0]


def test_a_stop_made_before_and_no_longer_made_is_removed() -> None:
    old = _order(stops=("Check the payer",), facts={"payer.id": "OTHER"})
    [difference] = try_process(process_of(_body(rules=[STOP])), [old]).differences
    assert difference.stops_removed == ("Check the payer",) and not difference.stops_added
    assert stop_reason("Check the payer. From your rule 'x'") == "Check the payer"


def test_a_fact_not_kept_is_reported_as_unknown_and_never_guessed() -> None:
    rules = [
        {
            **STOP,
            "when": {"all": [{"fact": "eligibility.covered", "op": "is", "value": "no"}]},
        }
    ]
    result = try_process(process_of(_body(rules=rules)), [_order()])
    [difference] = result.differences
    assert difference.unknown_facts == ("eligibility.covered",)
    assert not difference.stops_added  # unknown is false
    assert any("not kept" in note for note in result.notes)
