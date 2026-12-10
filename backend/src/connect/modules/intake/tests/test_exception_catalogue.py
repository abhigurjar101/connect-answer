"""GF14 (part 1): every "Needs you" reason has an exception category and a cause.

The table covers every reason (a new reason without a category fails here), the Needs you
list filters and counts by category, the Numbers count the period's items by category and
by cause, and without a filter the list is exactly as before. Synthetic data only."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import get_args

import pytest

from connect.modules.intake.api.routes import ItemModel
from connect.modules.intake.domain.case import Choice, NeedsYou
from connect.modules.intake.domain.exceptions import (
    CATALOGUE,
    CATEGORIES,
    CATEGORY_LABEL,
    CAUSE_LABEL,
    CAUSES,
    by_category,
    by_cause,
    exception_class,
    reasons_in,
)
from connect.modules.intake.domain.workflow import (
    AFTER_THE_FACT,
    REASON_LABEL,
    NeedsReason,
)
from connect.modules.intake.tests.fakes import TENANT, World
from connect.platform.common.errors import ValidationError
from connect.platform.common.ids import new_id

EVERY_REASON: tuple[NeedsReason, ...] = get_args(NeedsReason)


def test_every_reason_has_a_category_and_a_cause() -> None:
    missing = [reason for reason in EVERY_REASON if reason not in CATALOGUE]
    assert not missing, f"add these reasons to the exception catalogue: {missing}"
    for reason in EVERY_REASON:
        kind = CATALOGUE[reason]
        assert kind.category in CATEGORIES
        assert kind.cause in CAUSES
        assert REASON_LABEL[reason]
    # Every category and cause has words a person reads.
    assert set(CATEGORY_LABEL) == set(CATEGORIES)
    assert set(CAUSE_LABEL) == set(CAUSES)


def test_the_directive_categories_are_all_there() -> None:
    assert CATEGORIES == (
        "missing_information",
        "conflicting_information",
        "invalid_documentation",
        "qualification_failure",
        "quantity_discrepancy",
        "temporal_failure",
        "network_restriction",
        "authorization_issue",
        "integration_failure",
        "configuration_gap",
        "ai_processing_failure",
        "human_approval",
    )
    assert CAUSES == ("real_exception", "ai_mistake", "configuration_gap", "integration_limitation")


def test_reading_mistakes_are_told_apart_from_real_exceptions() -> None:
    assert exception_class("confirm_field").cause == "ai_mistake"
    assert exception_class("unreadable_fax").category == "ai_processing_failure"
    assert exception_class("doctor_not_responding").cause == "real_exception"
    assert exception_class("not_connected").category == "configuration_gap"
    assert exception_class("system_problem").cause == "integration_limitation"
    assert exception_class("configured_check").category == "qualification_failure"
    # A kind another module raises is known; one nobody knows is never an AI mistake.
    assert exception_class("order_system").category == "integration_failure"
    assert exception_class("something_new").cause == "real_exception"


def test_categories_name_their_reasons_and_unknown_ones_are_refused() -> None:
    assert "confirm_field" in reasons_in(["ai_processing_failure"])
    assert "denial" not in reasons_in(["ai_processing_failure"])
    assert reasons_in([]) == frozenset()
    with pytest.raises(ValidationError):
        reasons_in(["not_a_category"])
    counts = by_category({"confirm_field": 2, "denial": 1, "something_new": 1})
    assert counts["ai_processing_failure"] == 2
    assert counts["authorization_issue"] == 1
    assert counts["human_approval"] == 1
    assert set(counts) == set(CATEGORIES)
    causes = by_cause({"confirm_field": 2, "system_problem": 3})
    assert causes == {
        "real_exception": 0,
        "ai_mistake": 2,
        "configuration_gap": 0,
        "integration_limitation": 3,
    }


async def _items(world: World, *reasons: NeedsReason) -> None:
    case = await world.one()
    for number, reason in enumerate(reasons):
        await world.store.add_item(
            NeedsYou(
                id=new_id(),
                tenant_id=TENANT,
                case_id=case.id,
                reason=reason,
                sub="intake",
                stage=case.stage,
                detail=f"Sample {number}",
                choices=(Choice("done", "Done"),),
                created_at=world.clock + timedelta(minutes=number + 1),
            )
        )


async def test_the_needs_you_list_filters_and_counts_by_category() -> None:
    world = World()
    await _items(world, "confirm_field", "unknown_fax", "denial", "not_connected")
    everything, total = await world.desk.needs_page(TENANT, limit=500)
    # No filter: exactly the list as before.
    same, same_total = await world.desk.needs_page(TENANT, limit=500, categories=None)
    assert [i.id for i, _ in same] == [i.id for i, _ in everything] and same_total == total

    reading, count = await world.desk.needs_page(
        TENANT, limit=500, categories=["ai_processing_failure"]
    )
    assert count == len(reading)
    assert {item.reason for item, _case in reading} <= {
        r for r in EVERY_REASON if CATALOGUE[r].category == "ai_processing_failure"
    }
    assert {"confirm_field", "unknown_fax"} <= {item.reason for item, _case in reading}

    two, count_two = await world.desk.needs_page(
        TENANT, limit=500, categories=["authorization_issue", "configuration_gap"]
    )
    assert {item.reason for item, _case in two} == {"denial", "not_connected"}
    assert count_two == 2

    counts = await world.desk.open_by_category(TENANT)
    assert sum(counts.values()) == total
    assert counts["authorization_issue"] == 1 and counts["configuration_gap"] == 1

    with pytest.raises(ValidationError):
        await world.desk.needs_page(TENANT, categories=["nonsense"])


async def test_the_item_shows_its_category_and_keeps_it_once_settled() -> None:
    world = World()
    await _items(world, "denial")
    (item, case), *_rest = [
        (i, c) for i, c in await world.desk.needs(TENANT) if i.reason == "denial"
    ]
    shown = ItemModel.of(item, case.number, case)
    assert (shown.category, shown.cause) == ("authorization_issue", "real_exception")
    assert shown.category_label == "Authorization issue"
    settled = await world.store.get_item(TENANT, item.id)
    assert settled is not None

    await world.store.save_item(replace(settled, state="resolved", resolution="done"))
    kept = await world.store.get_item(TENANT, item.id)
    assert kept is not None and kept.state == "resolved"
    assert ItemModel.of(kept, case.number, case).category == "authorization_issue"


async def test_numbers_count_the_periods_items_by_category_and_cause() -> None:
    world = World()
    await _items(world, "confirm_field", "confirm_field", "denial", "system_problem", "audit_check")
    numbers = await world.desk.numbers(TENANT)
    categories = dict(numbers.by_category)
    causes = dict(numbers.by_cause)
    assert set(categories) == set(CATEGORIES)
    # An audit of a finished order is not an exception the order ran into.
    assert "audit_check" in AFTER_THE_FACT
    items = [i for i in world.store.needs.values() if i.reason not in AFTER_THE_FACT]
    assert sum(categories.values()) == len(items) == sum(causes.values())
    assert categories["authorization_issue"] >= 1
    assert causes["ai_mistake"] >= 2
    assert causes["integration_limitation"] >= 1
