"""What a client's people do around the engine: lists, fax triage, assignment and notes."""

from __future__ import annotations

from dataclasses import replace
from uuid import UUID

import pytest

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.domain.lists import BY_KEY, DEFAULT_LISTS, Option, allows, label_of
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)

ADMIN = Actor(USER, administrator=True)
MEMBER = Actor(UUID("44444444-4444-4444-8444-444444444444"), administrator=False)
OTHER = UUID("66666666-6666-4666-8666-666666666666")


def test_every_list_has_its_own_key_and_no_code_twice() -> None:
    assert len(BY_KEY) == len(DEFAULT_LISTS)
    for item in DEFAULT_LISTS:
        codes = [option.code.casefold() for option in item.options]
        assert len(codes) == len(set(codes)), item.key
        assert (item.origin == "empty") == (not item.options), item.key


def test_values_carried_over_from_the_existing_product_are_there() -> None:
    assert label_of(DEFAULT_LISTS, "insurance_type", "W") == "Worker's Comp"
    assert label_of(DEFAULT_LISTS, "authorization_status", "DN") == "Denied"
    assert label_of(DEFAULT_LISTS, "fax_status", "AP") == "Auto processed"
    assert label_of(DEFAULT_LISTS, "us_state", "TX") == "Texas"
    assert label_of(DEFAULT_LISTS, "gender", "X") == "X"


async def test_a_client_changes_a_list_and_can_go_back() -> None:
    world = World()
    desk = world.desk
    with pytest.raises(PermissionDeniedError):
        await desk.save_list(TENANT, MEMBER, "gender", [Option("M", "Male")])
    with pytest.raises(NotFoundError):
        await desk.save_list(TENANT, ADMIN, "no_such_list", [])
    with pytest.raises(ValidationError):
        await desk.save_list(TENANT, ADMIN, "gender", [Option("M", "Male"), Option("m", "Man")])
    await desk.save_list(
        TENANT, ADMIN, "gender", [Option(" M ", " Man "), Option("F", "Woman", active=False)]
    )
    gender, changed = next(pair for pair in await desk.lists(TENANT) if pair[0].key == "gender")
    assert changed and [(o.code, o.label, o.active) for o in gender.options] == [
        ("M", "Man", True),
        ("F", "Woman", False),
    ]
    lists = [item for item, _changed in await desk.lists(TENANT)]
    assert allows(lists, "gender", "M") and not allows(lists, "gender", "F")
    assert allows(lists, "gender", "") and allows(lists, "speciality", "anything")
    await desk.reset_list(TENANT, ADMIN, "gender")
    gender, changed = next(pair for pair in await desk.lists(TENANT) if pair[0].key == "gender")
    assert not changed and len(gender.options) == 3


async def test_a_fax_is_triaged_and_only_an_admin_gives_it_to_someone_else() -> None:
    world = World()
    case = await world.one()
    fax = await world.desk.triage_fax(
        TENANT,
        MEMBER,
        case.fax_id,
        priority="FPT001",
        tag="",
        comment="  Call the clinic  ",
        assigned_to=MEMBER.user_id,
    )
    assert (fax.priority, fax.comment, fax.assigned_to) == (
        "FPT001",
        "Call the clinic",
        MEMBER.user_id,
    )
    with pytest.raises(ValidationError):
        await world.desk.triage_fax(
            TENANT, MEMBER, fax.id, priority="NOPE", tag="", comment="", assigned_to=MEMBER.user_id
        )
    with pytest.raises(PermissionDeniedError):
        await world.desk.triage_fax(
            TENANT, MEMBER, fax.id, priority="", tag="", comment="", assigned_to=OTHER
        )
    fax = await world.desk.triage_fax(
        TENANT, ADMIN, fax.id, priority="", tag="", comment="", assigned_to=OTHER
    )
    assert fax.assigned_to == OTHER


async def test_rejecting_a_fax_closes_its_open_orders_and_it_can_be_taken_back_in() -> None:
    world = World()
    case = await world.one(CPAP_FAX.replace("ZZT0001234", "LAPSED0001"))
    assert case.reason == "insurance_problem"
    with pytest.raises(ValidationError):
        await world.desk.reject_fax(TENANT, ADMIN, case.fax_id, reason="", comment="")
    fax = await world.desk.reject_fax(
        TENANT, ADMIN, case.fax_id, reason="DUP", comment="Sent twice"
    )
    assert (fax.state, fax.reject_reason, fax.comment) == ("rejected", "DUP", "Sent twice")
    closed = world.case(case)
    assert (closed.state, closed.detail) == ("closed", "The fax was rejected.")
    assert [item.state for item in world.store.needs.values()] == ["withdrawn"]
    with pytest.raises(ConflictError):
        await world.desk.reject_fax(TENANT, ADMIN, fax.id, reason="DUP", comment="")

    again = await world.desk.restore_fax(TENANT, ADMIN, fax.id)
    assert len(again) == 1 and again[0].id != case.id
    assert world.store.faxes[fax.id].state == "sorted"
    with pytest.raises(ConflictError):
        await world.desk.restore_fax(TENANT, ADMIN, fax.id)


async def test_the_fax_mailbox_start_time_is_set_by_the_server_when_the_mailbox_is_set() -> None:
    # A3: only mail received after the mailbox was set is collected.
    world = World()
    agent = await world.store.agent(TENANT)
    assert agent is not None
    first = await world.desk.save_settings(
        TENANT,
        ADMIN,
        replace(agent.settings, fax_mailbox="faxes@clinic.test", fax_start_at=None),
        agent.branch,
    )
    assert first.settings.fax_start_at == world.clock
    world.later(hours=2)
    # The same mailbox keeps its time, whatever the browser sends.
    same = await world.desk.save_settings(
        TENANT,
        ADMIN,
        replace(first.settings, fax_mailbox="Faxes@Clinic.test", fax_start_at=world.clock),
        agent.branch,
    )
    assert same.settings.fax_start_at == first.settings.fax_start_at
    moved = await world.desk.save_settings(
        TENANT, ADMIN, replace(same.settings, fax_mailbox="other@clinic.test"), agent.branch
    )
    assert moved.settings.fax_start_at == world.clock
    cleared = await world.desk.save_settings(
        TENANT, ADMIN, replace(moved.settings, fax_mailbox=""), agent.branch
    )
    assert cleared.settings.fax_start_at is None


async def test_notes_with_a_date_are_tasks_and_show_in_a_persons_own_work() -> None:
    world = World()
    case = await world.one()
    desk = world.desk
    with pytest.raises(ValidationError):
        await desk.add_note(TENANT, MEMBER, case.id, text="   ")
    with pytest.raises(ValidationError):
        await desk.add_note(TENANT, MEMBER, case.id, text="Call", needed_by="soon")
    with pytest.raises(PermissionDeniedError):
        await desk.add_note(TENANT, MEMBER, case.id, text="Call", assigned_to=OTHER)
    note = await desk.add_note(
        TENANT,
        MEMBER,
        case.id,
        text="Call the patient about the copay.",
        kind="CPN",
        reason="Attempt-1",
        severity="N",
        assigned_to=MEMBER.user_id,
        needed_by="11/30/2026",
    )
    assert (note.needed_by, note.state, note.kind) == ("2026-11-30", "open", "CPN")
    await desk.assign_case(TENANT, MEMBER, case.id, MEMBER.user_id)

    work = await desk.mine(TENANT, MEMBER)
    assert [c.id for c in work.cases] == [case.id]
    assert [(n.id, c.number) for n, c in work.notes] == [(note.id, case.number)]
    assert (await desk.mine(TENANT, ADMIN)).cases == ()

    closed = await desk.close_note(TENANT, MEMBER, note.id)
    assert closed.state == "closed" and closed.closed_by == MEMBER.user_id
    assert (await desk.mine(TENANT, MEMBER)).notes == ()
    assert len(await desk.notes(TENANT, case.id)) == 1
