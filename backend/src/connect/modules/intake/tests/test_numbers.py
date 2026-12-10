"""Intake's numbers: what each one means on small hand-built data, empty data and nothing
to divide by, the rules that sort a payer's denial words, and usage counted the same way
every time. All data is invented."""

import asyncio
from dataclasses import replace
from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.intake.application.numbers import (
    Count,
    Denial,
    EligibilityWeek,
    FaxCounts,
    IntakeNumbers,
    OrderCounts,
    PayerAuths,
    SourceCount,
    Spread,
    StageTime,
    UsageCount,
    Window,
    payer_lines,
    rejection_lines,
    source_lines,
)
from connect.modules.intake.domain.numbers import (
    MEANS,
    UNITS,
    age_bucket,
    by_age,
    month_totals,
    order_value,
    percent,
    rejection_of,
    usage_days,
)
from connect.modules.intake.domain.orders import OrderItem
from connect.modules.intake.domain.rules import FeeLine
from connect.modules.intake.tests.fakes import TENANT, World
from connect.platform.common.errors import NotFoundError, ValidationError


class CannedFigures:
    """The database's counts, set by the test. It records the window it was asked for."""

    def __init__(self) -> None:
        self.windows: list[Window] = []
        self.fax_counts = FaxCounts()
        self.order_counts = OrderCounts()
        self.auths: list[PayerAuths] = []
        self.weeks: list[EligibilityWeek] = []
        self.denied: list[Denial] = []
        self.usage_rows: list[UsageCount] = []

    async def faxes(self, tenant_id: UUID, window: Window) -> FaxCounts:
        self.windows.append(window)
        return self.fax_counts

    async def fax_kinds(self, tenant_id: UUID, window: Window) -> list[Count]:
        return [Count("new_order", 3)]

    async def document_kinds(self, tenant_id: UUID, window: Window) -> list[Count]:
        return [Count("prescription", 3)]

    async def orders(self, tenant_id: UUID, window: Window) -> OrderCounts:
        return self.order_counts

    async def turnaround(self, tenant_id: UUID, window: Window) -> Spread:
        return Spread()

    async def ready_days(self, tenant_id: UUID, window: Window) -> Spread:
        return Spread()

    async def stage_times(self, tenant_id: UUID, window: Window) -> list[StageTime]:
        return []

    async def first_history(self, tenant_id: UUID) -> datetime | None:
        return None

    async def eligibility(self, tenant_id: UUID, window: Window) -> list[EligibilityWeek]:
        return self.weeks

    async def authorizations(self, tenant_id: UUID, window: Window) -> list[PayerAuths]:
        return self.auths

    async def denials(self, tenant_id: UUID, window: Window, *, limit: int) -> list[Denial]:
        return self.denied[:limit]

    async def sources(self, tenant_id: UUID, window: Window) -> list[SourceCount]:
        return []

    async def payer_names(self, tenant_id: UUID) -> dict[str, str]:
        return {"P1": "Sample Health"}

    async def usage(
        self, tenant_id: UUID, start: datetime, end: datetime, time_zone: str
    ) -> list[UsageCount]:
        return self.usage_rows


# ---- definitions --------------------------------------------------------------------


def test_every_number_has_one_plain_sentence() -> None:
    for key, sentence in MEANS.items():
        assert sentence.strip().endswith("."), key
        assert len(sentence) < 260, key


def test_a_share_with_nothing_to_divide_by_is_none() -> None:
    assert percent(0, 0) is None
    assert percent(3, 0) is None
    assert percent(1, 3) == 33
    assert percent(2, 2) == 100


@pytest.mark.parametrize(
    ("words", "bucket"),
    [
        ("Chart notes missing for the date of service", "missing_notes"),
        ("Clinical documentation not received", "missing_notes"),
        ("Insufficient documentation submitted", "missing_notes"),
        ("No face to face visit on file", "missing_notes"),
        ("Not medically necessary", "not_necessary"),
        ("Does not meet medical necessity criteria", "not_necessary"),
        ("Invalid HCPCS submitted", "wrong_form"),
        ("Wrong form used for this plan", "wrong_form"),
        ("Modifier KX required", "wrong_form"),
        ("Member already has same or similar equipment", "same_similar"),
        ("Duplicate of an earlier request", "same_similar"),
        ("Within the reasonable useful lifetime", "same_similar"),
        ("Member not eligible on date of service", "other"),
        ("", "other"),
        ("   ", "other"),
    ],
)
def test_denial_words_are_sorted_by_keyword_rules(words: str, bucket: str) -> None:
    assert rejection_of(words) == bucket


def test_same_or_similar_wins_over_other_reasons_in_the_same_words() -> None:
    assert rejection_of("Same or similar on file; notes missing") == "same_similar"
    assert rejection_of("Not medically necessary: notes missing") == "missing_notes"


def test_rejection_lines_show_every_reason_with_zero_for_none() -> None:
    lines = rejection_lines(
        [
            Denial(uuid4(), None, "P1", "", "Notes missing"),
            Denial(uuid4(), None, "P1", "", "Something new"),
        ]
    )
    assert [(line.key, line.count) for line in lines] == [
        ("missing_notes", 1),
        ("not_necessary", 0),
        ("wrong_form", 0),
        ("same_similar", 0),
        ("other", 1),
    ]
    assert all(line.count == 0 for line in rejection_lines([]))


def test_waiting_days_fall_into_four_buckets() -> None:
    assert [age_bucket(d) for d in (0, 2, 3, 5, 6, 10, 11, 400)] == [
        "0-2 days",
        "0-2 days",
        "3-5 days",
        "3-5 days",
        "6-10 days",
        "6-10 days",
        "More than 10 days",
        "More than 10 days",
    ]
    assert by_age([]) == [
        ("0-2 days", 0),
        ("3-5 days", 0),
        ("6-10 days", 0),
        ("More than 10 days", 0),
    ]


def test_an_orders_value_is_the_fee_schedule_charge_times_units() -> None:
    lines = [FeeLine("", "E0601", 10000, False), FeeLine("P1", "A7030", 2500, False)]
    items = (OrderItem("E0601", 1), OrderItem("A7030", 2), OrderItem("Z9999", 5))
    value = order_value(items, "P1", "2026-11-23", lines)
    assert (value.cents, value.priced) == (15000, True)
    nothing = order_value((OrderItem("Z9999", 1),), "P1", "2026-11-23", lines)
    assert (nothing.cents, nothing.priced) == (0, False)


def test_a_payer_line_divides_by_decided_requests_only() -> None:
    lines = payer_lines(
        [PayerAuths("P1", "Sample Health", 4, 1, 1, 3.0, 2, 1)],
        [
            EligibilityWeek("P1", date(2026, 11, 16), 5, 2),
            EligibilityWeek("P2", date(2026, 11, 16), 1, 0),
        ],
        {"P1": "Sample Health"},
    )
    first, second = lines
    assert (first.payer, first.sent, first.approved_percent, first.denied_percent) == (
        "Sample Health",
        4,
        50,
        50,
    )
    assert (first.eligibility_checks, first.eligibility_issues) == (5, 2)
    assert (second.payer, second.sent, second.approved_percent) == ("P2", 0, None)
    nothing_decided = payer_lines([PayerAuths("P1", "", 2, 0, 0, None, 0, 0)], [], {})
    assert nothing_decided[0].approved_percent is None


def test_source_lines_put_most_incomplete_first() -> None:
    lines = source_lines(
        [
            SourceCount("1", "Dr. Alpha", 10, 1),
            SourceCount("2", "", 4, 3),
            SourceCount("3", "C", 0, 0),
        ]
    )
    assert [(line.label, line.incomplete_percent) for line in lines] == [
        ("Not known", 75),
        ("Dr. Alpha", 10),
        ("C", None),
    ]


# ---- usage ----------------------------------------------------------------------------


def test_usage_has_every_day_and_unit_and_is_the_same_when_counted_again() -> None:
    rows = [
        (date(2026, 11, 2), "faxes_received", 3),
        (date(2026, 11, 2), "pages_read", 12),
        (date(2026, 11, 2), "faxes_received", 1),  # a second row for the same day adds
        (date(2026, 11, 4), "authorization_requests", 1),
        (date(2026, 10, 31), "faxes_received", 9),  # before the range: left out
        (date(2026, 11, 3), "made_up", 5),  # not a unit: left out
    ]
    first = usage_days(rows, date(2026, 11, 1), date(2026, 11, 4))
    again = usage_days(list(rows), date(2026, 11, 1), date(2026, 11, 4))
    assert first == again
    assert [line.day.day for line in first] == [1, 2, 3, 4]
    assert all(set(line.counts) == set(UNITS) for line in first)
    assert first[1].count("faxes_received") == 4 and first[1].count("pages_read") == 12
    assert first[3].count("authorization_requests") == 1
    assert sum(line.count("ai_calls") for line in first) == 0
    months = month_totals(first)
    assert months[0][0] == "2026-11" and months[0][1]["faxes_received"] == 4


def test_usage_through_the_service_counts_from_the_first_of_the_month() -> None:
    world = World()
    figures = CannedFigures()
    figures.usage_rows = [UsageCount(date(2026, 11, 20), "orders_created", 2)]
    numbers = IntakeNumbers(world.store, figures, now=lambda: world.clock)
    usage = asyncio.run(numbers.usage(TENANT, None, None))
    assert usage.start == date(2026, 11, 1) and usage.end == date(2026, 11, 23)
    assert usage.time_zone == "America/New_York"
    assert usage.months == (("2026-11", {**dict.fromkeys(UNITS, 0), "orders_created": 2}),)
    assert usage == asyncio.run(numbers.usage(TENANT, None, None))


# ---- the report -----------------------------------------------------------------------


def test_an_empty_period_gives_zeros_and_no_shares() -> None:
    world = World()
    numbers = IntakeNumbers(world.store, CannedFigures(), now=lambda: world.clock)
    report = asyncio.run(numbers.report(TENANT))
    assert (report.start, report.end) == (date(2026, 10, 25), date(2026, 11, 23))
    assert report.exception_percent is None
    assert report.touchless_percent is None
    assert report.first_time_percent is None
    assert report.orders_now == () and report.revenue.cents == 0
    assert [count for _label, count in report.stuck] == [0, 0, 0, 0]
    assert all(line.count == 0 for line in report.rejections)


def test_the_period_is_the_clients_days_and_filters_reach_the_database() -> None:
    world = World()
    figures = CannedFigures()
    numbers = IntakeNumbers(world.store, figures, now=lambda: world.clock)
    member = uuid4()
    report = asyncio.run(
        numbers.report(
            TENANT,
            start=date(2026, 11, 1),
            end=date(2026, 11, 1),
            payer_id=" P1 ",
            source="1234567890",
            member=member,
        )
    )
    window = figures.windows[0]
    # Midnight in New York is 04:00 UTC in November.
    assert window.start == datetime.fromisoformat("2026-11-01T00:00:00-04:00")
    assert window.end - window.start == timedelta(hours=25)  # the clocks go back that night
    assert (window.payer_id, window.source, window.member) == ("P1", "1234567890", member)
    assert report.filtered is True


def test_a_period_that_ends_before_it_starts_or_is_too_long_is_refused() -> None:
    world = World()
    numbers = IntakeNumbers(world.store, CannedFigures(), now=lambda: world.clock)
    with pytest.raises(ValidationError):
        asyncio.run(numbers.report(TENANT, start=date(2026, 11, 2), end=date(2026, 11, 1)))
    with pytest.raises(ValidationError):
        asyncio.run(numbers.report(TENANT, start=date(2025, 1, 1), end=date(2026, 11, 1)))


def test_without_the_database_counts_the_report_says_it_is_not_set_up() -> None:
    world = World()
    with pytest.raises(NotFoundError):
        asyncio.run(IntakeNumbers(world.store, None).report(TENANT))


def test_shares_come_from_the_counts() -> None:
    world = World()
    figures = CannedFigures()
    figures.fax_counts = FaxCounts(received=10, failed=1, rejected=1)
    figures.order_counts = OrderCounts(opened=8, with_order=7, finished=4, untouched=3)
    figures.auths = [
        PayerAuths("P1", "", 5, 3, 1, 2.0, 4, 3),
        PayerAuths("P2", "", 1, 0, 1, 9.0, 1, 0),
    ]
    numbers = IntakeNumbers(world.store, figures, now=lambda: world.clock)
    report = asyncio.run(numbers.report(TENANT))
    assert report.exception_percent == 20
    assert report.touchless_percent == 75
    assert report.first_time_percent == 60  # 3 of 5 first requests decided


def test_an_open_order_at_authorization_is_revenue_waiting_and_listed_with_initials() -> None:
    world = World()
    case = asyncio.run(world.one())
    assert case.stage == "authorization" and case.state == "waiting"
    order = asyncio.run(world.store.get_order(TENANT, case.order_id))  # pyright: ignore[reportArgumentType]
    assert order is not None
    world.store.fees = [FeeLine("", item.hcpcs, 1000, False) for item in order.items]
    world.later(days=4)
    numbers = IntakeNumbers(world.store, CannedFigures(), now=lambda: world.clock)
    report = asyncio.run(numbers.report(TENANT))
    (row,) = report.orders_now
    assert row.patient == "T.S." and row.number == case.number
    assert row.days_waiting == 4 and row.stage == "Prior authorization"
    assert dict((label, count) for label, count in report.stuck)["3-5 days"] == 1
    units = sum(max(1, item.units) for item in order.items)
    assert report.revenue.cents == 1000 * units and report.revenue.orders == 1
    assert report.revenue.unpriced == 0

    other_payer = asyncio.run(numbers.report(TENANT, payer_id="NOT-THIS-ONE"))
    assert other_payer.orders_now == () and other_payer.revenue.orders == 0

    world.store.fees = []
    unpriced = asyncio.run(numbers.report(TENANT))
    assert unpriced.revenue.cents == 0 and unpriced.revenue.unpriced == 1


def test_shadow_and_finished_orders_are_not_open() -> None:
    world = World()
    case = asyncio.run(world.one())
    asyncio.run(world.store.save_case(replace(world.case(case), shadow=True)))
    numbers = IntakeNumbers(world.store, CannedFigures(), now=lambda: world.clock)
    assert asyncio.run(numbers.report(TENANT)).orders_now == ()
