"""Comments, reasons per note type, buckets, queues with shifts, "today" counts and
reminders. All names invented."""

from datetime import UTC, datetime, time
from uuid import UUID, uuid4

import pytest

from connect.modules.workqueue.application.organize import UNASSIGNED_KIND, WorkOrganizer
from connect.modules.workqueue.application.service import WorkQueueService
from connect.modules.workqueue.domain.lists import DEFAULT_LISTS
from connect.modules.workqueue.domain.organize import (
    Shift,
    clean_bucket,
    on_shift,
    pick,
    reminder_due,
)
from connect.modules.workqueue.domain.work import Item
from connect.modules.workqueue.tests.fakes import FixedLists, FixedMembers, MemoryWorkStore
from connect.modules.workqueue.tests.organize_fakes import MemoryOrganizeStore
from connect.platform.common.errors import (
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
ADMIN = UUID("33333333-3333-4333-8333-333333333333")
ANN = UUID("44444444-4444-4444-8444-444444444444")
BEN = UUID("55555555-5555-4555-8555-555555555555")
RECORD = UUID("77777777-7777-4777-8777-777777777771")
# A Monday, 10:00 in New York (15:00 UTC).
MONDAY_10 = datetime(2026, 11, 30, 15, tzinfo=UTC)


class Clock:
    def __init__(self, at: datetime) -> None:
        self.at = at

    def __call__(self) -> datetime:
        return self.at


def _setup(at: datetime = MONDAY_10) -> tuple[WorkQueueService, WorkOrganizer, MemoryWorkStore]:
    work = MemoryWorkStore()
    members = FixedMembers({ADMIN: "admin", ANN: "member", BEN: "member"})
    lists = FixedLists(DEFAULT_LISTS)
    clock = Clock(at)
    org = WorkOrganizer(work, MemoryOrganizeStore(work), lists, members, now=clock)
    service = WorkQueueService(work, lists, members, organizer=org, now=clock)
    return service, org, work


async def _queue_with_shift(org: WorkOrganizer, rule: str = "round_robin") -> UUID:
    queue = await org.save_queue(
        TENANT,
        ADMIN,
        queue_id=None,
        key="fax-intake",
        name="Fax intake",
        rule=rule,
        manager_id=ADMIN,
        active=True,
    )
    await org.save_shift(
        TENANT,
        ADMIN,
        shift_id=None,
        queue_id=queue.id,
        name="Day",
        days=[0, 1, 2, 3, 4],
        starts="08:00",
        ends="17:00",
        time_zone="America/New_York",
        branch_id=None,
        members=[ANN, BEN],
        active=True,
    )
    return queue.id


# ---- comments and reasons --------------------------------------------------------------


async def test_comments_are_added_and_listed_oldest_first() -> None:
    service, org, _ = _setup()
    note = await service.add_note(TENANT, ANN, record_type="order", record_id=RECORD, text="Hi")
    await org.add_comment(TENANT, BEN, note.id, "First")
    await org.add_comment(TENANT, ANN, note.id, "Second")
    found = await org.comments(TENANT, note.id)
    assert [c.text for c in found] == ["First", "Second"]
    assert found[0].created_by == BEN
    assert await org.comment_counts(TENANT, [note.id]) == {note.id: 2}


async def test_a_comment_needs_words_and_a_known_note() -> None:
    service, org, _ = _setup()
    note = await service.add_note(TENANT, ANN, record_type="order", record_id=RECORD, text="Hi")
    with pytest.raises(ValidationError):
        await org.add_comment(TENANT, ANN, note.id, "   ")
    with pytest.raises(NotFoundError):
        await org.add_comment(TENANT, ANN, uuid4(), "Lost")


async def test_a_note_type_limits_its_reasons() -> None:
    service, org, _ = _setup()
    await org.set_reason_links(TENANT, ADMIN, "INS", ["IIN"])
    with pytest.raises(ValidationError):
        await service.add_note(
            TENANT, ANN, record_type="order", record_id=RECORD, text="x", kind="INS", reason="MISC"
        )
    kept = await service.add_note(
        TENANT, ANN, record_type="order", record_id=RECORD, text="x", kind="INS", reason="IIN"
    )
    assert kept.reason == "IIN"
    # A type with no reasons named offers every reason.
    await service.add_note(
        TENANT, ANN, record_type="order", record_id=RECORD, text="x", kind="GEN", reason="MISC"
    )


async def test_only_an_administrator_sets_reasons_and_they_must_be_listed() -> None:
    _, org, _ = _setup()
    with pytest.raises(PermissionDeniedError):
        await org.set_reason_links(TENANT, ANN, "INS", ["IIN"])
    with pytest.raises(ValidationError):
        await org.set_reason_links(TENANT, ADMIN, "INS", ["NOPE"])


# ---- buckets ---------------------------------------------------------------------------


def test_a_bucket_names_its_kind() -> None:
    assert clean_bucket(" order_type:CPAP ") == "order_type:CPAP"
    with pytest.raises(ValidationError):
        clean_bucket("CPAP")
    with pytest.raises(ValidationError):
        clean_bucket("colour:red")


async def test_my_buckets_limits_the_list_only_when_asked() -> None:
    service, org, _ = _setup()
    await org.set_buckets(TENANT, ADMIN, ANN, ["order_type:CPAP", "record:contact"])
    await service.add_task(
        TENANT, ANN, title="CPAP", record_type="order", record_id=RECORD, bucket="order_type:CPAP"
    )
    await service.add_task(
        TENANT, ANN, title="Oxygen", record_type="order", record_id=RECORD, bucket="order_type:O2"
    )
    await service.add_task(TENANT, ANN, title="Call", record_type="contact", record_id=RECORD)
    every, total = await service.tasks(TENANT, ANN)
    assert total == 3
    mine, total = await service.tasks(TENANT, ANN, my_buckets=True)
    assert {t.title for t in mine} == {"CPAP", "Call"}
    assert total == 2
    del every


async def test_enforced_buckets_apply_to_people_but_not_administrators() -> None:
    service, org, _ = _setup()
    await org.save_settings(
        TENANT,
        ADMIN,
        enforce_buckets=True,
        reminders_on=True,
        remind_hours_before=24,
        email_reminders=False,
    )
    await org.set_buckets(TENANT, ADMIN, ANN, ["order_type:CPAP"])
    await service.add_task(
        TENANT, ADMIN, title="O2", record_type="order", record_id=RECORD, bucket="order_type:O2"
    )
    assert (await service.tasks(TENANT, ANN))[1] == 0
    assert (await service.tasks(TENANT, ADMIN))[1] == 1


async def test_only_administrators_give_buckets() -> None:
    _, org, _ = _setup()
    with pytest.raises(PermissionDeniedError):
        await org.set_buckets(TENANT, ANN, ANN, ["order_type:CPAP"])


# ---- shifts and queues -----------------------------------------------------------------


def _shift(days: tuple[int, ...], starts: time, ends: time) -> Shift:
    return Shift(
        id=uuid4(),
        tenant_id=TENANT,
        queue_id=uuid4(),
        name="s",
        days=days,
        starts=starts,
        ends=ends,
        members=(ANN,),
    )


def test_a_shift_runs_in_its_own_time_zone_and_past_midnight() -> None:
    day = _shift((0,), time(8), time(17))
    assert on_shift(day, MONDAY_10)
    assert not on_shift(day, datetime(2026, 11, 30, 23, tzinfo=UTC))  # 18:00 New York
    night = _shift((0,), time(22), time(6))
    # Tuesday 02:00 New York is still Monday's night shift.
    assert on_shift(night, datetime(2026, 12, 1, 7, tzinfo=UTC))
    assert not on_shift(night, datetime(2026, 12, 2, 7, tzinfo=UTC))


def test_pick_by_turn_and_by_fewest_open() -> None:
    assert pick("round_robin", [ANN, BEN], last=None, open_counts={}).person == ANN
    assert pick("round_robin", [ANN, BEN], last=ANN, open_counts={}).person == BEN
    assert pick("round_robin", [ANN, BEN], last=BEN, open_counts={}).person == ANN
    fewest = pick("fewest_open", [ANN, BEN], last=None, open_counts={ANN: 3, BEN: 1})
    assert fewest.person == BEN
    assert pick("round_robin", [], last=None, open_counts={}).person is None


async def test_a_queue_hands_tasks_out_by_turn_and_records_why() -> None:
    service, org, _ = _setup()
    await _queue_with_shift(org)
    first = await service.add_task(
        TENANT,
        ADMIN,
        title="Fax 1",
        record_type="intake_fax",
        record_id=RECORD,
        bucket="queue:fax-intake",
    )
    second = await service.add_task(
        TENANT,
        ADMIN,
        title="Fax 2",
        record_type="intake_fax",
        record_id=RECORD,
        bucket="queue:fax-intake",
    )
    assert {first.assigned_to, second.assigned_to} == {ANN, BEN}
    log, total = await org.assignments(TENANT, "fax-intake")
    assert total == 2
    assert log[0].rule == "round_robin"
    assert "turn" in log[0].reason
    history = await service.task_history(TENANT, first.id)
    assert history[-1].reason == "queue"


async def test_nobody_on_shift_leaves_work_unassigned_and_asks_the_manager() -> None:
    sunday = datetime(2026, 12, 6, 15, tzinfo=UTC)
    service, org, work = _setup(sunday)
    await _queue_with_shift(org)
    task = await service.add_task(
        TENANT,
        ADMIN,
        title="Fax",
        record_type="intake_fax",
        record_id=RECORD,
        bucket="queue:fax-intake",
    )
    assert task.assigned_to is None
    asked = [i for i in work.item_rows.values() if i.kind == UNASSIGNED_KIND]
    assert len(asked) == 1 and asked[0].assigned_to == ADMIN
    log, _ = await org.assignments(TENANT, None)
    assert log[0].assigned_to is None and "nobody" in log[0].reason


async def test_items_raised_into_a_queue_are_handed_out_too() -> None:
    service, org, work = _setup()
    await _queue_with_shift(org, rule="fewest_open")
    item = Item(
        id=uuid4(),
        tenant_id=TENANT,
        kind="check",
        record_type="order",
        record_id=RECORD,
        summary="Check this",
        raised_by="orders",
        raised_by_module="orders",
        opened_at=MONDAY_10,
        bucket="queue:fax-intake",
    )
    await service.raise_item(item)
    assert work.item_rows[item.id].assigned_to in (ANN, BEN)


async def test_a_queue_key_is_unique_and_kept() -> None:
    _, org, _ = _setup()
    queue_id = await _queue_with_shift(org)
    with pytest.raises(Exception, match="already exists"):
        await _queue_with_shift(org)
    with pytest.raises(ValidationError):
        await org.save_queue(
            TENANT,
            ADMIN,
            queue_id=queue_id,
            key="other",
            name="x",
            rule="round_robin",
            manager_id=None,
            active=True,
        )


async def test_shift_people_must_be_the_organizations() -> None:
    _, org, _ = _setup()
    queue_id = await _queue_with_shift(org)
    with pytest.raises(ValidationError):
        await org.save_shift(
            TENANT,
            ADMIN,
            shift_id=None,
            queue_id=queue_id,
            name="x",
            days=[0],
            starts="08:00",
            ends="09:00",
            time_zone="America/New_York",
            branch_id=None,
            members=[uuid4()],
            active=True,
        )


# ---- counts and reminders --------------------------------------------------------------


async def test_today_counts_and_due_today_view() -> None:
    service, org, _ = _setup()
    await service.add_task(
        TENANT,
        ANN,
        title="Today",
        record_type="order",
        record_id=RECORD,
        due_on="2026-11-30",
        assigned_to=ANN,
    )
    await service.add_task(
        TENANT,
        ANN,
        title="Late",
        record_type="order",
        record_id=RECORD,
        due_on="2026-11-20",
        assigned_to=ANN,
    )
    counts = await org.counts(TENANT, ANN)
    assert (counts.due_today, counts.overdue, counts.open) == (1, 1, 2)
    today, total = await service.tasks(TENANT, ANN, view="mine", due_today=True)
    assert total == 1 and today[0].title == "Today"


def test_reminder_kinds() -> None:
    assert reminder_due("2026-11-20", today=MONDAY_10.date(), now=MONDAY_10, hours_before=24) == (
        "overdue"
    )
    assert reminder_due("2026-11-30", today=MONDAY_10.date(), now=MONDAY_10, hours_before=24) == (
        "due_soon"
    )
    assert (
        reminder_due("2026-12-10", today=MONDAY_10.date(), now=MONDAY_10, hours_before=24) is None
    )
    assert reminder_due("", today=MONDAY_10.date(), now=MONDAY_10, hours_before=24) is None


async def test_reminders_are_sent_once_and_can_be_snoozed_and_read() -> None:
    service, org, _ = _setup()
    await service.add_task(
        TENANT,
        ANN,
        title="Late",
        record_type="order",
        record_id=RECORD,
        due_on="2026-11-20",
        assigned_to=ANN,
    )
    assert await org.send_reminders(TENANT) == 1
    assert await org.send_reminders(TENANT) == 0
    found = await org.reminders(TENANT, ANN, unread_only=True)
    assert found[0].kind == "overdue"
    await org.snooze_reminder(TENANT, ANN, found[0].id, 4)
    assert await org.reminders(TENANT, ANN, unread_only=True) == []
    with pytest.raises(NotFoundError):
        await org.read_reminder(TENANT, BEN, found[0].id)


async def test_reminders_off_sends_nothing() -> None:
    service, org, _ = _setup()
    await org.save_settings(
        TENANT,
        ADMIN,
        enforce_buckets=False,
        reminders_on=False,
        remind_hours_before=24,
        email_reminders=False,
    )
    await service.add_task(
        TENANT,
        ANN,
        title="Late",
        record_type="order",
        record_id=RECORD,
        due_on="2026-11-20",
        assigned_to=ANN,
    )
    assert await org.send_reminders(TENANT) == 0
