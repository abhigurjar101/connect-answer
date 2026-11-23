"""Each of the three migration lines upgrades a fresh database to its head, and is
forward-only (ADR-007): a baseline cannot be downgraded."""

import pytest
from alembic import command

from connect.platform.persistence import migrations
from testsupport import DatabaseUrls, drop_database, recreate_database, with_database

pytestmark = [pytest.mark.integration, pytest.mark.migration]


@pytest.mark.parametrize("line", migrations.LINES)
def test_each_line_upgrades_from_scratch_to_head(
    database_urls: DatabaseUrls, line: migrations.Line
) -> None:
    name = f"{database_urls.prefix}_rehearsal_{line}"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade(line, url)
        assert migrations.current(url) == migrations.head(line)
        # Running it again changes nothing.
        migrations.upgrade(line, url)
        assert migrations.current(url) == migrations.head(line)
    finally:
        drop_database(database_urls.server, name)


@pytest.mark.parametrize("line", migrations.LINES)
def test_lines_are_forward_only(database_urls: DatabaseUrls, line: migrations.Line) -> None:
    name = f"{database_urls.prefix}_rehearsal_down_{line}"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade(line, url)
        with pytest.raises(NotImplementedError):
            command.downgrade(migrations.config_for(line, url), "base")
    finally:
        drop_database(database_urls.server, name)


def test_the_tenant_line_has_no_row_level_security(database_urls: DatabaseUrls) -> None:
    """The database is the tenant boundary (ADR-002): no policies in a tenant database."""
    from sqlalchemy import create_engine, text

    name = f"{database_urls.prefix}_rehearsal_rls"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade("tenant", url)
        engine = create_engine(url)
        with engine.connect() as connection:
            policies = connection.execute(text("SELECT count(*) FROM pg_policies")).scalar()
            forced = connection.execute(
                text("SELECT count(*) FROM pg_class WHERE relrowsecurity AND relkind = 'r'")
            ).scalar()
        engine.dispose()
        assert (policies, forced) == (0, 0)
    finally:
        drop_database(database_urls.server, name)
