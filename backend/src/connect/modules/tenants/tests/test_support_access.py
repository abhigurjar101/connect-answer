"""Time-limited support access with an in-memory store: asking, approving, a standing
approval, ending early, expiry, and acting only while a grant runs. All data is invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.tenants.application.staff import StaffActor
from connect.modules.tenants.application.support_access import ClientActor, SupportAccessDesk
from connect.modules.tenants.domain.support_access import (
    REQUEST_LIFETIME,
    Event,
    Grant,
    GrantState,
    Preapproval,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)

TENANT = uuid4()
OTHER = uuid4()
STAFF = StaffActor(uuid4(), "helper@connectanswer.example", frozenset({"tenants.read"}))
SOMEONE_ELSE = StaffActor(uuid4(), "other@connectanswer.example", frozenset({"tenants.read"}))
NOBODY = StaffActor(uuid4(), "nobody@connectanswer.example", frozenset())
ADMIN = ClientActor(uuid4(), "owner@example.test", TENANT)
OTHER_ADMIN = ClientActor(uuid4(), "owner@other.test", OTHER)


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class FakeStore:
    def __init__(self) -> None:
        self.grants_: dict[UUID, Grant] = {}
        self.preapprovals_: dict[UUID, Preapproval] = {}
        self.events_: list[Event] = []

    async def add_grant(self, grant: Grant) -> None:
        self.grants_[grant.id] = grant

    async def save_grant(self, grant: Grant) -> None:
        self.grants_[grant.id] = grant

    async def grant(self, grant_id: UUID) -> Grant | None:
        return self.grants_.get(grant_id)

    async def grants(
        self,
        *,
        tenant_id: UUID | None,
        staff_user_id: UUID | None = None,
        states: tuple[GrantState, ...] = (),
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[Grant], int]:
        found = [
            g
            for g in self.grants_.values()
            if (tenant_id is None or g.tenant_id == tenant_id)
            and (staff_user_id is None or g.staff_user_id == staff_user_id)
            and (not states or g.state in states)
        ]
        return found[offset : offset + limit], len(found)

    async def due(self, now: datetime, *, tenant_id: UUID | None) -> list[Grant]:
        return [
            g
            for g in self.grants_.values()
            if (tenant_id is None or g.tenant_id == tenant_id) and g.due_to_expire(now)
        ]

    async def add_preapproval(self, preapproval: Preapproval) -> None:
        self.preapprovals_[preapproval.id] = preapproval

    async def save_preapproval(self, preapproval: Preapproval) -> None:
        self.preapprovals_[preapproval.id] = preapproval

    async def preapproval(self, preapproval_id: UUID) -> Preapproval | None:
        return self.preapprovals_.get(preapproval_id)

    async def preapprovals(self, tenant_id: UUID) -> list[Preapproval]:
        return [p for p in self.preapprovals_.values() if p.tenant_id == tenant_id]

    async def add_event(self, event: Event) -> None:
        self.events_.append(event)

    async def events(self, grant_id: UUID) -> list[Event]:
        return [e for e in self.events_ if e.grant_id == grant_id]


def desk() -> tuple[SupportAccessDesk, FakeStore, Clock]:
    store, clock = FakeStore(), Clock()
    return SupportAccessDesk(store, clock=clock), store, clock


async def test_staff_ask_the_organization_decides_and_access_ends_on_its_own() -> None:
    d, _store, clock = desk()
    with pytest.raises(PermissionDeniedError):
        await d.ask(NOBODY, TENANT, hours=2, reason="look at a sync problem")
    with pytest.raises(ValidationError):
        await d.ask(STAFF, TENANT, hours=2, reason="no")
    with pytest.raises(ValidationError):
        await d.ask(STAFF, TENANT, hours=100, reason="look at a sync problem")

    grant = await d.ask(STAFF, TENANT, hours=2, reason="look at a sync problem")
    assert grant.state == "requested" and not grant.active(clock.now)
    with pytest.raises(PermissionDeniedError, match="not running"):
        await d.use(STAFF, grant.id, "viewed AI employees")

    # Another organization's administrator cannot see or decide it.
    with pytest.raises(NotFoundError):
        await d.client_approve(OTHER_ADMIN, grant.id)

    approved = await d.client_approve(ADMIN, grant.id, "go ahead")
    assert approved.expires_at == clock.now + timedelta(hours=2)
    with pytest.raises(ConflictError):
        await d.client_deny(ADMIN, grant.id, "too late")

    # Only the staff member it was given to acts under it, and every action is recorded.
    with pytest.raises(PermissionDeniedError):
        await d.use(SOMEONE_ELSE, grant.id, "viewed AI employees")
    await d.use(STAFF, grant.id, "viewed AI employees")

    clock.now += timedelta(hours=2, minutes=1)
    with pytest.raises(PermissionDeniedError):
        await d.use(STAFF, grant.id, "viewed AI employees")
    grants, _, _ = await d.client_list(ADMIN)
    assert grants[0].state == "expired"
    actions = [e.action for e in await d.events(grant.id, tenant_id=TENANT)]
    assert actions == ["requested", "approved", "viewed AI employees", "expired"]


async def test_a_denial_needs_a_reason_and_a_waiting_request_lapses() -> None:
    d, store, clock = desk()
    grant = await d.ask(STAFF, TENANT, hours=1, reason="check a stuck order")
    with pytest.raises(ValidationError):
        await d.client_deny(ADMIN, grant.id, "")
    denied = await d.client_deny(ADMIN, grant.id, "call us first")
    assert denied.state == "denied"

    waiting = await d.ask(STAFF, TENANT, hours=1, reason="check a stuck order")
    clock.now += REQUEST_LIFETIME
    assert await d.sweep() == 1
    assert store.grants_[waiting.id].state == "expired"
    with pytest.raises(ConflictError):
        await d.client_approve(ADMIN, waiting.id)


async def test_a_standing_approval_starts_access_at_once_within_its_limits() -> None:
    d, _store, clock = desk()
    standing = await d.add_preapproval(
        ADMIN, max_hours=4, valid_days=30, staff_email="Helper@ConnectAnswer.example"
    )
    assert standing.staff_email == "helper@connectanswer.example"

    covered = await d.ask(STAFF, TENANT, hours=4, reason="monthly health check")
    assert covered.state == "approved" and covered.preapproval_id == standing.id
    assert covered.active(clock.now)

    too_long = await d.ask(STAFF, TENANT, hours=8, reason="monthly health check")
    assert too_long.state == "requested"
    not_named = await d.ask(SOMEONE_ELSE, TENANT, hours=1, reason="monthly health check")
    assert not_named.state == "requested"

    await d.revoke_preapproval(ADMIN, standing.id)
    after = await d.ask(STAFF, TENANT, hours=1, reason="monthly health check")
    assert after.state == "requested"
    with pytest.raises(NotFoundError):
        await d.revoke_preapproval(OTHER_ADMIN, standing.id)


async def test_either_side_ends_access_early_and_staff_cancel_only_their_own() -> None:
    d, _store, _clock = desk()
    grant = await d.ask(STAFF, TENANT, hours=3, reason="help with a setup question")
    with pytest.raises(ConflictError):
        await d.staff_cancel(SOMEONE_ELSE, grant.id)
    cancelled = await d.staff_cancel(STAFF, grant.id)
    assert cancelled.state == "cancelled"

    running = await d.ask(STAFF, TENANT, hours=3, reason="help with a setup question")
    await d.client_approve(ADMIN, running.id)
    with pytest.raises(PermissionDeniedError):
        await d.staff_end(SOMEONE_ELSE, running.id)
    ended = await d.staff_end(STAFF, running.id)
    assert ended.state == "revoked" and ended.ended_by_email == STAFF.email

    again = await d.ask(STAFF, TENANT, hours=3, reason="help with a setup question")
    await d.client_approve(ADMIN, again.id)
    by_client = await d.client_end(ADMIN, again.id, "done for today")
    assert by_client.state == "revoked"
    with pytest.raises(ConflictError):
        await d.client_end(ADMIN, again.id)


def test_a_grant_shows_expired_before_the_sweep_writes_it() -> None:
    now = datetime(2026, 12, 6, tzinfo=UTC)
    grant = Grant(
        id=uuid4(),
        tenant_id=TENANT,
        staff_user_id=STAFF.user_id,
        staff_email=STAFF.email,
        reason="a reason here",
        hours=1,
        state="approved",
        requested_at=now,
        starts_at=now,
        expires_at=now + timedelta(hours=1),
    )
    assert grant.shown_state(now) == "approved"
    assert grant.shown_state(now + timedelta(hours=1)) == "expired"
    assert replace(grant, state="denied").shown_state(now + timedelta(days=30)) == "denied"
