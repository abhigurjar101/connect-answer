"""Resolving a tenant to its database (blueprint 16 §2, §6; 17 §1).

The control plane's registry row says where a tenant's database is and whether it may serve.
Lookups are cached in the process: a found tenant for 30 seconds, a missing one for 60. If
the control plane cannot be reached, a tenant found earlier keeps being served for up to 15
minutes; a tenant never seen gets 503. Readiness never calls this for a tenant.

Passwords never pass through the control plane: the registry holds a secret reference and
the secret store holds the value.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from connect.platform.common.errors import (
    TenantStateError,
    control_plane_unavailable,
    tenant_not_found,
    tenant_provisioning,
    tenant_suspended,
    tenant_unavailable,
)
from connect.platform.persistence.tenant_engines import TenantDatabase
from connect.platform.secrets.store import SecretStore
from connect.platform.tenancy.context import apply_session_context

TenantStatus = Literal[
    "provisioning", "provision_failed", "active", "suspended", "retired", "purged"
]
DatabaseRole = Literal["app", "worker", "migrate", "ro"]


@dataclass(frozen=True, slots=True)
class TenantRecord:
    id: UUID
    key: str
    status: TenantStatus
    database_name: str
    database_reference: str
    credential_generation: int
    schema_version: str
    # Secret names holding the cluster's addresses (pooled for the API, direct for jobs).
    pooled_endpoint_ref: str
    direct_endpoint_ref: str
    # Who it is, for sign-in (D33): the code people type, the name shown before the password,
    # and the product state (onboarding, active, suspended...).
    code: str = ""
    name: str = ""
    slug: str = ""
    lifecycle_status: str = ""


def credential_name(database_reference: str, role: DatabaseRole) -> str:
    return f"{database_reference}/{role}"


def check_serving(record: TenantRecord) -> None:
    """Raise the state's error unless the tenant may serve requests (16 §2)."""
    if record.status == "active":
        return
    if record.status == "provisioning":
        raise tenant_provisioning()
    if record.status == "provision_failed":
        raise tenant_unavailable()
    if record.status == "suspended":
        raise tenant_suspended()
    raise tenant_not_found()


_SELECT = """
SELECT t.id, t.key, t.status, coalesce(t.database_name, '') AS database_name,
       coalesce(t.database_reference, '') AS database_reference, t.credential_generation,
       coalesce(t.schema_version, '') AS schema_version,
       coalesce(c.pgbouncer_txn_endpoint_ref, '') AS pooled_ref,
       coalesce(c.postgres_endpoint_ref, '') AS direct_ref,
       t.code, t.name, t.slug, t.lifecycle_status
FROM tenants t LEFT JOIN tenant_cluster c ON c.id = t.cluster_id
"""


@dataclass
class _Cached:
    record: TenantRecord | None
    fetched_at: float


class TenantRegistry:
    def __init__(
        self,
        control_plane: async_sessionmaker[AsyncSession],
        secrets: SecretStore,
        *,
        ttl: float = 30.0,
        negative_ttl: float = 60.0,
        stale_max: float = 900.0,
        max_entries: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._control_plane = control_plane
        self._secrets = secrets
        self._ttl = ttl
        self._negative_ttl = negative_ttl
        self._stale_max = stale_max
        self._max = max_entries
        self._clock = clock
        self._cache: OrderedDict[str, _Cached] = OrderedDict()
        # Secret values, kept 10 minutes (blueprint 16 §6) so a request never waits on the
        # vault; a rotation clears them.
        self._secret_ttl = 600.0
        self._secret_values: dict[str, tuple[str, float]] = {}

    # Lookups

    async def by_id(self, tenant_id: UUID) -> TenantRecord:
        return await self._lookup(f"id:{tenant_id}", "t.id = :value", str(tenant_id))

    async def by_key(self, key: str) -> TenantRecord:
        return await self._lookup(f"key:{key}", "t.key = :value", key)

    async def by_code(self, code: str) -> TenantRecord:
        """The organization people name at sign-in (D33). Raises `TenantNotFoundError`."""
        cleaned = code.strip().upper()
        return await self._lookup(f"code:{cleaned}", "t.code = :value", cleaned)

    async def _lookup(self, cache_key: str, where: str, value: str) -> TenantRecord:
        now = self._clock()
        cached = self._cache.get(cache_key)
        if cached is not None:
            age = now - cached.fetched_at
            fresh = self._ttl if cached.record is not None else self._negative_ttl
            if age <= fresh:
                return self._found(cached.record)
        try:
            record = await self._fetch(where, value)
        except (OperationalError, DBAPIError, OSError) as exc:
            # Fail closed, except for a tenant we saw recently (16 §6).
            stale_ok = cached is not None and now - cached.fetched_at <= self._stale_max
            if cached is not None and cached.record is not None and stale_ok:
                return cached.record
            raise control_plane_unavailable() from exc
        self._cache[cache_key] = _Cached(record, now)
        self._cache.move_to_end(cache_key)
        while len(self._cache) > self._max:
            self._cache.popitem(last=False)
        return self._found(record)

    @staticmethod
    def _found(record: TenantRecord | None) -> TenantRecord:
        if record is None:
            raise tenant_not_found()
        return record

    async def _fetch(self, where: str, value: str) -> TenantRecord | None:
        async with self._control_plane() as session:
            # The registry is read on behalf of the platform, not of a person.
            await apply_session_context(
                session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
            )
            found = await session.execute(text(f"{_SELECT} WHERE {where}"), {"value": value})
            row = found.one_or_none()
            await session.rollback()
        if row is None:
            return None
        return TenantRecord(
            id=row.id,
            key=row.key,
            status=row.status,
            database_name=row.database_name,
            database_reference=row.database_reference,
            credential_generation=row.credential_generation,
            schema_version=row.schema_version,
            pooled_endpoint_ref=row.pooled_ref,
            direct_endpoint_ref=row.direct_ref,
            code=row.code,
            name=row.name,
            slug=row.slug,
            lifecycle_status=row.lifecycle_status,
        )

    def invalidate(self, tenant_id: UUID | None = None, key: str | None = None) -> None:
        if tenant_id is not None:
            self._cache.pop(f"id:{tenant_id}", None)
            # Also its entries cached by key and by code.
            for name in [
                n for n, c in self._cache.items() if c.record and c.record.id == tenant_id
            ]:
                self._cache.pop(name, None)
        if key is not None:
            self._cache.pop(f"key:{key}", None)
        # A credential rotation goes through here too: forget cached secret values.
        self._secret_values.clear()

    def clear(self) -> None:
        self._cache.clear()
        self._secret_values.clear()

    async def _secret(self, name: str) -> str:
        now = self._clock()
        cached = self._secret_values.get(name)
        if cached is not None and now - cached[1] <= self._secret_ttl:
            return cached[0]
        # The vault's client is synchronous; never let it block the event loop.
        value = await asyncio.to_thread(self._secrets.get, name)
        self._secret_values[name] = (value, now)
        return value

    # Connecting

    async def database(
        self, record: TenantRecord, *, role: DatabaseRole = "app", direct: bool = False
    ) -> TenantDatabase:
        """Where and as whom to connect. Raises `TenantStateError` 503 when the tenant has
        no database yet or its credentials are missing."""
        if not record.database_name or not record.database_reference:
            raise tenant_provisioning()
        endpoint_ref = record.direct_endpoint_ref if direct else record.pooled_endpoint_ref
        try:
            base = await self._secret(endpoint_ref)
            credentials = json.loads(
                await self._secret(credential_name(record.database_reference, role))
            )
        except (LookupError, ValueError) as exc:
            raise tenant_unavailable() from exc
        url = make_url(base).set(
            username=str(credentials["user"]),
            password=str(credentials["password"]),
            database=record.database_name,
        )
        return TenantDatabase(
            tenant_key=f"{record.key}:{role}:{'direct' if direct else 'pooled'}",
            url=url.render_as_string(hide_password=False),
            credential_generation=record.credential_generation,
        )


def is_tenant_state_error(error: BaseException) -> bool:
    return isinstance(error, TenantStateError)
