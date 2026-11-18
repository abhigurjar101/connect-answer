# pyright: reportPrivateUsage=false
"""The weekly report: the week it covers, the summary, keeping it, and emailing it once."""

from datetime import UTC, date, datetime

from connect.modules.outreach.domain.weekly import (
    EmailStats,
    WeekNumbers,
    last_full_week,
    plain_suggestions,
    plain_summary,
    week_of,
)
from connect.modules.outreach.tests.fakes import TENANT, World
from connect.modules.outreach.tests.test_sending import _ready

MONDAY_MORNING = datetime(2026, 11, 23, 14, 0, tzinfo=UTC)  # 09:00 in New York


def test_weeks_run_monday_to_sunday() -> None:
    assert week_of(date(2026, 11, 19)) == (date(2026, 11, 16), date(2026, 11, 22))
    assert last_full_week(MONDAY_MORNING, "America/New_York") == (
        date(2026, 11, 16),
        date(2026, 11, 22),
    )


def test_the_plain_summary_and_suggestions_use_only_the_numbers() -> None:
    numbers = WeekNumbers(sent=40, first_emails=30, follow_ups=10, opened=4, replies=0, waiting=2)
    summary = plain_summary(numbers)
    assert "Sam sent 40 emails (30 first emails and 10 follow-ups)." in summary
    assert "2 hot leads are still waiting" in summary
    tips = plain_suggestions(numbers, (EmailStats(name="Intro", sent=40, opened=4, replied=0),))
    assert any("waiting" in tip for tip in tips)
    assert any("shorter email" in tip for tip in tips)
    assert plain_summary(WeekNumbers()) == "Sam sent no emails this week."


async def _world(**settings: object) -> World:
    world = World()
    world.writer = None
    world.now = datetime(2026, 11, 17, 15, 0, tzinfo=UTC)
    values: dict[str, object] = {"report_emails": ["boss@example.com"]}
    values.update(settings)
    await _ready(world, leads=3, **values)
    await world.sender.run(TENANT, administrator=True)
    world.now = MONDAY_MORNING
    return world


async def test_last_weeks_report_is_kept_and_emailed_once() -> None:
    world = await _world()
    report = await world.weekly.write_last_week(TENANT)
    assert report is not None
    assert report.period_start == date(2026, 11, 16)
    assert report.numbers.sent == 3
    assert report.emailed_at is not None
    [(to, subject, body)] = world.notifier.sent
    assert to == "boss@example.com"
    assert "3 sent" in subject
    assert "Emails sent: 3" in body
    assert "/app/sam?tab=results" in body
    # Running again changes nothing and sends nothing.
    await world.weekly.write_last_week(TENANT)
    assert len(world.notifier.sent) == 1
    assert len(await world.weekly.recent(TENANT)) == 1


async def test_the_report_is_kept_even_when_nobody_gets_the_email() -> None:
    world = await _world(report_emails=[], weekly_report=False)
    report = await world.weekly.write_last_week(TENANT)
    assert report is not None and report.emailed_at is None
    assert world.notifier.sent == []
    assert (await world.weekly.get(TENANT, report.id)).numbers.sent == 3


async def test_the_week_so_far_can_be_seen_any_time() -> None:
    world = await _world()
    world.now = datetime(2026, 11, 19, 15, 0, tzinfo=UTC)
    report = await world.weekly.this_week(TENANT)
    assert report.period_start == date(2026, 11, 16)
    assert report.numbers.sent == 3
    assert await world.weekly.recent(TENANT) == []


async def test_a_model_writes_the_summary_when_there_is_one() -> None:
    from connect.modules.outreach.tests.fakes import FakeWriter

    world = await _world()
    world.writer = FakeWriter(
        answers=["A steady week.\n- Reply to waiting leads.\n- Add more leads."]
    )
    report = await world.weekly.write_last_week(TENANT)
    assert report is not None
    assert report.summary == "A steady week."
    assert report.suggestions == ("Reply to waiting leads.", "Add more leads.")
    assert world.writer.asked[0][1].startswith("Emails sent: 3")


async def test_a_week_before_sam_was_hired_has_no_report() -> None:
    world = await _world()
    # Hired on the 17th: the week of the 9th to the 15th is not Sam's.
    world.now = datetime(2026, 11, 16, 14, 0, tzinfo=UTC)
    assert await world.weekly.write_last_week(TENANT) is None
    assert await world.weekly.recent(TENANT) == []


async def test_a_quiet_week_is_kept_but_not_emailed() -> None:
    world = World()
    world.writer = None
    world.now = datetime(2026, 11, 3, 15, 0, tzinfo=UTC)
    await _ready(world, leads=0, report_emails=["boss@example.com"])
    world.now = MONDAY_MORNING
    report = await world.weekly.write_last_week(TENANT)
    assert report is not None and report.numbers.sent == 0
    assert report.emailed_at is None
    assert world.notifier.sent == []
    assert len(await world.weekly.recent(TENANT)) == 1
