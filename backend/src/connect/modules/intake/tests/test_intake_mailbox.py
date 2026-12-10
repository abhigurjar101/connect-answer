# pyright: reportPrivateUsage=false
"""Intake mail read from the mailbox switched on for it on Integrations' Mailboxes screen:
every sender, only mail after it was switched on, its own place kept apart from the fax
mailbox's, and nothing taken twice. Synthetic data only."""

from __future__ import annotations

from datetime import timedelta

from connect.modules.intake.application.collector import FaxCollector
from connect.modules.intake.tests.fakes import NOW, TENANT, World
from connect.modules.intake.tests.test_collector import Mailbox, _mail

SWITCHED_ON = NOW - timedelta(minutes=30)


async def test_intake_mail_is_taken_from_any_sender_after_the_mailbox_was_switched_on() -> None:
    world = World()
    # No fax mailbox is named in Intake's Settings: the intake mailbox is read on its own.
    world.set_settings(fax_senders=("fax@faxservice.test",))
    collector = FaxCollector(world.store, world.engine, now=lambda: world.clock)
    before = await world.store.agent(TENANT)
    assert before is not None
    mailbox = Mailbox(
        [
            _mail("old", minutes=-45, sender="doctor@clinic.test"),
            _mail("m1", minutes=2, sender="doctor@clinic.test"),
        ]
    )
    taken, newest = await collector.collect_mailbox(TENANT, mailbox, start=SWITCHED_ON, since=None)
    assert taken.received == 1
    assert newest == NOW + timedelta(minutes=2)
    fax = next(iter(world.store.faxes.values()))
    assert fax.source == "email"
    assert len(world.store.cases) == 1
    # The fax mailbox's own place is not moved.
    agent = await world.store.agent(TENANT)
    assert agent is not None and agent.inbox_checked_at == before.inbox_checked_at

    # Read again from its own place: the message already taken is skipped, not downloaded.
    again, newest_again = await collector.collect_mailbox(
        TENANT, mailbox, start=SWITCHED_ON, since=newest
    )
    assert (again.received, again.duplicates) == (0, 1)
    assert mailbox.downloaded == ["m1"]
    assert mailbox.asked[1] == NOW + timedelta(minutes=2) - timedelta(minutes=10)
    assert newest_again == newest


async def test_nothing_is_read_for_an_organization_without_intake() -> None:
    world = World()
    world.store.agents.clear()
    collector = FaxCollector(world.store, world.engine, now=lambda: world.clock)
    mailbox = Mailbox([_mail("m1", minutes=2)])
    taken, newest = await collector.collect_mailbox(TENANT, mailbox, start=SWITCHED_ON, since=None)
    assert (taken.received, newest) == (0, None)
    assert mailbox.asked == []
