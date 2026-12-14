# pyright: reportPrivateUsage=false
"""Wireframes W12 to W14 against PostgreSQL, with no new table or column: the indexing
draft is kept sealed with the case, the "opened" mark is a plain case mark, and the
reminder gap and review link are client settings. Synthetic data."""

from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_intake_db import _fax, _hire
from test_outreach_send_db import TENANT, _tenants

from connect.composition.intake.wiring import intake_store
from connect.modules.intake.domain.drafts import IndexDraft
from connect.modules.intake.domain.ready import OPENED, opened_ids
from connect.modules.intake.tests.fakes import USER, World
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]


async def test_the_draft_the_opened_mark_and_the_settings_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    world.set_settings(reminder_gap_hours=6, review_url="https://reviews.example.test/sample")
    item_id, message_id = uuid4(), uuid4()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        case = await _fax(engine, TENANT)
        draft = IndexDraft(item_id, (("patient_dob", "03/04/1957"),), USER, world.clock)
        await store.save_case(
            replace(case, index_draft=draft, marks=case.marks | {f"{OPENED}{message_id}"})
        )
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = (
            await session.execute(
                text("SELECT string_agg(encode(values_sealed, 'escape'), '') FROM intake_cases")
            )
        ).scalar_one()
        # The draft is sealed with the case: its value is never in the clear.
        assert "patient_dob" not in sealed and "03/04/1957" not in sealed

    async with tenant_dbs.session(TENANT) as session:
        store = intake_store(session)
        saved = await store.get_case(TENANT, case.id)
        assert saved is not None and saved.index_draft == draft
        assert opened_ids(saved.marks) == frozenset({message_id})
        agent = await store.agent(TENANT)
        assert agent is not None
        assert agent.settings.reminder_gap_hours == 6
        assert agent.settings.review_url == "https://reviews.example.test/sample"
        # A case saved again keeps its draft; clearing it reads back as none.
        await store.save_case(replace(saved, index_draft=None))
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        cleared = await intake_store(session).get_case(TENANT, case.id)
        assert cleared is not None and cleared.index_draft is None
