"""Confidence: worked out by code from the evidence, for each field, each step and the order.

All data is invented."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from uuid import UUID

from connect.integrations.ports import FieldQuestion, ProposedValue
from connect.modules.intake.domain.case import Case, ReadValue, Resolution, overall
from connect.modules.intake.domain.confidence import (
    OCR_UNCLEAR,
    OCR_UNREADABLE,
    Confidence,
    StepConfidence,
)
from connect.modules.intake.domain.extraction import (
    Box,
    CheckedValue,
    Line,
    Page,
    Proposal,
    check,
    reconcile,
)
from connect.modules.intake.domain.fields import BY_NAME
from connect.modules.intake.domain.workflow import stops_at_review
from connect.modules.intake.infrastructure.simulators import LabelReader, SimulatedEligibility
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, TENANT, USER, World, all_at

_BOX = Box(0.1, 0.1, 0.9, 0.2)


def _checked(name: str, value: str, quote: str, ocr: float | None = None) -> CheckedValue:
    page = Page(1, (Line(quote, _BOX, ocr),))
    found = check([page], BY_NAME, Proposal(name, value, 1, quote))
    assert isinstance(found, CheckedValue), found
    return found


MEMBER = ("member_id", "ZZT0001234", "Member ID: ZZT0001234")
PHONE = ("patient_phone", "(555) 010-0142", "Phone: (555) 010-0142")


# ---- fields -------------------------------------------------------------------------


def test_two_readings_that_agree_are_high() -> None:
    value = _checked(*MEMBER)
    field = reconcile(BY_NAME["member_id"], [value], [value])
    assert (field.status, field.confidence) == ("accepted", "high")
    assert "both readings" in field.why
    assert field.ocr is None


def test_one_reading_of_a_field_that_is_not_critical_is_medium() -> None:
    field = reconcile(BY_NAME["patient_phone"], [_checked(*PHONE)], [])
    assert (field.status, field.confidence) == ("accepted", "medium")
    assert "one reading" in field.why


def test_one_reading_of_a_critical_field_is_low_and_goes_to_a_person() -> None:
    field = reconcile(BY_NAME["member_id"], [_checked(*MEMBER)], [])
    assert (field.status, field.confidence) == ("needs_person", "low")


def test_readings_that_differ_are_low() -> None:
    other = _checked("member_id", "ZZT0009999", "Member ID: ZZT0009999")
    field = reconcile(BY_NAME["member_id"], [_checked(*MEMBER)], [other])
    assert (field.status, field.reason, field.confidence) == (
        "needs_person",
        "readings_differ",
        "low",
    )


def test_an_unclear_scan_lowers_high_to_medium() -> None:
    value = _checked(*MEMBER, ocr=OCR_UNCLEAR - 0.05)
    field = reconcile(BY_NAME["member_id"], [value], [value])
    assert (field.status, field.confidence) == ("accepted", "medium")
    assert "scan is unclear" in field.why
    assert field.ocr == OCR_UNCLEAR - 0.05


def test_a_scan_at_the_threshold_stays_high() -> None:
    value = _checked(*MEMBER, ocr=OCR_UNCLEAR)
    assert reconcile(BY_NAME["member_id"], [value], [value]).confidence == "high"


def test_a_scan_too_hard_to_read_sends_the_field_to_a_person() -> None:
    value = _checked(*PHONE, ocr=OCR_UNREADABLE - 0.1)
    field = reconcile(BY_NAME["patient_phone"], [value], [value])
    assert (field.status, field.reason, field.confidence) == (
        "needs_person",
        "hard_to_read",
        "low",
    )
    assert field.why == "the scan is hard to read here"
    assert field.values == ()


async def test_a_value_a_person_corrects_is_confirmed_and_keeps_the_ai_level() -> None:
    world = World()
    case = await world.one()
    phone = next(value for value in case.values if value.name == "patient_phone")
    assert (phone.source, phone.confidence) == ("ai", "high")

    same = world.engine.with_values(case, {"patient_phone": "(555) 010-0142"})
    assert same.values == case.values  # nothing changed, so nothing to confirm

    fixed = world.engine.with_values(case, {"patient_phone": "5550100999"})
    phone = next(value for value in fixed.values if value.name == "patient_phone")
    assert (phone.source, phone.confidence, phone.was, phone.changed) == (
        "person",
        "confirmed",
        "high",
        True,
    )


# ---- steps ----------------------------------------------------------------------------


class Without:
    """A second reader that misses some fields the first one finds."""

    def __init__(self, *names: str) -> None:
        self._names = names
        self._reader = LabelReader()

    def propose(
        self,
        *,
        data: bytes,
        content_type: str,
        text: object,
        fields: Sequence[FieldQuestion],
        pages: Sequence[int] | None = None,
    ) -> Sequence[ProposedValue]:
        found = self._reader.propose(
            data=data,
            content_type=content_type,
            text=text,  # pyright: ignore[reportArgumentType]
            fields=fields,
            pages=pages,
        )
        return [value for value in found if value.name not in self._names]


def _missing_second(world: World, *names: str) -> None:
    world.engine._outside = replace(world.outside, second=Without(*names))  # pyright: ignore


def _step(case: Case, stage: str) -> StepConfidence:
    found = next((step for step in case.steps if step.stage == stage), None)
    assert found is not None, [step.stage for step in case.steps]
    return found


async def test_a_clean_order_is_high_at_every_step() -> None:
    case = await World().one()
    for stage in ("sort", "read", "patient", "order", "qualify", "eligibility", "same_similar"):
        assert _step(case, stage).level == "high", _step(case, stage)
    assert _step(case, "patient").reason.startswith("The new patient")
    sure = overall(case)
    assert sure.level == "high"
    assert sure.high > 0 and sure.medium == sure.low == sure.confirmed == 0


async def test_a_patient_matched_on_every_identifier_is_high() -> None:
    world = World()
    await world.one()
    second = await world.one(CPAP_FAX.split("\f")[0].replace("E0601, E0562", "E0570"))
    assert _step(second, "patient").level == "high"
    assert "one more identifier" in _step(second, "patient").reason


async def test_a_patient_a_person_chose_is_confirmed() -> None:
    world = World()
    first = await world.one()
    lookalike = (
        CPAP_FAX.replace("ZZT0001234", "OTHER777")
        .replace("(555) 010-0142", "(555) 010-0177")
        .replace("75001", "75999")
    )
    second = await world.one(lookalike)
    item = world.open_item(second)
    second = await world.engine.resolve(TENANT, item.id, Resolution(str(first.patient_id)), by=USER)
    assert _step(second, "patient").level == "confirmed"
    # The same products are on an open order: filed there, which code proved.
    assert _step(second, "order").level == "high"


async def test_an_order_built_from_a_field_read_once_is_medium() -> None:
    world = World()
    _missing_second(world, "physician_name")
    case = await world.one()
    name = next(value for value in case.values if value.name == "physician_name")
    assert name.confidence == "medium"
    assert _step(case, "read").level == "medium"
    order = _step(case, "order")
    assert order.level == "medium" and "Ordering doctor" in order.reason


async def test_qualification_from_a_finding_read_once_is_medium() -> None:
    world = World()
    _missing_second(world, "finding:ahi")
    case = await world.one()
    assert _step(case, "qualify").level == "medium"


async def test_a_requirement_not_met_is_low() -> None:
    case = await World().one(CPAP_FAX.split("\f")[0])
    step = _step(case, "qualify")
    assert step.level == "low" and "The sleep study" in step.reason


async def test_a_qualification_by_a_person_is_confirmed() -> None:
    world = World()
    case = await world.one(CPAP_FAX.replace("E0601, E0562", "K0001"))
    item = world.open_item(case)
    case = await world.engine.resolve(TENANT, item.id, Resolution("qualifies"), by=USER)
    assert _step(case, "qualify").level == "confirmed"


async def test_a_simulated_eligibility_answer_is_medium() -> None:
    world = World()
    world.engine._outside = replace(world.outside, eligibility=SimulatedEligibility())  # pyright: ignore
    case = await world.one()
    assert _step(case, "eligibility").level == "medium"
    assert "stand-in" in _step(case, "eligibility").reason


# ---- the order --------------------------------------------------------------------------


def _case(*values: ReadValue, steps: tuple[StepConfidence, ...] = ()) -> Case:
    return Case(
        id=UUID(int=7),
        tenant_id=TENANT,
        fax_id=UUID(int=8),
        number="IN-000001",
        part=1,
        kind="new_order",
        documents=(),
        stage="review",
        state="running",
        created_at=NOW,
        updated_at=NOW,
        values=values,
        steps=steps,
    )


def _value(name: str, level: Confidence) -> ReadValue:
    return ReadValue(name, "x", "x", "person" if level == "confirmed" else "ai", confidence=level)


def test_overall_is_the_weakest_critical_field_or_step() -> None:
    high = _case(_value("member_id", "high"), steps=(StepConfidence("read", "high", "ok"),))
    assert overall(high).level == "high"
    # A person's confirmation counts as the strongest.
    mixed = _case(_value("member_id", "confirmed"), _value("patient_dob", "high"))
    assert overall(mixed).level == "high"
    assert overall(_case(_value("member_id", "confirmed"))).level == "confirmed"
    # A field that is not critical does not lower the order by itself.
    assert overall(_case(_value("member_id", "high"), _value("group_number", "medium"))).level == (
        "high"
    )
    weak = _case(
        _value("member_id", "high"),
        steps=(StepConfidence("eligibility", "medium", "Matched by a close name."),),
    )
    sure = overall(weak)
    assert sure.level == "medium" and "Eligibility" in sure.reason
    counts = overall(_case(_value("member_id", "high"), _value("group_number", "medium")))
    assert (counts.high, counts.medium, counts.low, counts.confirmed) == (1, 1, 0, 0)


# ---- review -----------------------------------------------------------------------------


def test_an_order_below_high_stops_at_review_even_in_automatic() -> None:
    assert not stops_at_review("automatic", gaps=False, by_hand=False, confidence="high")
    assert not stops_at_review("automatic", gaps=False, by_hand=False, confidence="confirmed")
    assert stops_at_review("automatic", gaps=False, by_hand=False, confidence="medium")
    assert stops_at_review("automatic", gaps=False, by_hand=False, confidence="low")
    assert stops_at_review("suggest", gaps=False, by_hand=False, confidence="high")


def _straight_to_review(world: World) -> None:
    world.set_settings(
        off=frozenset({"same_similar", "authorization", "registration"}),
        autonomy=all_at("automatic"),
    )


async def test_a_high_order_passes_review_in_automatic() -> None:
    world = World()
    _straight_to_review(world)
    case = await world.one()
    assert (case.stage, case.waiting_for) == ("schedule", "setup")
    assert _step(case, "review").level == "high"


async def test_a_medium_order_waits_at_review_in_automatic_and_a_person_confirms_it() -> None:
    world = World()
    _straight_to_review(world)
    world.engine._outside = replace(world.outside, eligibility=SimulatedEligibility())  # pyright: ignore
    case = await world.one()
    assert (case.stage, case.reason) == ("review", "ready_for_review")
    assert "confidence is Medium" in case.detail
    item = world.open_item(case)
    case = await world.engine.resolve(TENANT, item.id, Resolution("approve"), by=USER)
    assert case.stage == "schedule"
    assert _step(case, "review").level == "confirmed"


# ---- the numbers ------------------------------------------------------------------------


async def test_the_numbers_show_how_often_each_level_was_changed() -> None:
    world = World()
    _missing_second(world, "physician_name")
    case = await world.one()
    fixed = world.engine.with_values(case, {"physician_name": "Dr. Robin Sample"})
    await world.store.save_case(fixed)
    numbers = await world.desk.numbers(TENANT)
    rows = {row.level: row for row in numbers.calibration}
    assert rows["medium"].fields == 1 and rows["medium"].changed == 1
    assert rows["medium"].changed_percent == 100
    assert rows["high"].fields > 0 and rows["high"].changed == 0
    assert rows["low"].changed_percent is None
    assert sum(row.share_percent for row in rows.values()) in (99, 100, 101)
    assert numbers.fields_confirmed == 1
