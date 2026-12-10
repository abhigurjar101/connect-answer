# pyright: reportPrivateUsage=false
"""The board's saved views against PostgreSQL (t_0058): a view is kept and read back with its
filters, shared views reach the team, the owner changes and deletes, and a person's names
stay unique. Synthetic data."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from test_outreach_send_db import TENANT, _tenants

from connect.modules.intake.application.board_views import BoardViews, ViewDraft
from connect.modules.intake.infrastructure.board_view_repository import SqlBoardViews
from connect.modules.intake.tests.fakes import NOW, USER
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

OTHER = UUID("55555555-5555-4555-8555-555555555555")


async def test_views_are_kept_shared_changed_and_deleted(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        views = BoardViews(SqlBoardViews(session), now=lambda: NOW)
        mine = await views.create(
            TENANT,
            USER,
            ViewDraft("New orders", {"patient": "new", "status": ["qualification"], "q": "x"}),
        )
        team = await views.create(TENANT, OTHER, ViewDraft("Team view", {}, shared=True))
        await views.create(TENANT, OTHER, ViewDraft("Their own", {}))
        await session.commit()

        listed = await views.list(TENANT, USER)
        assert [(v.name, dict(v.filters), v.shared) for v in listed] == [
            ("New orders", {"patient": "new", "status": ("qualification",)}, False),
            ("Team view", {}, True),
        ]
        assert team.id in {v.id for v in listed}

        changed = await views.update(TENANT, USER, mine.id, name="Renamed", shared=True)
        await session.commit()
        assert [v.name for v in await views.list(TENANT, OTHER)] == [
            "Team view",
            "Their own",
            "Renamed",
        ]
        assert changed.shared is True

        await views.delete(TENANT, USER, mine.id)
        await session.commit()
        assert [v.name for v in await views.list(TENANT, USER)] == ["Team view"]

        with pytest.raises(DBAPIError):
            await session.execute(
                text(
                    "INSERT INTO intake_board_views (id, tenant_id, owner_id, name, created_at,"
                    " updated_at) VALUES (:i, :t, :o, 'Team view', now(), now())"
                ),
                {"i": uuid4(), "t": TENANT, "o": OTHER},
            )
        await session.rollback()
