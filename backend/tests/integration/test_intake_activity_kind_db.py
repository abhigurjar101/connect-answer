"""t_0114: the activity list accepts the kind `process` (and still refuses an unknown kind),
through the real repository path. All data is invented."""

import asyncio
import selectors
from datetime import UTC, datetime
from typing import get_args
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from connect.composition.intake.wiring import intake_store
from connect.modules.intake.domain.case import Activity, ActivityKind
from connect.platform.persistence import migrations
from testsupport import DatabaseUrls, drop_database, recreate_database, with_database

pytestmark = [pytest.mark.integration, pytest.mark.migration]


def _line(kind: str) -> Activity:
    return Activity(
        id=uuid4(),
        tenant_id=uuid4(),
        case_id=None,
        at=datetime(2026, 12, 9, tzinfo=UTC),
        sub="intake",
        kind=kind,  # type: ignore[arg-type]
        text="Rule R1 v2 applied",
    )


async def _written(url: str) -> None:
    engine = create_async_engine(url)
    try:
        # Every kind the domain writes is accepted.
        for kind in get_args(ActivityKind):
            async with AsyncSession(engine) as session:
                await intake_store(session).add_activity(_line(kind))
                await session.commit()
        async with AsyncSession(engine) as session:
            rows = await session.scalars(
                text("SELECT kind FROM public.intake_activity ORDER BY seq")
            )
            assert list(rows) == list(get_args(ActivityKind))
        # An unknown kind is still refused.
        async with AsyncSession(engine) as session:
            with pytest.raises(DBAPIError):
                await intake_store(session).add_activity(_line("bogus"))
                await session.commit()
    finally:
        await engine.dispose()


def test_process_activity_is_stored_after_t_0114(database_urls: DatabaseUrls) -> None:
    name = f"{database_urls.prefix}_rehearsal_activity_kind"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade("tenant", url, "t_0113")
        sync = create_engine(url)
        try:
            # Before t_0114 the database refuses `process`.
            with pytest.raises(DBAPIError), sync.begin() as connection:
                connection.execute(
                    text(
                        "INSERT INTO public.intake_activity (id, tenant_id, at, sub, kind, text)"
                        " VALUES (gen_random_uuid(), gen_random_uuid(), now(), 'intake',"
                        " 'process', 'x')"
                    )
                )
        finally:
            sync.dispose()

        migrations.upgrade("tenant", url, "t_0114")
        # psycopg's async mode needs a selector loop (not Windows' proactor loop).
        asyncio.run(
            _written(url),
            loop_factory=lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()),
        )
    finally:
        drop_database(database_urls.server, name)
