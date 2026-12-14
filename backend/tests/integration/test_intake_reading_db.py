# pyright: reportPrivateUsage=false
"""Reading a fax against PostgreSQL with a short idle-in-transaction limit: the engine ends
the transaction before the slow document reader, so the upload works however long the
reader takes; holding the transaction (the old way) loses the connection. Invented data,
no outside calls: the reader is a fake that sleeps."""

import time
from dataclasses import replace
from uuid import UUID

import pytest
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from test_intake_db import _hire
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.intake.wiring import intake_store
from connect.integrations.ports import DocumentText
from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.engine import READING
from connect.modules.intake.infrastructure.simulators import TextWords
from connect.modules.intake.tests.fakes import CPAP_FAX, USER, World
from testsupport import TENANT_ROLE, TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

IDLE_LIMIT = "1s"
READER_SECONDS = 2.5
"""Longer than the limit between two statements, as Azure's reader is against 15 s."""


class SlowWords(TextWords):
    """The document reader, taking longer than the idle limit (it blocks, as the real
    reader's polling does; the engine runs it in a thread)."""

    def read(self, *, data: bytes, content_type: str) -> DocumentText:
        time.sleep(READER_SECONDS)
        return super().read(data=data, content_type=content_type)


def _idle_limit(tenant_dbs: TenantDatabases, tenant_id: UUID) -> None:
    """The test role's idle-in-transaction limit in this tenant's database, as `fleet.py`
    sets the app role's (15 s) when an organization is provisioned."""
    admin = create_engine(tenant_dbs.url(tenant_id, admin=True), poolclass=pool.NullPool)
    try:
        with admin.begin() as connection:
            name = connection.execute(text("SELECT current_database()")).scalar_one()
            connection.exec_driver_sql(
                f'ALTER ROLE {TENANT_ROLE} IN DATABASE "{name}" '
                f"SET idle_in_transaction_session_timeout = '{IDLE_LIMIT}'"
            )
    finally:
        admin.dispose()


async def test_a_slow_reader_never_holds_a_transaction_past_the_idle_limit(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    for tenant_id in (TENANT, OTHER):
        _idle_limit(tenant_dbs, tenant_id)
    actor = Actor(user_id=USER, administrator=True)

    # As the API wires it: the engine ends the transaction before the reader.
    world = World()
    world.outside = replace(world.outside, words=SlowWords())
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        await session.commit()
        assert (
            await session.scalar(text("SHOW idle_in_transaction_session_timeout"))
        ) == IDLE_LIMIT
        engine.commit = session.commit
        store = intake_store(session)
        desk = IntakeDesk(store, engine, files=world.files, now=lambda: world.clock)
        (case,) = await desk.upload(
            TENANT, actor, data=CPAP_FAX.encode(), content_type="text/plain", name="fax.txt"
        )
        await session.commit()
        kept = await store.get_case(TENANT, case.id)
        assert kept is not None and kept.stage not in ("sort", "read")
        assert kept.waiting_for != READING and kept.values
        fax = await store.get_fax(TENANT, case.fax_id)
        assert fax is not None and fax.state == "sorted"

    # The old way, one transaction across the reader: the database closes the connection.
    world = World()
    world.outside = replace(world.outside, words=SlowWords())
    async with tenant_dbs.session(OTHER) as session:
        engine = await _hire(session, world, OTHER)
        await session.commit()
        desk = IntakeDesk(intake_store(session), engine, files=world.files)
        with pytest.raises(DBAPIError):
            await desk.upload(
                OTHER, actor, data=CPAP_FAX.encode(), content_type="text/plain", name="fax.txt"
            )
            await session.commit()
