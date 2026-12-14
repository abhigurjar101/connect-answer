"""The background pass for one organization: a mailbox that cannot be read, or no file
storage, never stops the orders from moving, and only the mailbox the client named is read.
Against the memory store; synthetic data only."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from structlog.testing import capture_logs

from connect.composition.intake import wiring as hosts_intake
from connect.hosts.scheduler import intake as scheduler
from connect.integrations.ports import FaxAttachment, FaxMail, OutsideSystemError
from connect.modules.intake.application.engine import Engine
from connect.modules.intake.application.ports import Outside, StockOutcome
from connect.modules.intake.domain.connections import Connections
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, World
from connect.platform.config.settings import Settings
from connect.platform.jobs import ItemsFailed

PARTIAL = CPAP_FAX.split("\f")[0]


class Session:
    """Counts what the pass asks of the database."""

    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def get(self, *args: Any, **kwargs: Any) -> None:
        """No saved row: Intake's accuracy settings read as their defaults."""
        return None


class BrokenInbox:
    def __init__(self) -> None:
        self.rotated: list[str] = []

    def fetch(self, *, after: datetime, limit: int) -> Sequence[FaxMail]:
        raise RuntimeError("the mailbox answer could not be read")

    def files(self, mail: FaxMail) -> Sequence[FaxAttachment]:
        return ()


def _settings() -> Settings:
    return Settings(_env_file=None, env="dev")  # type: ignore[call-arg]


async def _due(world: World) -> None:
    await world.one(PARTIAL)
    world.later(days=3)


def _wire(monkeypatch: pytest.MonkeyPatch, world: World, inbox: object | None) -> list[str]:
    asked: list[str] = []

    async def fax_inbox(*args: Any, **kwargs: Any) -> object | None:
        asked.append(str(args[3]))
        return inbox

    async def keep_rotated(*args: Any, **kwargs: Any) -> None:
        return None

    def engine(store: object, outside: Outside, **_ports: object) -> Engine:
        return world.engine

    monkeypatch.setattr(scheduler, "intake_store", lambda session, files=None, **_kw: world.store)
    monkeypatch.setattr(scheduler, "Engine", engine)
    monkeypatch.setattr(scheduler, "fax_inbox", fax_inbox)
    monkeypatch.setattr(scheduler, "keep_rotated", keep_rotated)
    # The client's connections and stock (t_0054) are kept in memory here: the mailbox
    # route, Parachute off, no catalogue, so no stock is held.
    monkeypatch.setattr(scheduler, "SqlConnections", lambda session: NoConnections())
    # Every website switched on, so the order system stays as the world has it.
    monkeypatch.setattr(scheduler, "site_switches", lambda session, logins: AllOn())
    monkeypatch.setattr(scheduler, "IntakeStock", lambda session: NoStock())
    monkeypatch.setattr(scheduler, "InventoryCatalogue", lambda session: None)
    # No referral portal registrations wait (the portal is tested on its own).
    monkeypatch.setattr(scheduler, "referral_handover", lambda *args, **kwargs: NoReferrals())
    # No mailbox is switched on on the Mailboxes screen; only Intake's Settings name one.
    monkeypatch.setattr(scheduler, "mailbox_service", lambda session, settings: NoMailboxes())
    return asked


class NoMailboxes:
    async def enabled_for(self, tenant_id: UUID, purpose: str) -> None:
        return None


class NoReferrals:
    async def hand_over(self, tenant_id: UUID, checkpoint: object) -> int:
        return 0


class NoConnections:
    async def connections(self, tenant_id: UUID) -> Connections:
        return Connections(tenant_id=tenant_id)

    async def save_connections(self, connections: Connections) -> None:
        return None


class AllOn:
    async def settle(self, tenant_id: UUID) -> Connections:
        return Connections(tenant_id=tenant_id, bonafide_on=True, mycgs_on=True, noridian_on=True)


class NoStock:
    async def hold(self, tenant_id: UUID, order_id: UUID, lines: object) -> StockOutcome:
        return StockOutcome()

    async def held(self, tenant_id: UUID, order_id: UUID) -> list[object]:
        return []

    async def release(self, tenant_id: UUID, order_id: UUID) -> int:
        return 0


async def _pass(world: World, outside: Outside, session: Session) -> int:
    return await scheduler._one_pass(  # pyright: ignore[reportPrivateUsage]
        cast(AsyncSession, session), _settings(), outside, lambda _s: world.messaging, TENANT
    )


async def test_without_file_storage_no_mail_is_read_and_orders_still_move(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World()
    world.set_settings(fax_mailbox="faxes@clinic.test")
    await _due(world)
    asked = _wire(monkeypatch, world, BrokenInbox())
    picked = await _pass(world, replace(world.outside, files=hosts_intake.NoFiles()), Session())
    assert asked == [] and picked == 1
    assert next(iter(world.store.cases.values())).attempts == 2


async def test_without_a_named_fax_mailbox_no_mailbox_is_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World()
    asked = _wire(monkeypatch, world, BrokenInbox())
    await _pass(world, world.outside, Session())
    assert asked == []
    # The host never falls back to the connected person's own inbox either.
    assert await hosts_intake.fax_inbox(cast(AsyncSession, None), _settings(), TENANT, " ") is None


async def test_a_mailbox_that_fails_never_stops_the_orders_but_fails_the_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World()
    world.set_settings(fax_mailbox="faxes@clinic.test", fax_start_at=world.clock)
    await _due(world)
    asked = _wire(monkeypatch, world, BrokenInbox())
    session = Session()
    with capture_logs() as logs, pytest.raises(ItemsFailed) as failed:
        await _pass(world, world.outside, session)
    # The orders moved and were kept; the organization counts as failed for the mailbox.
    assert asked == ["faxes@clinic.test"]
    assert (failed.value.handled, failed.value.failed) == (1, 1)
    assert type(failed.value.__cause__) is RuntimeError
    assert next(iter(world.store.cases.values())).attempts == 2
    assert session.rollbacks == 1 and session.commits >= 2
    assert {"event": "intake.inbox_failed", "error": "RuntimeError", "log_level": "warning"} in logs


async def test_an_order_that_fails_on_the_pass_fails_the_organization_after_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World()
    first = await world.one(PARTIAL)
    second = await world.one(
        PARTIAL.replace("Testa Sampleton", "Riley Fixture").replace("ZZT0001234", "TEST555000")
    )
    world.later(days=3)
    _wire(monkeypatch, world, None)
    real = world.store.save_case

    async def broken(case: Any) -> None:
        if case.id == second.id:
            raise RuntimeError("the database refused the row")
        await real(case)

    world.store.save_case = broken  # type: ignore[method-assign]
    with pytest.raises(ItemsFailed) as failed:
        await _pass(world, world.outside, Session())
    assert (failed.value.handled, failed.value.failed) == (2, 1)
    assert type(failed.value.__cause__) is RuntimeError
    assert world.case(first).attempts == 2
    assert world.case(second).attempts == 1


async def test_the_scheduler_counts_an_organization_with_failed_units_and_keeps_its_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Through `advance_intake`: the organization's session is committed, not rolled
    back, and the pass records it as failed with the error type names only."""
    tenant = uuid4()
    session = Session()

    class OneTenant:
        def tenant(self, tenant_id: object, **_kw: object) -> Any:
            class Opened:
                async def __aenter__(self) -> Session:
                    return session

                async def __aexit__(self, *exc: object) -> None:
                    return None

            return Opened()

    async def tenants(_databases: object) -> list[Any]:
        return [tenant]

    async def one_pass(*_args: object) -> int:
        try:
            raise OutsideSystemError("the fax service said no")
        except OutsideSystemError as error:
            raise ItemsFailed(handled=3, failed=1) from error

    monkeypatch.setattr(scheduler, "get_databases", lambda _settings: OneTenant())
    monkeypatch.setattr(scheduler, "build_outside", lambda _settings: None)
    monkeypatch.setattr(scheduler, "messaging_services", lambda _settings: None)
    monkeypatch.setattr(scheduler, "_intake_tenants", tenants)
    monkeypatch.setattr(scheduler, "_one_pass", one_pass)
    outcome = await scheduler.advance_intake(_settings())
    assert (outcome.state, outcome.tried, outcome.failed, outcome.handled) == ("failed", 1, 1, 3)
    assert outcome.summary()["failures"] == [
        {"tenant_id": str(tenant), "error_type": "ItemsFailed", "error_cause": "OutsideSystemError"}
    ]
    assert (session.commits, session.rollbacks) == (1, 0)


async def test_an_organization_list_that_cannot_be_read_fails_the_run() -> None:
    class Broken:
        def control_plane(self) -> Any:
            return BrokenSession()

    class BrokenSession(Session):
        async def execute(self, *_args: object, **_kw: object) -> Any:
            raise ConnectionError("the control plane is down")

        async def close(self) -> None:
            return None

    with pytest.raises(ConnectionError):
        await scheduler._intake_tenants(cast(Any, Broken()))  # pyright: ignore[reportPrivateUsage]
