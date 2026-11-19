"""Database helpers for integration, migration and isolation tests (database per tenant).

One PostgreSQL server (`CONNECT_TEST_DATABASE_URL`, a superuser) holds, per test run:
- `{prefix}_control` and `{prefix}_platform`, migrated once per session;
- `{prefix}_template`, a tenant database migrated once, which every test tenant's database is
  copied from (CREATE DATABASE ... TEMPLATE), so a tenant costs a fraction of a second.

`CONNECT_TEST_DB_PREFIX` (default `cat`) lets separate runs share the server without
colliding. Test tenants' databases are `{prefix}_t_{key}` and are dropped after each test.
"""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, create_engine, pool, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from connect.modules.tenants.infrastructure.fleet import sync_catalog
from connect.platform.config.settings import Settings
from connect.platform.persistence import migrations
from connect.platform.persistence.databases import shared_engine

ROOT = Path(__file__).resolve().parents[2]
APP_ROLE = "connect_app"
APP_PASSWORD = "connect_app"
TENANT_ROLE = "connect_tenant_test"
TENANT_PASSWORD = "connect_tenant_test"
CLUSTER_CODE = "test-1"


def psycopg_url(url: str) -> str:
    for prefix in ("postgresql+psycopg2://", "postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url.removeprefix(prefix)
    return url


def with_database(
    url: str, database: str, *, user: str | None = None, password: str | None = None
) -> str:
    found = make_url(url).set(database=database)
    if user is not None:
        found = found.set(username=user, password=password)
    return found.render_as_string(hide_password=False)


def app_url_for(admin_url: str) -> str:
    return (
        make_url(admin_url)
        .set(username=APP_ROLE, password=APP_PASSWORD)
        .render_as_string(hide_password=False)
    )


def server_base(url: str) -> str:
    return (
        make_url(url)
        .set(username=None, password=None, database=None)
        .render_as_string(hide_password=False)
    )


@dataclass(frozen=True, slots=True)
class DatabaseUrls:
    """`admin`/`app` are the control plane, as superuser and as the app role, so tests that
    worked on the old shared database keep their meaning for the tables still there."""

    server: str
    prefix: str
    admin: str
    app: str
    platform_admin: str
    platform_app: str
    secrets_path: str

    def settings(self, **changes: Any) -> Settings:
        """Settings for an app or a host under test, pointed at these databases."""
        values: dict[str, Any] = {
            "env": "local",
            "database_url": self.app,
            "database_migration_url": self.admin,
            "control_plane_database_url": self.app,
            "control_plane_migration_url": self.admin,
            "platform_database_url": self.platform_app,
            "platform_migration_url": self.platform_admin,
            "tenant_cluster_code": CLUSTER_CODE,
            "tenant_cluster_direct_url": with_database(self.server, "postgres"),
            "tenant_cluster_pooled_url": server_base(self.server),
            "secret_store": "local",
            "local_secret_store_path": self.secrets_path,
            # TestClient runs the app on its own event loop: no connection may be pooled
            # across loops.
            "database_null_pool": True,
        }
        values.update(changes)
        return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def async_sessions(engine: Engine) -> async_sessionmaker[AsyncSession]:
    """Async sessions on the same database and role as a synchronous test engine."""
    url = engine.url.render_as_string(hide_password=False)
    return async_sessionmaker(shared_engine(url, null_pool=True), expire_on_commit=False)


def run_line(line: migrations.Line, url: str) -> None:
    migrations.upgrade(line, url)


def _autocommit(url: str) -> Engine:
    return create_engine(url, poolclass=pool.NullPool, isolation_level="AUTOCOMMIT")


def ensure_role(server: str, name: str, password: str, options: str = "") -> None:
    engine = _autocommit(with_database(server, "postgres"))
    with engine.connect() as connection:
        exists = connection.execute(
            text("SELECT 1 FROM pg_roles WHERE rolname = :n"), {"n": name}
        ).scalar()
        verb = "ALTER" if exists else "CREATE"
        connection.exec_driver_sql(f"{verb} ROLE {name} WITH LOGIN {options} PASSWORD '{password}'")
    engine.dispose()


def recreate_database(
    server: str, name: str, *, template: str | None = None, owner: str | None = None
) -> None:
    engine = _autocommit(with_database(server, "postgres"))
    with engine.connect() as connection:
        connection.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        extra = (f" TEMPLATE {template}" if template else "") + (f" OWNER {owner}" if owner else "")
        connection.exec_driver_sql(f'CREATE DATABASE "{name}"{extra}')
    engine.dispose()


def drop_database(server: str, name: str) -> None:
    engine = _autocommit(with_database(server, "postgres"))
    with engine.connect() as connection:
        connection.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    engine.dispose()


def prepare_template(server: str, name: str) -> None:
    """A tenant database at head, with the shared test tenant role allowed to use it."""
    recreate_database(server, name)
    url = with_database(server, name)
    run_line("tenant", url)
    engine = _autocommit(url)
    with engine.connect() as connection:
        for statement in (
            f"GRANT USAGE ON SCHEMA public TO {TENANT_ROLE}",
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {TENANT_ROLE}",
            f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {TENANT_ROLE}",
        ):
            connection.exec_driver_sql(statement)
        # As the fleet runner does after every migration.
        sync_catalog(connection)
    engine.dispose()


@dataclass
class TenantDatabases:
    """Gives test tenants their own databases, copied from the template."""

    urls: DatabaseUrls
    template: str
    created: list[str] = field(default_factory=list)

    def name(self, key: str) -> str:
        return f"{self.urls.prefix}_t_{key}"

    def _write_secrets(self, key: str) -> None:
        path = Path(self.urls.secrets_path)
        values = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        credentials = json.dumps({"user": TENANT_ROLE, "password": TENANT_PASSWORD})
        for role in ("app", "worker", "migrate", "ro"):
            values[f"tenants/{key}/db/{role}"] = credentials
        values[f"clusters/{CLUSTER_CODE}/pooled"] = server_base(self.urls.server)
        values[f"clusters/{CLUSTER_CODE}/direct"] = server_base(self.urls.server)
        path.write_text(json.dumps(values), encoding="utf-8")

    def provision(self, tenant_id: UUID) -> str:
        """Give an existing registry row a database and make it active. Returns its key."""
        admin = create_engine(self.urls.admin, poolclass=pool.NullPool)
        with admin.begin() as connection:
            key = connection.execute(
                text("SELECT key FROM tenants WHERE id = :id"), {"id": tenant_id}
            ).scalar_one()
            cluster = connection.execute(
                text("SELECT id FROM tenant_cluster WHERE code = :code"), {"code": CLUSTER_CODE}
            ).scalar_one()
        name = self.name(key)
        recreate_database(self.urls.server, name, template=self.template)
        self.created.append(name)
        self._write_secrets(key)
        with admin.begin() as connection:
            connection.execute(
                text(
                    "UPDATE tenants SET status = 'active', cluster_id = :cluster,"
                    " database_name = :db, database_reference = :ref, migration_state = 'current',"
                    " schema_version = :version WHERE id = :id"
                ),
                {
                    "id": tenant_id,
                    "cluster": cluster,
                    "db": name,
                    "ref": f"tenants/{key}/db",
                    "version": migrations.head("tenant"),
                },
            )
        admin.dispose()
        return key

    def provision_all(self) -> list[UUID]:
        """Every registry row without a database gets one."""
        admin = create_engine(self.urls.admin, poolclass=pool.NullPool)
        with admin.connect() as connection:
            waiting = (
                connection.execute(text("SELECT id FROM tenants WHERE database_name IS NULL"))
                .scalars()
                .all()
            )
        admin.dispose()
        for tenant_id in waiting:
            self.provision(tenant_id)
        return list(waiting)

    def url(self, tenant_id: UUID, *, admin: bool = False) -> str:
        engine = create_engine(self.urls.admin, poolclass=pool.NullPool)
        with engine.connect() as connection:
            name = connection.execute(
                text("SELECT database_name FROM tenants WHERE id = :id"), {"id": tenant_id}
            ).scalar_one()
        engine.dispose()
        if admin:
            return with_database(self.urls.server, name)
        return with_database(self.urls.server, name, user=TENANT_ROLE, password=TENANT_PASSWORD)

    def set_role(self, tenant_id: UUID, user_id: UUID, role: str | None) -> None:
        """Put a person in the organization's own database with this role, or take their
        role away (None). The route permission check reads it from there (D35)."""
        engine = create_engine(self.url(tenant_id, admin=True), poolclass=pool.NullPool)
        try:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "INSERT INTO app_user (id, email, full_name, email_verified_at,"
                        " created_at, updated_at) VALUES (:id, :email, 'Test person', now(),"
                        " now(), now()) ON CONFLICT (id) DO NOTHING"
                    ),
                    {"id": user_id, "email": f"{user_id.hex[:12]}@example.test"},
                )
                connection.execute(
                    text("DELETE FROM user_role WHERE user_id = :user"), {"user": user_id}
                )
                if role is not None:
                    connection.execute(
                        text(
                            "INSERT INTO user_role (id, tenant_id, user_id, role, created_at)"
                            " VALUES (gen_random_uuid(), :tenant, :user, :role, now())"
                        ),
                        {"tenant": tenant_id, "user": user_id, "role": role},
                    )
        finally:
            engine.dispose()

    @asynccontextmanager
    async def session(
        self, tenant_id: UUID, *, admin: bool = False
    ) -> AsyncGenerator[AsyncSession]:
        """A session on the tenant's database (the app role, or the superuser)."""
        engine = shared_engine(self.url(tenant_id, admin=admin), null_pool=True)
        session = AsyncSession(engine, expire_on_commit=False)
        try:
            yield session
        finally:
            await session.close()
            await engine.dispose()

    def drop_all(self) -> None:
        for name in self.created:
            drop_database(self.urls.server, name)
        self.created.clear()
