"""Two readings by the same method are one reading: agreement adds nothing."""

from __future__ import annotations

from dataclasses import replace

from connect.modules.intake.application.reader import method_of, same_method
from connect.modules.intake.domain.case import overall
from connect.modules.intake.domain.extraction import (
    READ_ONCE,
    Box,
    CheckedValue,
    Evidence,
    reconcile,
)
from connect.modules.intake.domain.fields import BY_NAME
from connect.modules.intake.infrastructure.simulators import LabelReader
from connect.modules.intake.tests.fakes import SecondLabelReader, World


def _value(value: str) -> CheckedValue:
    return CheckedValue(
        "member_id", value, value, Evidence(1, f"Member ID: {value}", Box(0, 0, 1, 1))
    )


def test_every_reader_has_a_stable_method_name() -> None:
    assert method_of(LabelReader()) == "label_rules"
    assert method_of(SecondLabelReader()) == "test_second_method"

    class Unnamed:
        def propose(self, **kwargs: object) -> list[object]:
            return []

    assert method_of(Unnamed()) == "Unnamed"  # pyright: ignore[reportArgumentType]
    assert same_method(LabelReader(), LabelReader())
    assert not same_method(LabelReader(), SecondLabelReader())


def test_agreement_by_the_same_method_is_never_high() -> None:
    spec = BY_NAME["member_id"]
    two = reconcile(spec, [_value("ZZT1")], [_value("ZZT1")])
    assert (two.status, two.confidence) == ("accepted", "high")
    once = reconcile(spec, [_value("ZZT1")], [_value("ZZT1")], same_method=True)
    assert (once.status, once.reason, once.confidence) == ("accepted", "read_once", "medium")
    assert once.why == READ_ONCE
    # Readings that disagree still go to a person, whatever the method.
    differ = reconcile(spec, [_value("ZZT1")], [_value("ZZT2")], same_method=True)
    assert differ.status == "needs_person"


async def test_one_reader_in_both_places_stops_the_order_for_a_person() -> None:
    world = World()
    world.engine._outside = replace(world.outside, second=world.outside.first)  # pyright: ignore[reportPrivateUsage]
    case = await world.one()
    member = next(value for value in case.values if value.name == "member_id")
    assert member.confidence == "medium"
    assert member.why.startswith("Read once only")
    # The review floor sees an order below high.
    assert overall(case).level != "high"
