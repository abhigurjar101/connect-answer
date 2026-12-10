"""The work list: one status per order, its age, the time limit and the counts."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from connect.modules.intake.domain.queue import (
    WORK_STATUSES,
    age_words,
    over_limit,
    work_status,
)
from connect.modules.intake.domain.workflow import STAGES, Settings, clean_settings
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, TENANT, World
from connect.platform.common.errors import ValidationError

FIRST_PAGE = CPAP_FAX.split("\f")[0]


def _someone_else(text: str) -> str:
    return (
        text.replace("Testa Sampleton", "Rowan Exampleton")
        .replace("03/04/1957", "05/06/1960")
        .replace("ZZT0001234", "ZZT0009999")
        .replace("(555) 010-0142", "(555) 010-0188")
    )


def test_each_stage_and_state_maps_to_one_status() -> None:
    assert work_status("read", "needs_person").key == "indexing"
    assert work_status("sort", "running").key == "new_fax"
    assert work_status("patient", "needs_person").key == "patient_match"
    assert work_status("order", "needs_person").key == "order_match"
    assert work_status("qualify", "running").key == "qualification"
    assert work_status("documents", "waiting").key == "docs_missing"
    assert work_status("eligibility", "needs_person").key == "eligibility_manual"
    assert work_status("eligibility", "running").key == "eligibility"
    assert work_status("same_similar", "needs_person").key == "same_similar"
    assert work_status("authorization", "waiting").key == "auth_submitted"
    assert work_status("authorization", "needs_person").key == "auth_pending"
    assert work_status("registration", "waiting").key == "registration"
    assert work_status("review", "needs_person").key == "review"
    assert work_status("schedule", "waiting").key == "ready"
    assert work_status("handover", "running").key == "handover"
    # Finished and closed win over the stage they stopped at.
    assert work_status("schedule", "done").key == "finished"
    assert work_status("registration", "done", shadow=True).key == "shadow"
    assert work_status("documents", "closed").key == "closed"


def test_every_stage_has_a_status_and_every_status_is_listed_once() -> None:
    keys = [status.key for status in WORK_STATUSES]
    assert len(keys) == len(set(keys))
    for stage in STAGES:
        for state in ("running", "waiting", "needs_person"):
            assert work_status(stage, state) in WORK_STATUSES
    assert [s.key for s in WORK_STATUSES if not s.open] == ["shadow", "finished", "closed"]


def test_age_is_said_in_short_plain_words() -> None:
    assert age_words(timedelta(minutes=18)) == "18 min"
    assert age_words(timedelta(minutes=-5)) == "0 min"
    assert age_words(timedelta(hours=3, minutes=59)) == "3 h"
    assert age_words(timedelta(hours=47)) == "47 h"
    assert age_words(timedelta(days=2)) == "2 d"
    assert age_words(timedelta(days=3, hours=4)) == "3 d"


def test_only_an_open_order_past_the_limit_is_over() -> None:
    received = NOW - timedelta(hours=49)
    assert over_limit(work_status("documents", "waiting"), received, NOW, 48)
    assert not over_limit(work_status("documents", "waiting"), received, NOW, 50)
    # Exactly at the limit is not over.
    assert not over_limit(work_status("review", "needs_person"), NOW - timedelta(hours=48), NOW, 48)
    assert not over_limit(work_status("documents", "closed"), received, NOW, 48)
    assert not over_limit(work_status("schedule", "done"), received, NOW, 48)


def test_the_time_limit_setting_is_kept_between_1_and_240_hours() -> None:
    assert Settings().sla_hours == 48
    assert clean_settings(Settings(sla_hours=240)).sla_hours == 240
    for wrong in (0, 241):
        with pytest.raises(ValidationError, match="time limit"):
            clean_settings(Settings(sla_hours=wrong))


async def test_the_work_list_counts_each_status_and_the_tiles_in_one_call() -> None:
    world = World()
    waiting = await world.one(FIRST_PAGE)
    moving = await world.one(_someone_else(CPAP_FAX))
    assert (waiting.stage, moving.stage) == ("documents", "authorization")

    work = await world.desk.work(TENANT)
    statuses = {row.case.id: row.status.key for row in work.rows}
    assert statuses == {waiting.id: "docs_missing", moving.id: "auth_submitted"}
    counts = {status.key: count for status, count in work.counts}
    assert (counts["docs_missing"], counts["auth_submitted"], counts["review"]) == (1, 1, 0)
    assert work.open_count == 2
    assert (work.faxes_today, work.faxes_today_sorted) == (2, 2)
    assert (work.needs_person, work.over_limit, work.oldest_over) == (0, 0, "")
    assert all(row.age == "0 min" for row in work.rows)


async def test_an_order_over_the_time_limit_is_marked_and_a_closed_one_never_is() -> None:
    world = World()
    late = await world.one(FIRST_PAGE)
    closed = await world.one(_someone_else(FIRST_PAGE))
    await world.store.save_case(replace(world.case(closed), state="closed"))
    world.later(hours=50)

    work = await world.desk.work(TENANT)
    over = {row.case.id: row.over for row in work.rows}
    assert over == {late.id: True, closed.id: False}
    assert (work.over_limit, work.oldest_over) == (1, "2 d")
    assert next(row.age for row in work.rows if row.case.id == late.id) == "2 d"

    world.set_settings(sla_hours=72)
    assert (await world.desk.work(TENANT)).over_limit == 0


async def test_needs_a_person_counts_open_orders_waiting_on_a_person() -> None:
    world = World()
    case = await world.one(FIRST_PAGE.replace("ZZT0001234", "LAPSED0001"))
    # A problem found ahead raises an item, but the order itself waits for the doctor.
    assert (await world.desk.work(TENANT)).needs_person == 0
    await world.store.save_case(replace(world.case(case), state="needs_person"))
    work = await world.desk.work(TENANT)
    assert (work.needs_person, work.needs_person_statuses) == (1, 1)


async def test_faxes_today_is_the_clients_day_in_its_own_time_zone() -> None:
    world = World()
    world.set_settings(time_zone="America/New_York")
    case = await world.one(FIRST_PAGE)
    # 15:00 UTC is 10:00 in New York. Twelve hours on it is the next day in UTC and
    # still the same evening in New York.
    world.later(hours=12)
    work = await world.desk.work(TENANT)
    assert (work.faxes_today, work.faxes_today_sorted) == (1, 1)
    assert [(row.case.id, row.today) for row in work.rows] == [(case.id, True)]
    assert (await world.desk.live(TENANT)).faxes_today == 1
    # Past midnight in New York it is no longer today.
    world.later(hours=2)
    work = await world.desk.work(TENANT)
    assert work.faxes_today == 0 and not work.rows[0].today
    assert (await world.desk.live(TENANT)).faxes_today == 0
    # The fax came at midnight in Tokyo: for a client there it is today until the next one.
    world.set_settings(time_zone="Asia/Tokyo")
    assert (await world.desk.work(TENANT)).faxes_today == 1
    world.later(hours=10)
    assert (await world.desk.work(TENANT)).faxes_today == 0
