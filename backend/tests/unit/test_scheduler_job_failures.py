"""A scheduled job that could not do its work says so: the error reaches the scheduler,
which records the run as failed (a whole-run job) or counts the organization as failed
(inside `each_tenant`). Only a refused timed move, which the record's own rules said no
to, is tolerated. Fakes only; synthetic data."""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from connect.hosts.scheduler import main
from connect.hosts.scheduler import outreach as sam
from connect.platform.common.errors import ConflictError
from connect.platform.config.settings import Settings
from connect.platform.jobs import TenantPass
from connect.platform.tenancy.context import RowLevelSecurityBypassed, require_rls

TENANT = UUID("0c000000-0000-4000-8000-000000000001")


class FakeSession:
    """Counts commits and rollbacks; `execute` answers like `pg_roles` or raises."""

    def __init__(self, *, superuser: bool = False, broken: Exception | None = None) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.closed = False
        self._superuser = superuser
        self._broken = broken

    async def execute(self, *_args: object, **_kw: object) -> Any:
        if self._broken is not None:
            raise self._broken
        row = SimpleNamespace(rolsuper=self._superuser, rolbypassrls=False)
        return SimpleNamespace(one=lambda: row)

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def close(self) -> None:
        self.closed = True


def _settings() -> Settings:
    return Settings(_env_file=None, env="dev")  # type: ignore[call-arg]


async def _nothing(*_args: object, **_kw: object) -> None:
    return None


def _on(monkeypatch: pytest.MonkeyPatch, session: FakeSession) -> None:
    monkeypatch.setattr(main, "get_sessionmaker", lambda _settings: lambda: session)
    monkeypatch.setattr(main, "require_rls", _nothing)
    monkeypatch.setattr(main, "apply_session_context", _nothing)


def _fails(error: Exception) -> Any:
    async def failing(*_args: object, **_kw: object) -> Any:
        raise error

    return failing


async def test_a_role_that_bypasses_row_level_security_is_refused() -> None:
    session = FakeSession(superuser=True)
    with pytest.raises(RowLevelSecurityBypassed):
        await require_rls(session)  # type: ignore[arg-type]
    await require_rls(FakeSession())  # type: ignore[arg-type]


async def test_purge_outbox_on_a_bypassing_role_fails_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = FakeSession(superuser=True)
    monkeypatch.setattr(main, "get_sessionmaker", lambda _settings: lambda: session)
    with pytest.raises(RowLevelSecurityBypassed):
        await main.purge_outbox(_settings())
    assert (session.commits, session.rollbacks, session.closed) == (0, 1, True)


async def test_purge_outbox_that_cannot_delete_fails_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = FakeSession()
    _on(monkeypatch, session)
    monkeypatch.setattr(main, "purge_published", _fails(ConnectionError("db down")))
    with pytest.raises(ConnectionError):
        await main.purge_outbox(_settings())
    assert (session.commits, session.rollbacks, session.closed) == (0, 1, True)


async def test_purge_unverified_signups_that_cannot_read_fails_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = FakeSession()
    _on(monkeypatch, session)
    monkeypatch.setattr(main, "unverified_signups", _fails(ConnectionError("db down")))
    with pytest.raises(ConnectionError):
        await main.purge_unverified_signups(_settings())
    assert (session.commits, session.rollbacks) == (0, 1)


async def test_a_charge_run_that_stops_fails_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    session = FakeSession()
    _on(monkeypatch, session)
    monkeypatch.setattr(main, "build_payments", lambda _settings: SimpleNamespace(configured=True))
    monkeypatch.setattr(main, "run_charges", _fails(ConnectionError("db down")))
    with pytest.raises(ConnectionError):
        await main.charge_subscriptions(_settings())
    assert session.rollbacks == 1


async def test_charges_without_a_payment_provider_are_skipped_not_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(main, "build_payments", lambda _settings: SimpleNamespace(configured=False))
    assert await main.charge_subscriptions(_settings()) == 0


async def test_alert_checks_in_the_control_plane_that_fail_fail_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = FakeSession()
    _on(monkeypatch, session)

    async def no_tenants(_settings: object) -> list[UUID]:
        return []

    async def findings(*_args: object, **_kw: object) -> tuple[list[object], TenantPass]:
        return [], TenantPass()

    monkeypatch.setattr(main, "_tenants_with_databases", no_tenants)
    monkeypatch.setattr(main, "get_databases", lambda _settings: object())
    monkeypatch.setattr(main, "sign_in_findings", findings)
    monkeypatch.setattr(main, "run_alert_checks", _fails(ConnectionError("db down")))
    with pytest.raises(ConnectionError):
        await main.check_alerts(_settings())
    assert (session.commits, session.rollbacks) == (0, 1)


async def test_an_organization_whose_code_cannot_be_looked_up_counts_as_failed() -> None:
    from datetime import UTC, datetime

    from connect.hosts.scheduler.alerts import sign_in_findings

    class Registry:
        async def by_id(self, _tenant_id: UUID) -> Any:
            raise LookupError("no such organization")

    databases = SimpleNamespace(registry=Registry())
    found, organizations = await sign_in_findings(
        databases,  # type: ignore[arg-type]
        [TENANT],
        now=datetime(2026, 11, 20, tzinfo=UTC),
    )
    assert found == []
    assert (organizations.state, organizations.failed) == ("failed", 1)
    assert organizations.summary()["failures"] == [
        {"tenant_id": str(TENANT), "error_type": "LookupError"}
    ]


async def test_the_sam_organization_list_that_cannot_be_read_fails_the_run() -> None:
    session = FakeSession(broken=ConnectionError("control plane down"))
    databases = SimpleNamespace(control_plane=lambda: session)
    with pytest.raises(ConnectionError):
        await sam._sam_tenants(databases)  # type: ignore[arg-type]  # pyright: ignore[reportPrivateUsage]
    assert (session.rollbacks, session.closed) == (1, True)


@dataclass(frozen=True)
class Due:
    instance_id: UUID


class Opened:
    def __init__(self, session: FakeSession) -> None:
        self._session = session

    async def __aenter__(self) -> FakeSession:
        return self._session

    async def __aexit__(self, *_exc: object) -> None:
        return None


async def test_a_timed_move_that_fails_counts_the_organization_and_keeps_the_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    moved, refused, broken = (Due(UUID(int=n)) for n in (1, 2, 3))
    sessions: list[FakeSession] = []

    def tenant(_tenant_id: UUID, **_kw: object) -> Opened:
        sessions.append(FakeSession())
        return Opened(sessions[-1])

    class Workflows:
        async def due(self, _tenant_id: UUID) -> list[Due]:
            return [moved, refused, broken]

        async def run_due(self, _tenant_id: UUID, item: Due) -> bool:
            if item is refused:
                raise ConflictError("a check said no")
            if item is broken:
                raise RuntimeError("the row could not be written")
            return True

    async def tenants(_settings: object) -> list[UUID]:
        return [TENANT]

    def workflows(_session: AsyncSession) -> Workflows:
        return Workflows()

    monkeypatch.setattr(main, "get_databases", lambda _settings: SimpleNamespace(tenant=tenant))
    monkeypatch.setattr(main, "_tenants_with_databases", tenants)
    monkeypatch.setattr(main, "workflow_service", workflows)
    outcome = await main.run_timed_moves(_settings())
    # The move that went through is kept and counted; the refused one is tolerated (its
    # rules said no, and it is tried again); the broken one fails the organization.
    assert (outcome.state, outcome.handled, outcome.failed) == ("failed", 1, 1)
    assert outcome.summary()["failures"] == [
        {"tenant_id": str(TENANT), "error_type": "ItemsFailed", "error_cause": "RuntimeError"}
    ]
    # The refused move is also kept as a problem of its run, in a session of its own.
    listing, first, second, _problem, third = sessions
    assert (listing.commits, first.commits, second.rollbacks, third.rollbacks) == (1, 1, 1, 1)


async def test_timed_moves_that_are_only_refused_succeed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    item = Due(UUID(int=1))

    class Workflows:
        async def due(self, _tenant_id: UUID) -> list[Due]:
            return [item]

        async def run_due(self, _tenant_id: UUID, _item: Due) -> bool:
            raise ConflictError("frozen meanwhile")

    async def tenants(_settings: object) -> list[UUID]:
        return [TENANT]

    monkeypatch.setattr(
        main,
        "get_databases",
        lambda _settings: SimpleNamespace(tenant=lambda *_a, **_k: Opened(FakeSession())),
    )
    monkeypatch.setattr(main, "_tenants_with_databases", tenants)
    monkeypatch.setattr(main, "workflow_service", lambda _session: Workflows())
    outcome = await main.run_timed_moves(_settings())
    assert (outcome.state, outcome.handled) == ("succeeded", 0)
