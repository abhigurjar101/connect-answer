"""PostgreSQL fixture migrated once per test session."""

import os
from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from testsupport import ROOT, DatabaseUrls, app_url_for, psycopg_url, run_alembic


def _create_app_role(admin_url: str) -> None:
    engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    script = (ROOT / "database" / "connect" / "scripts" / "init_local_roles.sql").read_text(
        encoding="utf-8"
    )
    with engine.connect() as connection:
        connection.execute(text(script))
    engine.dispose()


@pytest.fixture(scope="session")
def database_urls() -> Iterator[DatabaseUrls]:
    external = os.environ.get("CONNECT_TEST_DATABASE_URL")
    container: object | None = None
    if external:
        admin = psycopg_url(external)
    else:
        try:
            from testcontainers.community.postgres import PostgresContainer

            started = PostgresContainer("postgres:16-alpine", driver="psycopg")
            started.start()
            container = started
            admin = psycopg_url(started.get_connection_url())
        except Exception as exc:
            pytest.skip(f"PostgreSQL is not available: {exc}")
    _create_app_role(admin)
    run_alembic(admin, "head")
    try:
        yield DatabaseUrls(admin=admin, app=app_url_for(admin))
    finally:
        if container is not None and hasattr(container, "stop"):
            container.stop()


@pytest.fixture
def admin_engine(database_urls: DatabaseUrls) -> Iterator[Engine]:
    engine = create_engine(database_urls.admin)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def app_engine(database_urls: DatabaseUrls) -> Iterator[Engine]:
    engine = create_engine(database_urls.app)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def clean_database(database_urls: DatabaseUrls) -> Iterator[None]:
    try:
        yield
    finally:
        engine = create_engine(database_urls.admin)
        with engine.begin() as connection:
            connection.execute(
                text(
                    "TRUNCATE TABLE messaging_inbox, messaging_outbox, "
                    "tenant_memberships, tenants, auth_events, users, staff_audit_log, "
                    "organization_invitations, staff_alerts, billing_invoices, "
                    "tenant_payment_methods, tenant_subscriptions CASCADE"
                )
            )
        engine.dispose()


@pytest.fixture
def app_session(app_engine: Engine, clean_database: None) -> Iterator[Session]:
    session = Session(app_engine)
    try:
        yield session
    finally:
        session.rollback()
        session.close()
