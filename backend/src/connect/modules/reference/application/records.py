"""Setup records: which lists exist, and one client's rows in them.

Modules describe their lists with `RecordListDef`; the host adds them to a
`RecordRegistry` when the process starts, so this module imports none of them.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Protocol
from uuid import UUID

from connect.modules.reference.domain.records import (
    MAX_RECORDS,
    RecordListDef,
    SetupRecord,
    check_unique,
    clean_values,
)
from connect.platform.common.errors import NotFoundError, PermissionDeniedError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow


class RecordStore(Protocol):
    async def rows(self, tenant_id: UUID, owner: str, key: str) -> list[SetupRecord]:
        """Every row of one list, oldest first."""
        ...

    async def add(self, tenant_id: UUID, record: SetupRecord) -> None: ...

    async def save(self, tenant_id: UUID, record: SetupRecord) -> None: ...

    async def remove(self, tenant_id: UUID, record_id: UUID) -> None: ...


class RecordRegistry:
    def __init__(self, definitions: Iterable[RecordListDef] = ()) -> None:
        self._lists: dict[tuple[str, str], RecordListDef] = {}
        for item in definitions:
            if not item.owner or not item.key or not item.fields:
                raise ValueError("a record list needs an owner, a key and fields")
            if (item.owner, item.key) in self._lists:
                raise ValueError(f"the record list {item.owner}/{item.key} is added twice")
            names = [f.name for f in item.fields]
            if len(set(names)) != len(names):
                raise ValueError(f"the record list {item.owner}/{item.key} repeats a field")
            if item.unique and item.unique not in names:
                raise ValueError(f"the record list {item.owner}/{item.key} has no {item.unique}")
            self._lists[(item.owner, item.key)] = item

    def get(self, owner: str, key: str) -> RecordListDef:
        item = self._lists.get((owner, key))
        if item is None:
            raise NotFoundError("there is no such list of records")
        return item

    def all(self, owner: str | None = None) -> tuple[RecordListDef, ...]:
        return tuple(item for item in self._lists.values() if owner in (None, item.owner))


class SetupRecords:
    def __init__(self, store: RecordStore, registry: RecordRegistry) -> None:
        self._store = store
        self._registry = registry

    def definition(self, owner: str, key: str) -> RecordListDef:
        return self._registry.get(owner, key)

    def definitions(self, owner: str | None = None) -> tuple[RecordListDef, ...]:
        return self._registry.all(owner)

    async def rows(
        self,
        tenant_id: UUID,
        owner: str,
        key: str,
        *,
        include_inactive: bool = True,
        mine: UUID | None = None,
    ) -> list[SetupRecord]:
        """One list's rows. A personal list is read only through `mine`, the person's own."""
        self._checked(owner, key, mine)
        found = await self._store.rows(tenant_id, owner, key)
        return [
            row
            for row in found
            if (include_inactive or row.active) and (mine is None or row.created_by == mine)
        ]

    async def add(
        self,
        tenant_id: UUID,
        owner: str,
        key: str,
        values: Mapping[str, object],
        *,
        active: bool = True,
        by: UUID | None = None,
        mine: bool = False,
    ) -> SetupRecord:
        definition = self._checked(owner, key, by if mine else None)
        cleaned = clean_values(definition, values)
        others = await self._store.rows(tenant_id, owner, key)
        if mine:
            others = [row for row in others if row.created_by == by]
        if len(others) >= MAX_RECORDS:
            raise ValidationError(f"{definition.label} holds at most {MAX_RECORDS} rows")
        check_unique(definition, cleaned, others)
        now = utcnow()
        record = SetupRecord(
            id=new_id(),
            owner=owner,
            key=key,
            active=active,
            values=cleaned,
            created_at=now,
            updated_at=now,
            created_by=by,
            updated_by=by,
        )
        await self._store.add(tenant_id, record)
        return record

    async def save(
        self,
        tenant_id: UUID,
        owner: str,
        key: str,
        record_id: UUID,
        values: Mapping[str, object],
        *,
        active: bool = True,
        by: UUID | None = None,
        mine: bool = False,
    ) -> SetupRecord:
        definition = self._checked(owner, key, by if mine else None)
        cleaned = clean_values(definition, values)
        rows = await self._store.rows(tenant_id, owner, key)
        current = _find(rows, record_id)
        if mine and current.created_by != by:
            raise NotFoundError("there is no such row in the list")
        check_unique(definition, cleaned, [row for row in rows if row.id != record_id])
        record = replace(current, values=cleaned, active=active, updated_at=utcnow(), updated_by=by)
        await self._store.save(tenant_id, record)
        return record

    async def remove(self, tenant_id: UUID, owner: str, key: str, record_id: UUID) -> None:
        self._checked(owner, key, None)
        _find(await self._store.rows(tenant_id, owner, key), record_id)
        await self._store.remove(tenant_id, record_id)

    def _checked(self, owner: str, key: str, mine: UUID | None) -> RecordListDef:
        definition = self._registry.get(owner, key)
        if definition.personal and mine is None:
            raise PermissionDeniedError("each person keeps their own rows in this list")
        if not definition.personal and mine is not None:
            raise NotFoundError("there is no such list of records")
        return definition


def _find(rows: Sequence[SetupRecord], record_id: UUID) -> SetupRecord:
    for row in rows:
        if row.id == record_id:
            return row
    raise NotFoundError("there is no such row in the list")
