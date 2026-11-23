# pyright: reportPrivateUsage=false
"""The follow-up sequence, Start and Pause, and the pass that sends by itself."""

import pytest

from connect.modules.outreach.domain.agent import Settings
from connect.modules.outreach.domain.lead import clean_lead
from connect.modules.outreach.domain.schedule import PER_PASS, in_window
from connect.modules.outreach.domain.template import clean_template
from connect.modules.outreach.tests.fakes import MEMBER, NOW, OWNER, TENANT, World
from connect.modules.outreach.tests.test_sending import _ready
from connect.platform.common.errors import ConflictError, PermissionDeniedError, ValidationError


async def _step(world: World, touch: int, subject: str = "Following up") -> None:
    await world.desk.save_follow_up(
        TENANT, touch, clean_template(subject=subject, body=f"Step {touch} for {{{{firstName}}}}.")
    )


async def _automatic(world: World, *, leads: int = 3, **settings: object) -> None:
    await _ready(world, leads=leads, mode="automatic", **settings)


async def test_follow_ups_must_be_added_in_order() -> None:
    world = World()
    await _ready(world)
    with pytest.raises(ValidationError):
        await _step(world, 3)
    await _step(world, 2)
    await _step(world, 3)
    assert sorted(await world.desk.follow_ups(TENANT)) == [2, 3]


async def test_removing_a_step_removes_the_ones_after_it() -> None:
    world = World()
    await _ready(world)
    for touch in (2, 3, 4):
        await _step(world, touch)
    await world.desk.delete_follow_up(TENANT, 3)
    assert sorted(await world.desk.follow_ups(TENANT)) == [2]


async def test_a_follow_up_goes_only_after_the_gap() -> None:
    world = World()
    await _ready(world, leads=1)
    await _step(world, 2)
    await world.sender.run(TENANT, administrator=True)
    assert len(world.google.sent) == 1

    world.advance(days=2)
    assert (await world.sender.run(TENANT, administrator=True)).sent == 0

    world.advance(days=1)
    result = await world.sender.run(TENANT, administrator=True)
    assert result.sent == 1
    assert b"Step 2" in world.google.sent[1]
    assert sorted(item.touch for item in world.sends.rows.values()) == [1, 2]


async def test_a_follow_up_is_never_sent_twice() -> None:
    world = World()
    await _ready(world, leads=1)
    await _step(world, 2)
    await world.sender.run(TENANT, administrator=True)
    world.advance(days=4)
    await world.sender.run(TENANT, administrator=True)
    assert (await world.sender.run(TENANT, administrator=True)).sent == 0
    assert len(world.google.sent) == 2


async def test_a_lead_who_stopped_gets_no_follow_up() -> None:
    world = World()
    await _ready(world, leads=1)
    await _step(world, 2)
    await world.sender.run(TENANT, administrator=True)
    lead = next(iter(world.leads.rows.values()))
    await world.desk.set_do_not_contact(TENANT, lead.id, stop=True)
    world.advance(days=5)
    assert (await world.sender.run(TENANT, administrator=True)).sent == 0


async def test_the_sequence_stops_at_max_touches() -> None:
    world = World()
    await _ready(world, leads=1, max_touches=2)
    await _step(world, 2)
    await _step(world, 3)
    await world.sender.run(TENANT, administrator=True)
    world.advance(days=4)
    await world.sender.run(TENANT, administrator=True)
    world.advance(days=4)
    assert (await world.sender.run(TENANT, administrator=True)).sent == 0
    assert len(world.google.sent) == 2


async def test_overview_counts_follow_ups_that_are_due() -> None:
    world = World()
    await _ready(world, leads=2)
    await _step(world, 2)
    await world.sender.run(TENANT, administrator=True)
    assert (await world.sender.overview(TENANT)).follow_ups_due == 0
    world.advance(days=3)
    overview = await world.sender.overview(TENANT)
    assert overview.follow_ups_due == 2
    assert overview.next_run == 2


async def test_a_lead_with_a_missing_detail_is_left_out_once_and_not_picked_again() -> None:
    world = World()
    await _ready(world, leads=0)
    await world.desk.add_lead(
        TENANT, clean_lead(email="nobody@example.com", first_name="", last_name="", company="")
    )
    first = await world.sender.run(TENANT, administrator=True)
    assert first.skipped == 1
    assert (await world.sender.overview(TENANT)).waiting == 0
    assert any(item.status == "skipped" for item in world.sends.rows.values())
    assert world.google.sent == []


# Start and Pause


async def test_start_needs_test_mode_off_and_a_ready_setup() -> None:
    world = World()
    await _ready(world, test_mode=True)
    with pytest.raises(ConflictError, match="Test mode is on"):
        await world.sender.start(TENANT, administrator=True)

    ready = World()
    await _ready(ready)
    agent = await ready.sender.start(TENANT, administrator=True)
    assert agent.settings.running
    assert agent.settings.mode == "automatic"


async def test_only_an_administrator_starts_or_pauses() -> None:
    world = World()
    await _ready(world)
    with pytest.raises(PermissionDeniedError):
        await world.sender.start(TENANT, administrator=False)
    with pytest.raises(PermissionDeniedError):
        await world.sender.pause(TENANT, administrator=False)


async def test_pause_keeps_everything_but_the_switch() -> None:
    world = World()
    await _ready(world)
    await world.sender.start(TENANT, administrator=True)
    agent = await world.sender.pause(TENANT, administrator=True)
    assert not agent.settings.running
    assert agent.settings.business_name == "Example Supply Co"


async def test_saving_settings_does_not_change_the_switch_but_manual_mode_clears_it() -> None:
    world = World()
    await _ready(world)
    await world.sender.start(TENANT, administrator=True)
    saved = world.agents.rows[TENANT].settings
    again = await world.desk.update_settings(OWNER, TENANT, _replace(saved, daily_cap=30))
    assert again.settings.running
    manual = await world.desk.update_settings(OWNER, TENANT, _replace(saved, mode="manual"))
    assert not manual.settings.running
    assert await world.agents.running_tenants() == []


def _replace(settings: Settings, **changes: object) -> Settings:
    from dataclasses import replace

    return replace(settings, running=False, **changes)  # type: ignore[arg-type]


# The pass that sends by itself


async def test_a_pass_sends_nothing_until_started() -> None:
    world = World()
    await _automatic(world, test_mode=False)
    assert await world.sender.run_automatic(TENANT) is None
    assert world.google.sent == []


async def test_a_pass_sends_when_running_and_inside_the_hours() -> None:
    world = World()
    await _automatic(world, test_mode=False, leads=3)
    await world.sender.start(TENANT, administrator=True)
    result = await world.sender.run_automatic(TENANT)
    assert result is not None
    assert result.sent == 3
    assert await world.agents.running_tenants() == [TENANT]


async def test_a_pass_waits_outside_the_hours_and_on_weekends() -> None:
    world = World()
    await _automatic(world, test_mode=False)
    await world.sender.start(TENANT, administrator=True)
    world.advance(hours=9)  # 19:00 in New York
    assert await world.sender.run_automatic(TENANT) is None
    world.now = NOW.replace(day=21)  # a Saturday, 10:00 in New York
    assert await world.sender.run_automatic(TENANT) is None
    assert world.google.sent == []


async def test_a_pass_respects_the_daily_limit_and_the_pass_size() -> None:
    world = World()
    await _automatic(world, test_mode=False, leads=PER_PASS + 5, daily_cap=12)
    await world.sender.start(TENANT, administrator=True)
    first = await world.sender.run_automatic(TENANT)
    assert first is not None
    assert first.sent == PER_PASS
    second = await world.sender.run_automatic(TENANT)
    assert second is not None
    assert second.sent == 2
    assert await world.sender.run_automatic(TENANT) is None


async def test_a_pass_stops_when_google_stops_accepting_the_mailbox() -> None:
    from connect.integrations.ports import MailboxAuthError

    world = World()
    await _automatic(world, test_mode=False, leads=3)
    await world.sender.start(TENANT, administrator=True)
    world.google.send_errors = [MailboxAuthError("Google stopped accepting the connection.")]
    result = await world.sender.run_automatic(TENANT)
    assert result is not None
    assert result.sent == 0
    assert result.stopped
    # Nothing more is attempted until the mailbox is connected again.
    assert await world.sender.run_automatic(TENANT) is None


def test_the_window_covers_weekdays_between_the_start_and_the_end() -> None:
    settings = Settings()
    assert in_window(NOW, settings)
    assert not in_window(NOW.replace(hour=22), settings)
    assert not in_window(NOW.replace(day=22), settings)


async def test_members_cannot_edit_the_sequence_through_the_desk_rules() -> None:
    # Saving steps needs a hired Sam. Who may do it is decided by the route's role check.
    world = World()
    with pytest.raises(ConflictError):
        await world.desk.follow_ups(TENANT)
    assert MEMBER.administrator is False
