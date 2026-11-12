"""Alembic upgrade and downgrade on a fresh database."""

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from testsupport import DatabaseUrls, run_alembic

pytestmark = [pytest.mark.integration, pytest.mark.migration]


def test_upgrade_downgrade_upgrade(database_urls: DatabaseUrls) -> None:
    rehearsal = "connect_migration_rehearsal"
    engine = create_engine(database_urls.admin, isolation_level="AUTOCOMMIT")
    with engine.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{rehearsal}" WITH (FORCE)'))
        connection.execute(text(f'CREATE DATABASE "{rehearsal}"'))
    engine.dispose()
    admin = make_url(database_urls.admin)
    url = admin.set(database=rehearsal).render_as_string(hide_password=False)
    run_alembic(url, "head")
    run_alembic(url, "base", downgrade=True)
    run_alembic(url, "head")
