"""The work queue in memory: notes are corrected only by their author in their first 15
minutes and pinned at any time; tasks are taken, given by administrators only, completed,
cancelled with a reason and reopened, with every step kept, and are overdue by their date;
items a module settles itself are refused a direct close, others are closed with a
resolution; a person marks an item seen; a contact merge moves the work. All names are
invented."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.workqueue.application.merges import FollowContactMerges
from connect.modules.workqueue.application.service import WorkQueueService
from connect.modules.workqueue.domain.lists import DEFAULT_LISTS
from connect.modules.workqueue.domain.work import Item
from connect.modules.workqueue.tests.fakes import FixedLists, FixedMembers, MemoryWorkStore
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
ADMIN = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")
OUTSIDER = UUID("55555555-5555-4555-8555-555555555555")
RECORD = UUID("77777777-7777-4777-8777-777777777771")
START = datetime(2026, 11, 28, 9, tzinfo=UTC)


class Rig:
    def __init__(self) -> None:
        self.clock = START
        self.store = MemoryWorkStore()
        self.work = WorkQueueService(
            self.store,
            FixedLists(DEFAULT_LISTS),
            FixedMembers({ADMIN: "admin", MEMBER: "member"}),
            self_settling=("intake",),
            now=lambda: self.clock,
        )

    def item(self, module: str = "billing", kind: str = "claim_rejected") -> Item:
        return Item(
            id=uuid4(),
            tenant_id=TENANT,
            kind=kind,
            record_type="order",
            record_id=RECORD,
            summary="A claim came back",
            raised_by="claims",
            raised_by_module=module,
            opened_at=self.clock,
            details=[["retry", "Send again"]],
        )


async def test_a_note_is_corrected_only_by_its_author_within_fifteen_minutes() -> None:
    rig = Rig()
    note = await rig.work.add_note(
        TENANT, MEMBER, record_type="order", record_id=RECORD, text="Called the office", kind="GEN"
    )
    with pytest.raises(ValidationError):
        await rig.work.add_note(
            TENANT, MEMBER, record_type="order", record_id=RECORD, text="x", kind="NOPE"
        )
    with pytest.raises(PermissionDeniedError):
        await rig.work.correct_note(TENANT, ADMIN, note.id, "Changed")
    rig.clock += timedelta(minutes=10)
    corrected = await rig.work.correct_note(TENANT, MEMBER, note.id, "Called the office twice")
    assert corrected.text == "Called the office twice" and corrected.updated_at == rig.clock
    rig.clock += timedelta(minutes=6)
    with pytest.raises(ConflictError):
        await rig.work.correct_note(TENANT, MEMBER, note.id, "Too late")
    pinned = await rig.work.pin_note(TENANT, note.id, True)
    assert pinned.pinned
    second = await rig.work.add_note(
        TENANT, MEMBER, record_type="order", record_id=RECORD, text="Later note"
    )
    found, total = await rig.work.notes_of(TENANT, "order", RECORD)
    assert total == 2 and [n.id for n in found] == [note.id, second.id]
    with pytest.raises(NotFoundError):
        await rig.work.pin_note(OTHER, note.id, False)


async def test_tasks_are_taken_given_completed_cancelled_and_reopened_with_history() -> None:
    rig = Rig()
    task = await rig.work.add_task(
        TENANT,
        MEMBER,
        title="Call the doctor",
        record_type="order",
        record_id=RECORD,
        due_on="2026-11-27",
    )
    assert task.overdue(START.date())
    # A member takes a task or leaves it; giving it to someone else is for administrators.
    with pytest.raises(PermissionDeniedError):
        await rig.work.assign_task(TENANT, MEMBER, task.id, ADMIN)
    await rig.work.assign_task(TENANT, MEMBER, task.id, MEMBER)
    with pytest.raises(ValidationError):
        await rig.work.assign_task(TENANT, ADMIN, task.id, OUTSIDER)
    await rig.work.assign_task(TENANT, ADMIN, task.id, ADMIN)
    mine, _ = await rig.work.tasks(TENANT, ADMIN, view="mine")
    overdue, _ = await rig.work.tasks(TENANT, MEMBER, view="overdue")
    assert [t.id for t in mine] == [task.id] and [t.id for t in overdue] == [task.id]
    done = await rig.work.move_task(TENANT, MEMBER, task.id, "done")
    assert (done.done_by, done.overdue(START.date())) == (MEMBER, False)
    with pytest.raises(ConflictError):
        await rig.work.assign_task(TENANT, ADMIN, task.id, None)
    await rig.work.move_task(TENANT, MEMBER, task.id, "open", reason="Not reached")
    with pytest.raises(ValidationError):
        await rig.work.move_task(TENANT, MEMBER, task.id, "cancelled")
    await rig.work.move_task(TENANT, MEMBER, task.id, "cancelled", reason="Order cancelled")
    unassigned, _ = await rig.work.tasks(TENANT, MEMBER, view="unassigned")
    assert unassigned == []
    history = await rig.work.task_history(TENANT, task.id)
    assert [e.action for e in history] == [
        "added",
        "assigned",
        "assigned",
        "done",
        "reopened",
        "cancelled",
    ]
    assert history[-1].reason == "Order cancelled" and history[-1].by_user == MEMBER


async def test_items_a_module_settles_itself_are_not_closed_directly() -> None:
    rig = Rig()
    intake = rig.item(module="intake", kind="which_order")
    other = rig.item()
    await rig.work.raise_item(intake)
    await rig.work.raise_item(other)
    with pytest.raises(ConflictError, match="intake"):
        await rig.work.close_item(TENANT, MEMBER, intake.id, "Done")
    seen, total, counts = await rig.work.open_items(TENANT, MEMBER)
    assert total == 2 and not any(s.seen for s in seen)
    assert counts.by_kind == {"which_order": 1, "claim_rejected": 1}
    assert counts.by_severity == {"normal": 2}
    await rig.work.mark_item_seen(TENANT, MEMBER, other.id)
    seen, _, _ = await rig.work.open_items(TENANT, MEMBER)
    assert {s.item.id: s.seen for s in seen} == {intake.id: False, other.id: True}
    # Marks are per person.
    theirs, _, _ = await rig.work.open_items(TENANT, ADMIN)
    assert not any(s.seen for s in theirs)
    closed = await rig.work.close_item(TENANT, MEMBER, other.id, "Sent again")
    assert (closed.state, closed.closed_by, closed.resolution) == ("resolved", MEMBER, "Sent again")
    with pytest.raises(ConflictError):
        await rig.work.close_item(TENANT, MEMBER, other.id, "Again")
    assert [i.id for i in await rig.work.module_items(TENANT, module="intake")] == [intake.id]


async def test_a_merge_moves_the_work_on_the_merged_contact() -> None:
    rig = Rig()
    merged, kept = uuid4(), uuid4()
    note = await rig.work.add_note(
        TENANT, MEMBER, record_type="contact", record_id=merged, text="Prefers mornings"
    )
    task = await rig.work.add_task(
        TENANT, MEMBER, title="Confirm address", record_type="contact", record_id=merged
    )
    await FollowContactMerges(rig.store).contact_merged(TENANT, kept, merged)
    assert (await rig.work.notes_of(TENANT, "contact", kept))[1] == 1
    assert (await rig.work.task(TENANT, task.id)).record_id == kept
    assert rig.store.note_rows[note.id].record_id == kept


async def test_a_note_is_given_a_person_and_a_date_needed_and_is_closed_once() -> None:
    rig = Rig()
    mine = await rig.work.add_note(
        TENANT,
        MEMBER,
        record_type="intake_case",
        record_id=RECORD,
        text="Ask the doctor for the chart notes",
        assigned_to=MEMBER,
        needed_by="2026-12-03",
    )
    assert (mine.assigned_to, mine.needed_by, mine.state) == (MEMBER, "2026-12-03", "open")
    # A member gives a note to themselves only; an administrator to any of the people.
    with pytest.raises(PermissionDeniedError, match="a note"):
        await rig.work.add_note(
            TENANT, MEMBER, record_type="order", record_id=RECORD, text="x", assigned_to=ADMIN
        )
    with pytest.raises(ValidationError):
        await rig.work.add_note(
            TENANT, ADMIN, record_type="order", record_id=RECORD, text="x", assigned_to=OUTSIDER
        )
    with pytest.raises(ValidationError, match="date needed"):
        await rig.work.add_note(
            TENANT, MEMBER, record_type="order", record_id=RECORD, text="x", needed_by="soon"
        )
    given = await rig.work.add_note(
        TENANT, ADMIN, record_type="order", record_id=RECORD, text="Call back", assigned_to=MEMBER
    )
    assert given.assigned_to == MEMBER
    rig.clock += timedelta(hours=1)
    closed = await rig.work.close_note(TENANT, ADMIN, mine.id)
    assert (closed.state, closed.closed_by, closed.closed_at) == ("closed", ADMIN, rig.clock)
    assert closed.text == mine.text
    rig.clock += timedelta(hours=1)
    again = await rig.work.close_note(TENANT, MEMBER, mine.id)
    assert (again.closed_by, again.closed_at) == (ADMIN, closed.closed_at)
    with pytest.raises(NotFoundError):
        await rig.work.close_note(OTHER, MEMBER, given.id)


async def test_an_open_item_is_taken_or_given_by_an_administrator_and_stays_open() -> None:
    rig = Rig()
    intake = rig.item(module="intake", kind="which_order")
    await rig.work.raise_item(intake)
    taken = await rig.work.assign_item(TENANT, MEMBER, intake.id, MEMBER)
    assert (taken.item.assigned_to, taken.item.state, taken.seen) == (MEMBER, "open", False)
    with pytest.raises(PermissionDeniedError, match="an item"):
        await rig.work.assign_item(TENANT, MEMBER, intake.id, ADMIN)
    with pytest.raises(ValidationError):
        await rig.work.assign_item(TENANT, ADMIN, intake.id, OUTSIDER)
    given = await rig.work.assign_item(TENANT, ADMIN, intake.id, ADMIN)
    assert given.item.assigned_to == ADMIN
    left = await rig.work.assign_item(TENANT, MEMBER, intake.id, None)
    assert left.item.assigned_to is None
    stored = await rig.work.get_item(TENANT, intake.id)
    assert stored is not None and stored.assigned_to is None and stored.state == "open"
    with pytest.raises(NotFoundError):
        await rig.work.assign_item(OTHER, ADMIN, intake.id, None)
    other = rig.item()
    await rig.work.raise_item(other)
    await rig.work.close_item(TENANT, MEMBER, other.id, "Sent again")
    with pytest.raises(ConflictError, match="settled"):
        await rig.work.assign_item(TENANT, MEMBER, other.id, MEMBER)
