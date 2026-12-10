"""Authorizations with storage in memory: the one place statuses are written, a person's
decision with its history and the appeal window, renewals carrying the billing codes,
units used and refused past what was approved, and the warnings. All names and numbers
are invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from connect.modules.coverage.application.authorizations import AuthorizationService
from connect.modules.coverage.domain.authorizations import (
    AuthDetails,
    AuthLine,
    Authorization,
    Decision,
    checks_used_up,
    move,
    use_units,
    warnings,
)
from connect.modules.coverage.domain.payers import Payer
from connect.modules.coverage.tests.fakes import MemoryAuthorizationStore, MemoryPayerStore
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
ORDER = UUID("77777777-7777-4777-8777-777777777771")
CASE = UUID("88888888-8888-4888-8888-888888888881")
NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)


def _auth(**changes: object) -> Authorization:
    base = Authorization(
        id=UUID(int=500),
        tenant_id=TENANT,
        case_id=CASE,
        order_id=ORDER,
        kind="first",
        payer_id="SHP01",
        payer_name="Sample Health Plan",
        channel="portal",
        status="drafted",
        created_at=NOW,
        updated_at=NOW,
    )
    return replace(base, **changes)  # pyright: ignore[reportArgumentType]


def _service() -> tuple[AuthorizationService, MemoryAuthorizationStore]:
    store = MemoryAuthorizationStore()
    payers = MemoryPayerStore()
    payers.lists[TENANT] = [Payer("SHP01", "Sample Health Plan", appeal_days=45)]
    count = iter(range(1, 10000))
    service = AuthorizationService(
        store, payers, now=lambda: NOW, new_id=lambda: UUID(int=next(count))
    )
    return service, store


def _line(hcpcs: str, approved: int | None = None) -> AuthLine:
    return AuthLine(UUID(int=0), TENANT, UUID(int=0), hcpcs, approved)


async def test_save_refuses_a_status_the_move_table_does_not_allow() -> None:
    service, store = _service()
    await service.save(_auth())
    await service.save(move(_auth(), "submitted", NOW))
    with pytest.raises(ValidationError, match="cannot become drafted"):
        await service.save(_auth(status="drafted"))
    await service.save(move(store.rows[UUID(int=500)], "approved", NOW, number="A-1"))
    # A decision is final: written directly, it is still refused.
    with pytest.raises(ValidationError, match="approved cannot become pending"):
        await service.save(replace(store.rows[UUID(int=500)], status="pending"))
    assert store.rows[UUID(int=500)].status == "approved"
    assert await service.for_case(TENANT, CASE) == [store.rows[UUID(int=500)]]
    assert await service.for_case(OTHER, CASE) == []
    assert checks_used_up(3, 3) and not checks_used_up(2, 3)


async def test_a_person_records_decisions_with_history_and_the_appeal_window() -> None:
    service, store = _service()
    view = await service.add(
        TENANT, USER, _auth(case_id=None, payer_id="SHP01"), [_line("e0601", 1), _line("A7030")]
    )
    auth = view.authorization
    assert (auth.status, auth.source, auth.case_id, auth.payer_name) == (
        "drafted",
        "person",
        None,
        "Sample Health Plan",
    )
    assert [line.hcpcs for line in view.lines] == ["A7030", "E0601"]
    with pytest.raises(NotFoundError, match="payer"):
        await service.add(TENANT, USER, _auth(payer_id="NOPE"))
    with pytest.raises(ValidationError, match="twice"):
        await service.add(TENANT, USER, _auth(), [_line("E0601"), _line("E0601")])

    sent = await service.decide(TENANT, USER, auth.id, Decision("submitted", reference="R-1"))
    assert sent.authorization.submitted_at == NOW and sent.authorization.reference == "R-1"
    with pytest.raises(ValidationError, match="reason"):
        await service.decide(TENANT, USER, auth.id, Decision("denied"))
    denied = await service.decide(
        TENANT, USER, auth.id, Decision("denied", reason="Not necessary.", note="Called twice.")
    )
    assert denied.authorization.appeal_by == "2027-01-11"  # 45 days, the payer's own
    assert denied.authorization.denial_reason == "Not necessary."
    with pytest.raises(ValidationError, match="cannot become approved"):
        await service.decide(
            TENANT,
            USER,
            auth.id,
            Decision("approved", number="A-1", starts="2026-11-01", ends="2026-12-31"),
        )
    log = denied.log
    assert [line.status for line in log][:2] == ["denied", "submitted"]
    assert log[0].note == "Called twice." and log[0].by == USER
    assert all(line.action == "recorded" for line in log)
    with pytest.raises(NotFoundError):
        await service.view(OTHER, auth.id)
    assert len(store.log) == 3


async def test_a_renewal_carries_the_codes_and_units_are_counted() -> None:
    service, store = _service()
    first = await service.add(TENANT, USER, _auth(), [_line("E0601", 1), _line("A7030", 6)])
    auth_id = first.authorization.id
    with pytest.raises(ValidationError, match="number, start and end"):
        await service.decide(TENANT, USER, auth_id, Decision("approved", number="A-1"))
    with pytest.raises(ConflictError, match="approved authorization"):
        await service.use_units(TENANT, USER, auth_id, "A7030", 1)
    approved = await service.decide(
        TENANT,
        USER,
        auth_id,
        Decision("approved", number="A-1", starts="2026-11-01", ends="2026-12-20"),
    )
    assert [w.kind for w in approved.warnings] == ["expires_soon"]

    used = await service.use_units(TENANT, USER, auth_id, "a7030", 4)
    line = next(item for item in used.lines if item.hcpcs == "A7030")
    assert (line.units_used, line.units_remaining) == (4, 2)
    with pytest.raises(ConflictError, match="only 2 units of A7030 remain"):
        await service.use_units(TENANT, USER, auth_id, "A7030", 3)
    with pytest.raises(NotFoundError, match="E0470"):
        await service.use_units(TENANT, USER, auth_id, "E0470", 1)
    back = await service.use_units(TENANT, USER, auth_id, "A7030", -1)
    assert next(i for i in back.lines if i.hcpcs == "A7030").units_used == 3
    assert store.locked, "the line is held while its units are counted"
    with pytest.raises(ConflictError, match="units used"):
        await service.set_lines(TENANT, USER, auth_id, [_line("E0601", 1)])

    renewal = await service.renew(TENANT, USER, auth_id)
    assert (renewal.authorization.kind, renewal.authorization.linked_to) == ("renewal", auth_id)
    assert [
        (i.hcpcs, i.units_approved, i.units_used, i.carried_from is not None) for i in renewal.lines
    ] == [
        ("A7030", 6, 0, True),
        ("E0601", 1, 0, True),
    ]
    with pytest.raises(ConflictError, match="still being worked"):
        await service.renew(TENANT, USER, auth_id)


def test_warnings_for_an_ending_approval_and_codes_used_past_approval() -> None:
    auth = _auth(status="approved", ends="2026-12-10")
    over = replace(_line("A7030", 2), units_used=3)
    found = warnings(auth, [over, _line("E0601", 1)], date(2026, 11, 27))
    assert [(w.kind, w.hcpcs) for w in found] == [("expires_soon", ""), ("over_used", "A7030")]
    assert warnings(auth, [], date(2026, 10, 1)) == ()
    assert [w.kind for w in warnings(auth, [], date(2026, 12, 11))] == ["expired"]
    with pytest.raises(ConflictError, match="not recorded yet"):
        use_units(auth, _line("E0601"), 1)


async def test_change_keeps_the_working_details_it_is_given_and_leaves_the_rest() -> None:
    service, store = _service()
    await service.save(_auth())
    worker = UUID("44444444-4444-4444-8444-444444444444")
    await service.change(
        TENANT,
        USER,
        UUID(int=500),
        _auth(number="A-7"),
        AuthDetails(
            assign=True,
            assignee_id=worker,
            services="  CPAP and supplies ",
            authorized_by="Sam at the plan",
            comments="Call back Monday",
        ),
    )
    saved = store.rows[UUID(int=500)]
    assert (saved.number, saved.assignee_id, saved.services) == ("A-7", worker, "CPAP and supplies")
    assert (saved.authorized_by, saved.comments) == ("Sam at the plan", "Call back Monday")
    # Details left out are kept; assigning nobody takes it off.
    await service.change(
        TENANT, USER, UUID(int=500), _auth(number="A-7"), AuthDetails(assign=True, comments="")
    )
    saved = store.rows[UUID(int=500)]
    assert (saved.assignee_id, saved.services, saved.comments) == (None, "CPAP and supplies", "")
