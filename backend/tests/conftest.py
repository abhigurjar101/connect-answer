"""PostgreSQL fixtures for database per tenant, migrated once per test session.

Needs `CONNECT_TEST_DATABASE_URL` (a superuser on a throwaway server, e.g. the one
`scripts/setup/test-db.ps1 start` runs); database tests are skipped without it.
"""

import base64
import json
import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession

from connect.platform.persistence.databases import set_databases, shared_engine
from connect.platform.persistence.field_keys import set_default_key_wrapper
from connect.platform.security.field_crypto import LocalKeyWrapper
from testsupport import (
    APP_PASSWORD,
    APP_ROLE,
    CLUSTER_CODE,
    TENANT_PASSWORD,
    TENANT_ROLE,
    DatabaseUrls,
    TenantDatabases,
    app_url_for,
    ensure_role,
    prepare_template,
    psycopg_url,
    recreate_database,
    run_line,
    server_base,
    with_database,
)

# Control-plane and platform tables a test may fill; emptied after each test.
_CONTROL_TABLES = (
    "messaging_inbox, messaging_outbox, tenant_memberships, tenant_invitations, "
    "tenant_operation, tenant_lifecycle_event, tenant_host, tenant_modules, tenants, "
    "auth_events, user_tokens, user_credentials, user_sessions, users, staff_audit_log, "
    "organization_invitations, staff_alerts, billing_invoices, tenant_payment_methods, "
    "tenant_subscriptions, pending_registration, sign_in_directory, passkey_directory"
)
_PLATFORM_TABLES = (
    "messaging_inbox, messaging_outbox, concierge_leads, concierge_voice_calls, "
    "tenant_work_item, job_fire, job_trigger, job_tenant_binding, job_definition, dead_letter, "
    "ai_usage_call, ai_usage_limit, knowledge_passages, knowledge_changes, knowledge_items, "
    "knowledge_releases"
)


# One throwaway field KEK per run (D38), shared by apps under test (through the test secret
# store) and by sessions tests open directly, so either can open what the other sealed.
_FIELD_KEK = os.urandom(32)
_FIELD_KEK_NAME = "platform/field-kek"


@pytest.fixture(scope="session", autouse=True)
def field_key_wrapper() -> Iterator[None]:
    set_default_key_wrapper(LocalKeyWrapper(_FIELD_KEK, reference=f"secret:{_FIELD_KEK_NAME}"))
    yield
    set_default_key_wrapper(None)


@pytest.fixture(scope="session")
def database_urls(tmp_path_factory: pytest.TempPathFactory) -> Iterator[DatabaseUrls]:
    external = os.environ.get("CONNECT_TEST_DATABASE_URL")
    if not external:
        pytest.skip("CONNECT_TEST_DATABASE_URL is not set: no PostgreSQL for database tests")
    server = psycopg_url(external)
    prefix = os.environ.get("CONNECT_TEST_DB_PREFIX", "cat")
    ensure_role(server, APP_ROLE, APP_PASSWORD, "NOSUPERUSER NOBYPASSRLS")
    ensure_role(server, TENANT_ROLE, TENANT_PASSWORD, "NOSUPERUSER NOBYPASSRLS")
    control, platform_db, template = f"{prefix}_control", f"{prefix}_platform", f"{prefix}_template"
    for name in (control, platform_db):
        recreate_database(server, name)
    admin = with_database(server, control)
    platform_admin = with_database(server, platform_db)
    run_line("control_plane", admin)
    run_line("platform", platform_admin)
    prepare_template(server, template)
    engine = create_engine(admin)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenant_cluster (id, code, region, postgres_endpoint_ref,"
                " pgbouncer_txn_endpoint_ref) VALUES (gen_random_uuid(), :code, 'test',"
                " :direct, :pooled)"
            ),
            {
                "code": CLUSTER_CODE,
                "direct": f"clusters/{CLUSTER_CODE}/direct",
                "pooled": f"clusters/{CLUSTER_CODE}/pooled",
            },
        )
    engine.dispose()
    secrets = Path(tmp_path_factory.mktemp("secrets")) / "secrets.json"
    secrets.write_text(
        json.dumps({_FIELD_KEK_NAME: base64.b64encode(_FIELD_KEK).decode("ascii")}),
        encoding="utf-8",
    )
    urls = DatabaseUrls(
        server=server,
        prefix=prefix,
        admin=admin,
        app=app_url_for(admin),
        platform_admin=platform_admin,
        platform_app=app_url_for(platform_admin),
        secrets_path=str(secrets),
    )
    assert server_base(server)
    yield urls


@pytest.fixture
def admin_engine(database_urls: DatabaseUrls) -> Iterator[Engine]:
    """The control plane as superuser."""
    engine = create_engine(database_urls.admin)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def app_engine(database_urls: DatabaseUrls) -> Iterator[Engine]:
    """The control plane as the application role."""
    engine = create_engine(database_urls.app)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def platform_engine(database_urls: DatabaseUrls) -> Iterator[Engine]:
    engine = create_engine(database_urls.platform_admin)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
async def tenant_dbs(database_urls: DatabaseUrls) -> AsyncIterator[TenantDatabases]:
    databases = TenantDatabases(urls=database_urls, template=f"{database_urls.prefix}_template")
    try:
        yield databases
    finally:
        # Close the process's cached engines first, so the databases can be dropped.
        await set_databases(None)
        databases.drop_all()


@pytest.fixture
async def clean_database(
    database_urls: DatabaseUrls, tenant_dbs: TenantDatabases
) -> AsyncIterator[None]:
    try:
        yield
    finally:
        await set_databases(None)
        tenant_dbs.drop_all()
        for url, tables in (
            (database_urls.admin, _CONTROL_TABLES),
            (database_urls.platform_admin, _PLATFORM_TABLES),
        ):
            engine = create_engine(url)
            with engine.begin() as connection:
                connection.execute(text(f"TRUNCATE TABLE {tables} CASCADE"))
            engine.dispose()


@pytest.fixture
async def app_session(
    database_urls: DatabaseUrls, clean_database: None
) -> AsyncIterator[AsyncSession]:
    """The control plane as the application role, through the async driver."""
    engine = shared_engine(database_urls.app, null_pool=True)
    session = AsyncSession(engine)
    try:
        yield session
    finally:
        await session.rollback()
        await session.close()
        await engine.dispose()


@pytest.fixture
def every_permission(monkeypatch: pytest.MonkeyPatch) -> None:
    """For HTTP tests with no tenant database: the caller holds every functionality at
    write, so the route's own logic is what the test exercises. The permission rule has its
    own tests (`tests/invariants`)."""
    from connect.platform.auth import permissions
    from connect.platform.security.catalog import FUNCTIONALITIES, Level

    async def full(*_args: object, **_kwargs: object) -> dict[str, Level]:
        return dict.fromkeys(FUNCTIONALITIES, Level.WRITE)

    monkeypatch.setattr(permissions, "request_snapshot", full)
