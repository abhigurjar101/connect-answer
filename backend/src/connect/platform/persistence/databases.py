"""The three databases one process talks to (ADR-002), through asyncpg.

- the control plane: one shared database for the tenant registry and, until identity moves
  into tenant databases, people, memberships and billing;
- the platform database: one shared database for jobs, work items, platform events and the
  public website's leads;
- one database per tenant, reached through `TenantEngineCache`.

`Databases` is built once per process (and event loop) in the host's startup and closed at
shutdown. Migrations and the provisioner use their own synchronous engines (Alembic and DDL).
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from connect.platform.cache import NOTES_KEY as CACHE_NOTES
from connect.platform.cache import current_cache
from connect.platform.config.settings import Settings
from connect.platform.messaging.models import OutboxRow
from connect.platform.messaging.work_items import announce
from connect.platform.persistence.change_trail import watch_changes
from connect.platform.persistence.field_keys import (
    SESSION_KEY as FIELD_KEYS,
)
from connect.platform.persistence.field_keys import (
    KeyWrapperSource,
    build_key_wrapper,
)
from connect.platform.persistence.sign_in_directory import NOTES_KEY as DIRECTORY_NOTES
from connect.platform.persistence.sign_in_directory import apply_notes
from connect.platform.persistence.tenant_engines import TenantEngineCache, default_engine
from connect.platform.persistence.urls import async_url
from connect.platform.secrets.store import LocalSecretStore, SecretStore
from connect.platform.tenancy.registry import (
    DatabaseRole,
    TenantRecord,
    TenantRegistry,
    check_serving,
)
from connect.platform.tenancy.scope import working_for


def shared_engine(url: str, *, null_pool: bool = False) -> AsyncEngine:
    target, connect_args = async_url(url)
    if null_pool:
        return create_async_engine(target, poolclass=NullPool, connect_args=connect_args)
    return create_async_engine(target, pool_pre_ping=True, connect_args=connect_args)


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
    control_plane_engine: AsyncEngine
    platform_engine: AsyncEngine
    control_plane: async_sessionmaker[AsyncSession]
    platform: async_sessionmaker[AsyncSession]
    registry: TenantRegistry
    tenant_engines: TenantEngineCache
    secrets: SecretStore
    # Unwraps each organization's field-encryption data keys (D38). Built on first use.
    field_keys: KeyWrapperSource

    @classmethod
    def build(cls, settings: Settings, *, secrets: SecretStore | None = None) -> Databases:
        store = secrets or build_secret_store(settings)
        null_pool = settings.database_null_pool
        control_engine = shared_engine(settings.control_plane_database_url, null_pool=null_pool)
        platform_engine = shared_engine(settings.platform_database_url, null_pool=null_pool)
        control = async_sessionmaker(bind=control_engine, expire_on_commit=False)
        platform = async_sessionmaker(bind=platform_engine, expire_on_commit=False)
        return cls(
            control_plane_engine=control_engine,
            platform_engine=platform_engine,
            control_plane=control,
            platform=platform,
            registry=TenantRegistry(control, store),
            tenant_engines=TenantEngineCache(
                max_engines=settings.tenant_engine_cache_size,
                idle_seconds=settings.tenant_engine_idle_seconds,
                factory=(lambda url: default_engine(url, null_pool=True))
                if null_pool
                else default_engine,
            ),
            secrets=store,
            field_keys=KeyWrapperSource(lambda: build_key_wrapper(settings, store)),
        )

    async def serving(self, tenant_id: UUID) -> TenantRecord:
        """The tenant's registry record, or the error its state calls for."""
        record = await self.registry.by_id(tenant_id)
        check_serving(record)
        return record

    @asynccontextmanager
    async def tenant(
        self,
        tenant_id: UUID,
        *,
        role: DatabaseRole = "app",
        direct: bool = False,
        require_serving: bool = True,
    ) -> AsyncGenerator[AsyncSession]:
        """A session on one tenant's database. The caller commits."""
        if require_serving:
            record = await self.serving(tenant_id)
        else:
            record = await self.registry.by_id(tenant_id)
        database = await self.registry.database(record, role=role, direct=direct)
        async with self.tenant_engines.session(database) as session:
            session.info[FIELD_KEYS] = self.field_keys
            session.info[DIRECTORY_NOTES] = []
            session.info[CACHE_NOTES] = []
            committed = _watch_outbox(session)
            # Who changed which field of which record (final parity), without values.
            watch_changes(session)
            try:
                # Whose work this is, for what is counted per organization (AI usage).
                with working_for(tenant_id):
                    yield session
            finally:
                if committed["cache"]:
                    # Cached data this session changed (D44). First, so a failure below
                    # cannot skip it; it never raises into the request.
                    await _apply_cache_notes(tenant_id, committed["cache"])
                if committed["outbox"]:
                    # Tell the worker this tenant has outbox work (blueprint 08 §6).
                    await announce(self.platform, tenant_id)
                if committed["directory"]:
                    # Accounts and passkeys this session added or removed (D41).
                    await apply_notes(self.control_plane, tenant_id, committed["directory"])

    async def close(self) -> None:
        await self.tenant_engines.dispose_all()
        await self.control_plane_engine.dispose()
        await self.platform_engine.dispose()


async def _apply_cache_notes(tenant_id: UUID, notes: list[Any]) -> None:
    try:
        await current_cache().for_tenant(tenant_id).apply(notes)
    except Exception:
        # A stale entry lasts at most its family's TTL; a lost request would be worse.
        log.warning("cache.apply_failed", tenant_key=tenant_id.hex)


def _watch_outbox(session: AsyncSession) -> dict[str, Any]:
    """Notes when this session commits outbox rows, and which sign-in directory and cache
    notes it committed; no I/O happens inside the hooks."""
    state: dict[str, Any] = {"queued": False, "outbox": False, "directory": [], "cache": []}

    def after_flush(flushed: Session, _context: object) -> None:
        if any(isinstance(item, OutboxRow) for item in flushed.new):
            state["queued"] = True

    def after_commit(_committed: Session) -> None:
        if state["queued"]:
            state["queued"] = False
            state["outbox"] = True
        notes = session.info.get(DIRECTORY_NOTES)
        if isinstance(notes, list) and notes:
            state["directory"].extend(notes)
            notes.clear()
        changed = session.info.get(CACHE_NOTES)
        if isinstance(changed, list) and changed:
            state["cache"].extend(changed)
            changed.clear()

    def after_rollback(_rolled_back: Session) -> None:
        for key in (DIRECTORY_NOTES, CACHE_NOTES):
            notes = session.info.get(key)
            if isinstance(notes, list):
                notes.clear()

    event.listen(session.sync_session, "after_flush", after_flush)
    event.listen(session.sync_session, "after_commit", after_commit)
    event.listen(session.sync_session, "after_rollback", after_rollback)
    return state


log = structlog.get_logger()
_current: Databases | None = None


def get_databases(settings: Settings) -> Databases:
    """The process's databases. Hosts build them at startup; this builds them on first use
    for scripts and tests."""
    global _current
    if _current is None:
        _current = Databases.build(settings)
    return _current


async def set_databases(databases: Databases | None) -> None:
    global _current
    if _current is not None and _current is not databases:
        await _current.close()
    _current = databases


def forget_databases() -> None:
    """Drop the process's databases without closing them: for tests and scripts whose
    event loop has already ended (their engines go with it)."""
    global _current
    _current = None
