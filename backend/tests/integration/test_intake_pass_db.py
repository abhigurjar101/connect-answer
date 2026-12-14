# pyright: reportPrivateUsage=false
"""The background pass on real storage: each order is committed on its own, and a database
error in one order is rolled back alone while the others are kept. Synthetic data only."""

from __future__ import annotations

from dataclasses import replace
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_send_db import TENANT, _tenants

from connect.composition.contacts.wiring import contact_service, profile_service
from connect.composition.coverage.wiring import authorization_service, payer_service, policy_service
from connect.composition.directory.wiring import directory_service
from connect.composition.intake.wiring import intake_lists, intake_store
from connect.composition.messaging.wiring import messaging_service
from connect.modules.intake.application.engine import Checkpoint
from connect.modules.intake.application.engine import Engine as IntakeEngine
from connect.modules.intake.domain.case import Case
from connect.modules.intake.tests import fakes
from connect.modules.intake.tests.fakes import CPAP_FAX, World
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

PARTIAL = CPAP_FAX.split("\f")[0]
OTHER = PARTIAL.replace("Testa Sampleton", "Riley Fixture").replace("ZZT0001234", "TEST555000")


async def _hire(session: AsyncSession, world: World, tenant_id: UUID) -> IntakeEngine:
    store = intake_store(session)
    sample = world.store.agents[fakes.TENANT]
    await store.save_agent(replace(sample, tenant_id=tenant_id))
    await payer_service(session).replace_all(tenant_id, world.payer_list)
    await store.replace_fee_lines(tenant_id, world.store.fees)
    for rule_set in world.store.rules.values():
        await store.save_rule_set(tenant_id, rule_set, by=fakes.USER)
    return IntakeEngine(
        store,
        world.outside,
        lists=intake_lists(session),
        directory=directory_service(session),
        payers=payer_service(session),
        contacts=contact_service(session),
        profiles=profile_service(session),
        policies=policy_service(session),
        authorizations=authorization_service(session),
        messaging=messaging_service(session, (world.outbox, world.outbox), now=lambda: world.clock),
        now=lambda: world.clock,
    )


async def _fax(engine: IntakeEngine, body: str) -> Case:
    fax = await engine.receive(
        TENANT, data=body.encode(), content_type="text/plain", source="upload", sender="t"
    )
    [case] = await engine.sort(TENANT, fax.id)
    return await engine.advance(TENANT, case.id)


async def test_a_database_error_in_one_order_is_rolled_back_alone(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        first = await _fax(engine, PARTIAL)
        second = await _fax(engine, OTHER)
        assert first.waiting_for == second.waiting_for == "doctor"
        await session.commit()

        world.later(days=3)
        store = intake_store(session)
        engine = IntakeEngine(
            store,
            world.outside,
            lists=intake_lists(session),
            directory=directory_service(session),
            payers=payer_service(session),
            contacts=contact_service(session),
            profiles=profile_service(session),
            policies=policy_service(session),
            authorizations=authorization_service(session),
            messaging=messaging_service(
                session, (world.outbox, world.outbox), now=lambda: world.clock
            ),
            now=lambda: world.clock,
        )
        real = store.save_case

        async def broken(case: Case) -> None:
            if case.id == second.id:
                # A real database error: the transaction can do nothing more until it is
                # rolled back.
                await session.execute(text("SELECT 1 / 0"))
            await real(case)

        store.save_case = broken  # pyright: ignore[reportAttributeAccessIssue]
        faxes = len(world.outbox.all("fax"))
        checkpoint = Checkpoint(keep=session.commit, undo=session.rollback)
        assert await engine.run_due(TENANT, checkpoint=checkpoint) == 2
        assert len(world.outbox.all("fax")) == faxes + 1
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        store = intake_store(session)
        kept = await store.get_case(TENANT, first.id)
        taken_back = await store.get_case(TENANT, second.id)
        assert kept is not None and taken_back is not None
        assert (kept.attempts, kept.state) == (2, "waiting")
        assert (taken_back.attempts, taken_back.state) == (1, "waiting")
        # The record of the reminder that went is committed: the next pass sends only the
        # reminder that was taken back, never the first one again.
        engine = IntakeEngine(
            store,
            world.outside,
            lists=intake_lists(session),
            directory=directory_service(session),
            payers=payer_service(session),
            contacts=contact_service(session),
            profiles=profile_service(session),
            policies=policy_service(session),
            authorizations=authorization_service(session),
            messaging=messaging_service(
                session, (world.outbox, world.outbox), now=lambda: world.clock
            ),
            now=lambda: world.clock,
        )
        faxes = len(world.outbox.all("fax"))
        assert (
            await engine.run_due(TENANT, checkpoint=Checkpoint(session.commit, session.rollback))
            == 1
        )
        assert len(world.outbox.all("fax")) == faxes + 1
        await session.commit()
