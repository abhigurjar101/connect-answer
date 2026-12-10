"""Setup record lists over HTTP: which lists exist, one list's rows, and changing a row.

Any member of the organization may look. Changing a row needs `reference.lists.change`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Response
from pydantic import BaseModel, Field

from connect.modules.reference.api.dependencies import get_setup_records
from connect.modules.reference.api.permissions import CHANGE_LISTS
from connect.modules.reference.application.records import SetupRecords
from connect.modules.reference.domain.records import RecordListDef, SetupRecord
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal

router = APIRouter(prefix="/tenants/{tenant_id}/reference/records", tags=["reference"])

Records = Annotated[SetupRecords, Depends(get_setup_records)]
Owner = Annotated[str, Path(max_length=40)]
Key = Annotated[str, Path(max_length=60)]


class SetupFieldModel(BaseModel):
    name: str
    label: str
    kind: str
    required: bool
    max_length: int
    choices: list[str]
    minimum: float | None
    maximum: float | None


class SetupListModel(BaseModel):
    owner: str
    key: str
    label: str
    unique: str
    personal: bool
    fields: list[SetupFieldModel]

    @classmethod
    def of(cls, item: RecordListDef) -> SetupListModel:
        return cls(
            owner=item.owner,
            key=item.key,
            label=item.label,
            unique=item.unique,
            personal=item.personal,
            fields=[
                SetupFieldModel(
                    name=f.name,
                    label=f.label,
                    kind=f.kind,
                    required=f.required,
                    max_length=f.max_length,
                    choices=list(f.choices),
                    minimum=f.minimum,
                    maximum=f.maximum,
                )
                for f in item.fields
            ],
        )


class SetupRecordModel(BaseModel):
    id: UUID
    active: bool
    values: dict[str, Any]
    created_at: datetime
    created_by: UUID | None
    updated_at: datetime
    updated_by: UUID | None

    @classmethod
    def of(cls, record: SetupRecord) -> SetupRecordModel:
        return cls(
            id=record.id,
            active=record.active,
            values=dict(record.values),
            created_at=record.created_at,
            created_by=record.created_by,
            updated_at=record.updated_at,
            updated_by=record.updated_by,
        )


class SetupListsResponse(BaseModel):
    lists: list[SetupListModel]


class SetupRecordsResponse(BaseModel):
    list: SetupListModel
    records: list[SetupRecordModel]


class SetupRecordBody(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict[str, Any])
    active: bool = True


@router.get("")
async def list_setup_lists(
    records: Records, owner: Annotated[str | None, Query(max_length=40)] = None
) -> SetupListsResponse:
    return SetupListsResponse(lists=[SetupListModel.of(i) for i in records.definitions(owner)])


@router.get("/{owner}/{key}/mine")
async def list_my_setup_records(
    tenant_id: UUID,
    owner: Owner,
    key: Key,
    records: Records,
    principal: Annotated[Principal, Depends(get_principal)],
) -> SetupRecordsResponse:
    """A personal list (a profile, tickets sent): the signed-in person's own rows only."""
    definition = records.definition(owner, key)
    rows = await records.rows(tenant_id, owner, key, mine=principal.user_id)
    return SetupRecordsResponse(
        list=SetupListModel.of(definition), records=[SetupRecordModel.of(r) for r in rows]
    )


@router.post("/{owner}/{key}/mine", status_code=201)
async def add_my_setup_record(
    tenant_id: UUID,
    owner: Owner,
    key: Key,
    body: SetupRecordBody,
    records: Records,
    principal: Annotated[Principal, Depends(get_principal)],
) -> SetupRecordModel:
    made = await records.add(
        tenant_id, owner, key, body.values, active=body.active, by=principal.user_id, mine=True
    )
    return SetupRecordModel.of(made)


@router.put("/{owner}/{key}/mine/{record_id}")
async def save_my_setup_record(
    tenant_id: UUID,
    owner: Owner,
    key: Key,
    record_id: UUID,
    body: SetupRecordBody,
    records: Records,
    principal: Annotated[Principal, Depends(get_principal)],
) -> SetupRecordModel:
    saved = await records.save(
        tenant_id,
        owner,
        key,
        record_id,
        body.values,
        active=body.active,
        by=principal.user_id,
        mine=True,
    )
    return SetupRecordModel.of(saved)


@router.get("/{owner}/{key}")
async def list_setup_records(
    tenant_id: UUID, owner: Owner, key: Key, records: Records, include_inactive: bool = True
) -> SetupRecordsResponse:
    definition = records.definition(owner, key)
    rows = await records.rows(tenant_id, owner, key, include_inactive=include_inactive)
    return SetupRecordsResponse(
        list=SetupListModel.of(definition), records=[SetupRecordModel.of(r) for r in rows]
    )


@router.post("/{owner}/{key}", status_code=201, **CHANGE_LISTS)
async def add_setup_record(
    tenant_id: UUID,
    owner: Owner,
    key: Key,
    body: SetupRecordBody,
    records: Records,
    principal: Annotated[Principal, Depends(get_principal)],
) -> SetupRecordModel:
    made = await records.add(
        tenant_id, owner, key, body.values, active=body.active, by=principal.user_id
    )
    return SetupRecordModel.of(made)


@router.put("/{owner}/{key}/{record_id}", **CHANGE_LISTS)
async def save_setup_record(
    tenant_id: UUID,
    owner: Owner,
    key: Key,
    record_id: UUID,
    body: SetupRecordBody,
    records: Records,
    principal: Annotated[Principal, Depends(get_principal)],
) -> SetupRecordModel:
    saved = await records.save(
        tenant_id, owner, key, record_id, body.values, active=body.active, by=principal.user_id
    )
    return SetupRecordModel.of(saved)


@router.delete("/{owner}/{key}/{record_id}", status_code=204, **CHANGE_LISTS)
async def remove_setup_record(
    tenant_id: UUID, owner: Owner, key: Key, record_id: UUID, records: Records
) -> Response:
    await records.remove(tenant_id, owner, key, record_id)
    return Response(status_code=204)
