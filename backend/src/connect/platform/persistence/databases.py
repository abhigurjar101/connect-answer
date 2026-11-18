"""The three databases one process talks to (ADR-002).

- the control plane: one shared database for the tenant registry and, until identity moves
  into tenant databases, people, memberships and billing;
- the platform database: one shared database for jobs, work items, platform events, the
  public website's leads and staff alerts;
- one database per tenant, reached through `TenantEngineCache`.

`Databases` is built once per process in the host's startup and closed at shutdown.
"""

from __future__ import annotations

from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from connect.platform.config.settings import Settings
from connect.platform.messaging.models import OutboxRow
from connect.platform.messaging.work_items import announce
from connect.platform.persistence.tenant_engines import TenantEngineCache
from connect.platform.secrets.store import LocalSecretStore, SecretStore
from connect.platform.tenancy.registry import (
    DatabaseRole,
    TenantRecord,
    TenantRegistry,
    check_serving,
)


def _engine(url: str) -> Engine:
    return create_engine(url, pool_pre_ping=True, connect_args={"options": "-c timezone=utc"})


_vault_factory: Callable[[Settings], SecretStore] | None = None


def register_vault_store(factory: Callable[[Settings], SecretStore]) -> None:
    """Hosts register the Key Vault adapter (integrations), which the platform cannot import."""
    global _vault_factory
    _vault_factory = factory


def build_secret_store(settings: Settings) -> SecretStore:
    if settings.secret_store == "local":
        return LocalSecretStore(settings.local_secret_store_path)
    if _vault_factory is None:
        raise RuntimeError("no Key Vault secret store is registered; import connect.hosts")
    return _vault_factory(settings)


@dataclass
class Databases:
    control_plane_engine: Engine
    platform_engine: Engine
    control_plane: sessionmaker[Session]
    platform: sessionmaker[Session]
    registry: TenantRegistry
    tenant_engines: TenantEngineCache
    secrets: SecretStore

    @classmethod
    def build(cls, settings: Settings, *, secrets: SecretStore | None = None) -> Databases:
        store = secrets or build_secret_store(settings)
        control_engine = _engine(settings.control_plane_database_url)
        platform_engine = _engine(settings.platform_database_url)
        control = sessionmaker(bind=control_engine, expire_on_commit=False)
        platform = sessionmaker(bind=platform_engine, expire_on_commit=False)
        return cls(
            control_plane_engine=control_engine,
            platform_engine=platform_engine,
            control_plane=control,
            platform=platform,
            registry=TenantRegistry(control, store),
            tenant_engines=TenantEngineCache(
                max_engines=settings.tenant_engine_cache_size,
                idle_seconds=settings.tenant_engine_idle_seconds,
            ),
            secrets=store,
        )

    def serving(self, tenant_id: UUID) -> TenantRecord:
        """The tenant's registry record, or the error its state calls for."""
        record = self.registry.by_id(tenant_id)
        check_serving(record)
        return record

    @contextmanager
    def tenant(
        self,
        tenant_id: UUID,
        *,
        role: DatabaseRole = "app",
        direct: bool = False,
        require_serving: bool = True,
    ) -> Generator[Session, None, None]:
        """A session on one tenant's database. The caller commits."""
        record = self.serving(tenant_id) if require_serving else self.registry.by_id(tenant_id)
        database = self.registry.database(record, role=role, direct=direct)
        with self.tenant_engines.session(database) as session:
            self._announce_outbox(session, tenant_id)
            yield session

    def _announce_outbox(self, session: Session, tenant_id: UUID) -> None:
        """When this session commits outbox rows, tell the worker the tenant has work."""
        state = {"queued": False}

        def after_flush(flushed: Session, _context: object) -> None:
            if any(isinstance(item, OutboxRow) for item in flushed.new):
                state["queued"] = True

        def after_commit(_committed: Session) -> None:
            if state["queued"]:
                state["queued"] = False
                announce(self.platform, tenant_id)

        event.listen(session, "after_flush", after_flush)
        event.listen(session, "after_commit", after_commit)

    def close(self) -> None:
        self.tenant_engines.dispose_all()
        self.control_plane_engine.dispose()
        self.platform_engine.dispose()


_current: Databases | None = None


def get_databases(settings: Settings) -> Databases:
    """The process's databases. Hosts build them at startup; this builds them on first use
    for scripts and tests."""
    global _current
    if _current is None:
        _current = Databases.build(settings)
    return _current


def set_databases(databases: Databases | None) -> None:
    global _current
    if _current is not None and _current is not databases:
        _current.close()
    _current = databases
