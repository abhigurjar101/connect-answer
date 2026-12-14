"""People's queues and the "Docs filed" alert on real storage: the queues and the window
are kept with the settings, and documents filed on an open order leave the order marked,
with an alert item given to its owner, until the owner acknowledges it."""

from __future__ import annotations

from dataclasses import replace

import pytest
from sqlalchemy.engine import Engine
from test_intake_db import _fax, _hire  # pyright: ignore[reportPrivateUsage]
from test_outreach_send_db import TENANT, _tenants  # pyright: ignore[reportPrivateUsage]

from connect.composition.intake.wiring import intake_store
from connect.modules.intake.domain.case import Resolution
from connect.modules.intake.domain.queue import DOCS_FILED_MARK, case_status
from connect.modules.intake.domain.work_queues import StaffQueue, clean_work_queues
from connect.modules.intake.tests.fakes import CPAP_FAX, USER, World
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

FIRST_PAGE = CPAP_FAX.split("\f")[0]


async def test_queues_and_the_docs_filed_alert_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        agent = await store.agent(TENANT)
        assert agent is not None and agent.settings.overlap_days == 30
        queues = clean_work_queues([StaffQueue("order_owner", "Order owners", (USER,))])
        await store.save_agent(
            replace(
                agent,
                settings=replace(
                    agent.settings,
                    work_queues=queues,
                    status_queues=(("ready", "intake"),),
                    overlap_days=14,
                ),
            )
        )
        first = await _fax(engine, TENANT, FIRST_PAGE)
        owned = await store.get_case(TENANT, first.id)
        assert owned is not None
        await store.save_case(replace(owned, assigned_to=USER))
        second = await _fax(engine, TENANT)
        assert second.filed_on == first.order_id
        await session.commit()

        again = await store.agent(TENANT)
        assert again is not None
        assert again.settings.work_queues == queues
        assert again.settings.status_queues == (("ready", "intake"),)
        assert again.settings.overlap_days == 14

        target = await store.get_case(TENANT, first.id)
        assert target is not None and DOCS_FILED_MARK in target.marks
        assert case_status(target).key == "docs_filed"
        alerts = [
            item
            for item in await store.items(TENANT, case_id=first.id)
            if item.reason == "docs_filed"
        ]
        assert len(alerts) == 1 and alerts[0].assigned_to == USER
        assert alerts[0].detail.startswith("New documents filed on order")

        await engine.resolve(TENANT, alerts[0].id, Resolution("acknowledge", {}, ""), by=USER)
        await session.commit()
        after = await store.get_case(TENANT, first.id)
        assert after is not None and DOCS_FILED_MARK not in after.marks
        assert case_status(after).key != "docs_filed"
