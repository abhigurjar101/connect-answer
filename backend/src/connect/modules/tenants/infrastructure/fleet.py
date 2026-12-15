"""Creating tenant databases and keeping every one migrated (blueprint 16 §4, 17 §5, ADR-017).

Provisioning, all or nothing:
  roles and passwords (stored in the secret store) → a fresh database owned by the tenant's
  migrate role → tenant migrations to head → grants and role timeouts → registry `active`.
A failure marks the tenant `provision_failed` and leaves the database for inspection; a retry
drops and recreates it, never resumes halfway.

The fleet runner upgrades tenants one after another (v1 is a sequential loop): lease the
tenant, upgrade, re-apply grants and timeouts, record the version. Three failures quarantine
a tenant: it keeps serving on its old schema and is not tried again automatically.

Everything here runs from the migration job, the provisioning worker or an operator, never
on host start. It uses the cluster's direct address: CREATE DATABASE and CREATE ROLE cannot
go through a pooler.
"""

from __future__ import annotations

import json
import secrets as random
import socket
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

import structlog
from sqlalchemy import Connection, Engine, create_engine, pool, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, sessionmaker

from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.persistence import migrations
from connect.platform.secrets.store import SecretStore
from connect.platform.security.catalog import CARRIED_GRANTS, FEATURES, ROLE_DEFAULTS
from connect.platform.tenancy.context import apply_session_context_sync
from connect.platform.tenancy.registry import DatabaseRole, credential_name

log = structlog.get_logger()

ROLES: tuple[DatabaseRole, ...] = ("migrate", "app", "worker", "ro")
MAX_ATTEMPTS = 3
LEASE = timedelta(minutes=15)

# Role-level timeouts, set per database (blueprint 17 §3.2), never as startup parameters.
_TIMEOUTS: dict[DatabaseRole, dict[str, str]] = {
    "app": {
        "statement_timeout": "15s",
        "lock_timeout": "3s",
        "idle_in_transaction_session_timeout": "15s",
    },
    "worker": {
        "statement_timeout": "120s",
        "lock_timeout": "5s",
        "idle_in_transaction_session_timeout": "60s",
    },
    "migrate": {
        "statement_timeout": "0",
        "lock_timeout": "3s",
        "idle_in_transaction_session_timeout": "300s",
    },
    "ro": {
        "statement_timeout": "60s",
        "lock_timeout": "3s",
        "idle_in_transaction_session_timeout": "60s",
    },
}


def database_name(key: str) -> str:
    return f"t_{key}"


def role_name(key: str, role: DatabaseRole) -> str:
    return f"t_{key}_{role}"


def database_reference(key: str) -> str:
    return f"tenants/{key}/db"


@dataclass(frozen=True, slots=True)
class Cluster:
    id: UUID
    code: str
    direct_ref: str
    pooled_ref: str


class FleetError(Exception):
    pass


class Fleet:
    def __init__(
        self,
        *,
        control_plane: sessionmaker[Session],
        admin_url: str,
        secrets: SecretStore,
        owner: str | None = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        """`control_plane` is a session factory on the control-plane database with rights
        to update the registry. `admin_url` is the cluster's direct address as the
        provisioner role (CREATEDB, CREATEROLE)."""
        self._control_plane = control_plane
        self._admin_url = admin_url
        self._secrets = secrets
        self._owner = owner or f"{socket.gethostname()}:{random.token_hex(4)}"
        self._clock = clock

    @property
    def control_plane(self) -> sessionmaker[Session]:
        return self._control_plane

    # Cluster

    def ensure_cluster(
        self, *, code: str, region: str, direct_base: str, pooled_base: str
    ) -> Cluster:
        """The cluster row and the secrets with its addresses (v1 has one cluster)."""
        direct_ref = f"clusters/{code}/direct"
        pooled_ref = f"clusters/{code}/pooled"
        self._secrets.put(direct_ref, direct_base)
        self._secrets.put(pooled_ref, pooled_base)
        with self.staff_session() as session:
            row = session.execute(
                text("SELECT id FROM tenant_cluster WHERE code = :code"), {"code": code}
            ).one_or_none()
            if row is None:
                cluster_id = new_id()
                session.execute(
                    text(
                        "INSERT INTO tenant_cluster (id, code, region, postgres_endpoint_ref,"
                        " pgbouncer_txn_endpoint_ref) VALUES (:id, :code, :region, :direct,"
                        " :pooled)"
                    ),
                    {
                        "id": cluster_id,
                        "code": code,
                        "region": region,
                        "direct": direct_ref,
                        "pooled": pooled_ref,
                    },
                )
            else:
                cluster_id = row.id
            session.commit()
        return Cluster(id=cluster_id, code=code, direct_ref=direct_ref, pooled_ref=pooled_ref)

    def staff_session(self) -> Session:
        session = self._control_plane()
        apply_session_context_sync(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        return session

    # Provisioning

    def provision(self, tenant_id: UUID, *, cluster: Cluster) -> None:
        """Create the tenant's database and make it `active`. Idempotent for an active
        tenant; a failed one is dropped and recreated."""
        with self.staff_session() as session:
            row = session.execute(
                text("SELECT key, status FROM tenants WHERE id = :id FOR UPDATE"), {"id": tenant_id}
            ).one_or_none()
            if row is None:
                raise FleetError("no such tenant")
            if row.status == "active":
                session.rollback()
                return
            if row.status not in ("provisioning", "provision_failed"):
                raise FleetError(f"a {row.status} tenant cannot be provisioned")
            key = str(row.key)
            session.execute(
                text(
                    "UPDATE tenants SET status = 'provisioning', cluster_id = :cluster,"
                    " database_name = :db, database_reference = :ref, status_changed_at = :now"
                    " WHERE id = :id"
                ),
                {
                    "id": tenant_id,
                    "cluster": cluster.id,
                    "db": database_name(key),
                    "ref": database_reference(key),
                    "now": self._clock(),
                },
            )
            session.commit()
        try:
            self._create_database(key)
            version = self._migrate(key)
        except Exception as exc:
            log.warning("tenant.provision_failed", tenant_key=key, error=type(exc).__name__)
            self._set_status(
                tenant_id, "provision_failed", reason=f"{type(exc).__name__}: {str(exc)[:500]}"
            )
            raise
        with self.staff_session() as session:
            session.execute(
                text(
                    "UPDATE tenants SET status = 'active', schema_version = :version,"
                    " migration_state = 'current', migration_attempts = 0, last_migration_at"
                    " = :now,"
                    " last_migration_error = NULL, status_reason = NULL, status_changed_at = :now,"
                    " concurrency_token = md5(random()::text) WHERE id = :id"
                ),
                {"id": tenant_id, "version": version, "now": self._clock()},
            )
            self._event(session, tenant_id, "provisioning", "active", "provision")
            session.commit()
        log.info("tenant.provisioned", tenant_key=key)

    def _set_status(self, tenant_id: UUID, status: str, *, reason: str) -> None:
        with self.staff_session() as session:
            previous = session.execute(
                text("SELECT status FROM tenants WHERE id = :id"), {"id": tenant_id}
            ).scalar()
            session.execute(
                text(
                    "UPDATE tenants SET status = :status, status_reason = :reason,"
                    " status_changed_at = :now WHERE id = :id"
                ),
                {"id": tenant_id, "status": status, "reason": reason, "now": self._clock()},
            )
            self._event(session, tenant_id, previous, status, "provision")
            session.commit()

    def _event(
        self, session: Session, tenant_id: UUID, before: str | None, after: str, action: str
    ) -> None:
        session.execute(
            text(
                "INSERT INTO tenant_lifecycle_event (id, tenant_id, from_status, to_status,"
                " action, actor)"
                " VALUES (:id, :tenant, :before, :after, :action, :actor)"
            ),
            {
                "id": new_id(),
                "tenant": tenant_id,
                "before": before,
                "after": after,
                "action": action,
                "actor": self._owner,
            },
        )

    def _admin(self) -> Engine:
        return create_engine(self._admin_url, poolclass=pool.NullPool, isolation_level="AUTOCOMMIT")

    def role_url(self, key: str, role: DatabaseRole) -> str:
        """A synchronous URL for one of the tenant's database roles (tooling only)."""
        credentials = json.loads(self._secrets.get(credential_name(database_reference(key), role)))
        base = make_url(self._admin_url)
        return base.set(
            username=credentials["user"],
            password=credentials["password"],
            database=database_name(key),
        ).render_as_string(hide_password=False)

    def _create_database(self, key: str) -> None:
        db = database_name(key)
        engine = self._admin()
        try:
            with engine.connect() as connection:
                for role in ROLES:
                    name = role_name(key, role)
                    password = random.token_urlsafe(32)
                    exists = connection.execute(
                        text("SELECT 1 FROM pg_roles WHERE rolname = :name"), {"name": name}
                    ).scalar()
                    verb = "ALTER" if exists else "CREATE"
                    # Identifiers cannot be bound parameters; the key is checked by the
                    # registry's CHECK constraint (lowercase letters and digits only).
                    connection.exec_driver_sql(
                        f"{verb} ROLE {name} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE"
                        f" NOINHERIT PASSWORD '{password}'"
                    )
                    self._secrets.put(
                        credential_name(database_reference(key), role),
                        json.dumps({"user": name, "password": password}),
                    )
                connection.exec_driver_sql(f"DROP DATABASE IF EXISTS {db} WITH (FORCE)")
                owner = role_name(key, "migrate")
                connection.exec_driver_sql(f"GRANT {owner} TO current_user")
                connection.exec_driver_sql(f"CREATE DATABASE {db} OWNER {owner} ENCODING 'UTF8'")
                connection.exec_driver_sql(f"REVOKE ALL ON DATABASE {db} FROM PUBLIC")
                for role in ROLES:
                    connection.exec_driver_sql(
                        f"GRANT CONNECT ON DATABASE {db} TO {role_name(key, role)}"
                    )
                self._apply_timeouts(connection, key)
        finally:
            engine.dispose()

    @staticmethod
    def _apply_timeouts(connection: Connection, key: str) -> None:
        db = database_name(key)
        for role, settings in _TIMEOUTS.items():
            for name, value in settings.items():
                connection.exec_driver_sql(
                    f"ALTER ROLE {role_name(key, role)} IN DATABASE {db} SET {name} = '{value}'"
                )
            connection.exec_driver_sql(
                f"ALTER ROLE {role_name(key, role)} IN DATABASE {db} SET jit = off"
            )

    def _migrate(self, key: str) -> str:
        """Upgrade one tenant to head and re-apply grants. Returns the new version."""
        url = self.role_url(key, "migrate")
        migrations.upgrade("tenant", url)
        engine = create_engine(url, poolclass=pool.NullPool, isolation_level="AUTOCOMMIT")
        try:
            with engine.connect() as connection:
                app, worker, ro = (role_name(key, item) for item in ("app", "worker", "ro"))
                statements = [
                    "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
                    f"GRANT USAGE ON SCHEMA public TO {app}, {worker}, {ro}",
                    f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO"
                    f" {app}, {worker}",
                    f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {app}, {worker}",
                    f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {ro}",
                    f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE,"
                    f" DELETE ON TABLES TO {app}, {worker}",
                    f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON"
                    f" SEQUENCES TO {app}, {worker}",
                    f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO {ro}",
                    # The alembic version table is the migrate role's alone.
                    f"REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM {app}, {worker}",
                ]
                for statement in statements:
                    connection.exec_driver_sql(statement)
                self._audit_partitions(connection, key)
                sync_catalog(connection)
        finally:
            engine.dispose()
        return migrations.current(url)

    # The fleet

    def migrate_fleet(self, *, canary: str = "", plan: bool = False) -> dict[str, str]:
        """Upgrade every serving tenant, the canary first. Returns key → outcome."""
        target = migrations.head("tenant")
        with self.staff_session() as session:
            rows = session.execute(
                text(
                    "SELECT id, key, coalesce(schema_version, '') AS version, migration_state"
                    " FROM tenants WHERE status IN ('active', 'suspended') AND database_name"
                    " IS NOT NULL"
                    " ORDER BY (key = :canary) DESC, key"
                ),
                {"canary": canary},
            ).all()
            session.rollback()
        outcomes: dict[str, str] = {}
        for row in rows:
            if row.migration_state == "quarantined":
                outcomes[row.key] = "quarantined"
                continue
            if row.version == target and row.migration_state == "current":
                outcomes[row.key] = "current"
                if not plan:
                    self._reapply(row.key)
                continue
            if plan:
                outcomes[row.key] = f"would upgrade {row.version or 'none'} → {target}"
                continue
            outcomes[row.key] = self._migrate_one(row.id, row.key)
            if row.key == canary and outcomes[row.key] != "upgraded":
                log.error("fleet.canary_failed", tenant_key=canary)
                break
        return outcomes

    @staticmethod
    def _audit_partitions(connection: Connection, key: str) -> None:
        """Keep the audit log's months 12 ahead and every partition insert-only (t_0116).

        Runs on every release, migrated or not, after the grants. `connection` is the
        migrate role's, in autocommit."""
        app, worker = role_name(key, "app"), role_name(key, "worker")
        try:
            # Adding a month briefly locks the audit log; never queue saves behind it.
            connection.exec_driver_sql("SET lock_timeout = '5s'")
            connection.exec_driver_sql("SELECT audit_entry_ensure_partitions(12)")
        except DBAPIError as exc:
            # Twelve months are made ahead, so the next release adds what this one skipped.
            log.warning("fleet.audit_partitions_skipped", tenant_key=key, error=type(exc).__name__)
        finally:
            connection.exec_driver_sql("RESET lock_timeout")
        tables = ", ".join(
            [
                "audit_entry",
                "audit_entry_v1",
                *connection.exec_driver_sql(
                    "SELECT inhrelid::regclass::text FROM pg_inherits"
                    " WHERE inhparent = 'audit_entry'::regclass"
                ).scalars(),
            ]
        )
        # Insert-only on every partition; the frozen first table takes nothing (triggers
        # refuse changes as well).
        connection.exec_driver_sql(
            f"REVOKE UPDATE, DELETE, TRUNCATE ON {tables} FROM {app}, {worker}"
        )
        connection.exec_driver_sql(f"REVOKE INSERT ON audit_entry_v1 FROM {app}, {worker}")

    def _reapply(self, key: str) -> None:
        engine = self._admin()
        try:
            with engine.connect() as connection:
                self._apply_timeouts(connection, key)
        finally:
            engine.dispose()
        engine = create_engine(
            self.role_url(key, "migrate"), poolclass=pool.NullPool, isolation_level="AUTOCOMMIT"
        )
        try:
            with engine.connect() as connection:
                self._audit_partitions(connection, key)
        finally:
            engine.dispose()
        # A release can change the permission catalog without a tenant migration.
        engine = create_engine(self.role_url(key, "migrate"), poolclass=pool.NullPool)
        try:
            with engine.begin() as connection:
                sync_catalog(connection)
        finally:
            engine.dispose()

    def _migrate_one(self, tenant_id: UUID, key: str) -> str:
        now = self._clock()
        with self.staff_session() as session:
            claimed = session.execute(
                text(
                    "UPDATE tenants SET migration_state = 'running', migration_lease_owner ="
                    " :owner,"
                    " migration_lease_expires_at = :until WHERE id = :id AND ("
                    " migration_lease_expires_at IS NULL OR migration_lease_expires_at < :now"
                    " OR migration_lease_owner = :owner) RETURNING migration_attempts"
                ),
                {"id": tenant_id, "owner": self._owner, "until": now + LEASE, "now": now},
            ).one_or_none()
            session.commit()
        if claimed is None:
            return "busy"
        try:
            version = self._migrate(key)
            self._reapply(key)
        except Exception as exc:
            attempts = int(claimed.migration_attempts) + 1
            state = "quarantined" if attempts >= MAX_ATTEMPTS else "failed"
            with self.staff_session() as session:
                session.execute(
                    text(
                        "UPDATE tenants SET migration_state = :state, migration_attempts ="
                        " :attempts,"
                        " last_migration_error = :error, migration_lease_owner = NULL,"
                        " migration_lease_expires_at = NULL WHERE id = :id"
                    ),
                    {
                        "id": tenant_id,
                        "state": state,
                        "attempts": attempts,
                        "error": f"{type(exc).__name__}: {str(exc)[:3500]}",
                    },
                )
                session.commit()
            log.warning("fleet.migration_failed", tenant_key=key, attempts=attempts, state=state)
            return state
        with self.staff_session() as session:
            session.execute(
                text(
                    "UPDATE tenants SET migration_state = 'current', schema_version = :version,"
                    " migration_attempts = 0, last_migration_at = :now, last_migration_error"
                    " = NULL,"
                    " migration_lease_owner = NULL, migration_lease_expires_at = NULL WHERE"
                    " id = :id"
                ),
                {"id": tenant_id, "version": version, "now": self._clock()},
            )
            session.commit()
        return "upgraded"

    def release_quarantine(self, key: str) -> None:
        """An operator, after fixing the cause, lets the runner try a tenant again."""
        with self.staff_session() as session:
            session.execute(
                text(
                    "UPDATE tenants SET migration_state = 'failed', migration_attempts = 0"
                    " WHERE key = :key"
                ),
                {"key": key},
            )
            session.commit()


def sync_catalog(connection: Connection) -> None:
    """Copy the permission catalog into one tenant database (blueprint 09 §1).

    Features and functionalities are upserted; ones no longer in code are marked inactive,
    never deleted, so grants that name them stay valid. Each system role's defaults are
    inserted only where the organization has no grant yet, so its own changes are kept.
    Then `CARRIED_GRANTS` give any role, the organization's own roles included, what a
    catalog change would otherwise take away; again only where the role has no level yet.
    """
    # Declaration order is display order. `is_enabled` is the organization's own switch: a
    # new feature starts on, and the sync never writes it again.
    features = [
        {
            "code": item.code,
            "module": item.module,
            "name": item.name,
            "description": item.description,
            "sort": position,
        }
        for position, item in enumerate(FEATURES)
    ]
    functionalities = [
        {
            "code": item.code,
            "feature": feature.code,
            "name": item.name,
            "kind": int(item.kind),
            "description": item.description,
            "sort": position,
        }
        for feature in FEATURES
        for position, item in enumerate(feature.functionalities)
    ]
    connection.execute(
        text(
            "INSERT INTO auth_feature (code, module, name, description, sort_order, is_active,"
            " synced_at) VALUES (:code, :module, :name, :description, :sort, true, now())"
            " ON CONFLICT (code) DO UPDATE SET module = excluded.module, name = excluded.name,"
            " description = excluded.description, sort_order = excluded.sort_order,"
            " is_active = true, synced_at = now()"
        ),
        features,
    )
    connection.execute(
        text(
            "INSERT INTO auth_functionality (code, feature_code, name, kind, description,"
            " sort_order, is_active, synced_at) VALUES (:code, :feature, :name, :kind,"
            " :description, :sort, true, now()) ON CONFLICT (code) DO UPDATE SET"
            " feature_code = excluded.feature_code, name = excluded.name, kind = excluded.kind,"
            " description = excluded.description, sort_order = excluded.sort_order,"
            " is_active = true, synced_at = now()"
        ),
        functionalities,
    )
    connection.execute(
        text("UPDATE auth_functionality SET is_active = false WHERE NOT (code = ANY(:codes))"),
        {"codes": [item["code"] for item in functionalities]},
    )
    connection.execute(
        text("UPDATE auth_feature SET is_active = false WHERE NOT (code = ANY(:codes))"),
        {"codes": [item["code"] for item in features]},
    )
    connection.execute(
        text(
            "INSERT INTO role_permission (role_code, functionality_code, level)"
            " VALUES (:role, :code, :level) ON CONFLICT DO NOTHING"
        ),
        [
            {"role": role, "code": code, "level": int(level)}
            for role, grants in ROLE_DEFAULTS.items()
            for code, level in grants.items()
        ],
    )
    # Carried grants: a role that holds `held` at `at_least` keeps what it could do when
    # `code` took that part over. Only a role with no level for `code` at all gets it, so
    # whatever the organization set, a deny included, is kept.
    for code, held, at_least, level in CARRIED_GRANTS:
        connection.execute(
            text(
                "INSERT INTO role_permission (role_code, functionality_code, level)"
                " SELECT rp.role_code, :code, :level FROM role_permission rp"
                " WHERE rp.functionality_code = :held AND rp.level >= :at_least"
                " ON CONFLICT DO NOTHING"
            ),
            {"code": code, "held": held, "at_least": int(at_least), "level": int(level)},
        )


def new_tenant_key(slug: str) -> str:
    """A registry key from a slug: lowercase letters and digits, a letter first, at most 40
    characters, with a random tail so two organizations of the same name never collide."""
    base = "".join(ch for ch in slug.lower() if ch.isascii() and ch.isalnum()) or "org"
    if not base[0].isalpha():
        base = "o" + base
    tail = "".join(random.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(6))
    return f"{base[:30]}{tail}"


async def queue_provisioning(session: AsyncSession, tenant_id: UUID, *, now: datetime) -> None:
    """Ask the worker to create the tenant's database. Written in the caller's control-plane
    transaction, so a tenant that was rolled back is never provisioned."""
    await session.execute(
        text(
            "INSERT INTO tenant_operation (id, tenant_id, kind, state, created_at)"
            " VALUES (:id, :tenant, 'provision', 'queued', :now)"
        ),
        {"id": new_id(), "tenant": tenant_id, "now": now},
    )


def claim_provisioning(control_plane: sessionmaker[Session], *, limit: int = 5) -> list[UUID]:
    """Queued provisioning operations, marked running. Returns their tenant ids."""
    session = control_plane()
    try:
        rows = session.execute(
            text(
                "UPDATE tenant_operation SET state = 'running', started_at = now(),"
                " attempts = attempts + 1 WHERE id IN (SELECT id FROM tenant_operation"
                " WHERE kind = 'provision' AND (state = 'queued' OR (state = 'running'"
                " AND started_at < now() - interval '15 minutes')) ORDER BY created_at"
                " LIMIT :limit FOR UPDATE SKIP LOCKED) RETURNING tenant_id"
            ),
            {"limit": limit},
        ).all()
        session.commit()
    finally:
        session.close()
    return [row.tenant_id for row in rows]


def finish_provisioning(
    control_plane: sessionmaker[Session], tenant_id: UUID, *, error: str = ""
) -> None:
    """Record the outcome. A failure is queued again up to three attempts."""
    session = control_plane()
    try:
        session.execute(
            text(
                "UPDATE tenant_operation SET finished_at = now(), error = :error, state = CASE"
                " WHEN :error = '' THEN 'succeeded' WHEN attempts < 3 THEN 'queued'"
                " ELSE 'failed' END WHERE tenant_id = :tenant AND kind = 'provision'"
                " AND state = 'running'"
            ),
            {"tenant": tenant_id, "error": error[:2000]},
        )
        session.commit()
    finally:
        session.close()
