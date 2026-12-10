"""The lists of values over HTTP: every list with this client's values, and changing one.

Any member of the organization may look. Changing a list needs `reference.lists.change`.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, Field

from connect.modules.reference.api.dependencies import get_reference_lists
from connect.modules.reference.api.permissions import CHANGE_LISTS
from connect.modules.reference.application.lists import CurrentList, ReferenceLists
from connect.modules.reference.domain.lists import MAX_CODE, MAX_LABEL, MAX_OPTIONS, Option

router = APIRouter(prefix="/tenants/{tenant_id}/reference", tags=["reference"])

Lists = Annotated[ReferenceLists, Depends(get_reference_lists)]


class ReferenceOption(BaseModel):
    code: str = Field(max_length=MAX_CODE)
    label: str = Field(max_length=MAX_LABEL)
    active: bool = True


class ReferenceList(BaseModel):
    owner: str
    key: str
    label: str
    group: str
    editable: bool
    origin: str
    note: str
    changed: bool
    options: list[ReferenceOption]

    @classmethod
    def of(cls, current: CurrentList) -> ReferenceList:
        item = current.definition
        return cls(
            owner=item.owner,
            key=item.key,
            label=item.label,
            group=item.group,
            editable=item.editable,
            origin=item.origin,
            note=item.note,
            changed=current.changed,
            options=[
                ReferenceOption(code=o.code, label=o.label, active=o.active) for o in item.options
            ],
        )


class ReferenceListsResponse(BaseModel):
    lists: list[ReferenceList]


class ReferenceViewResponse(BaseModel):
    name: str
    groups: list[str]
    """The lists' groups, in the order the view first shows each."""
    lists: list[ReferenceList]
    """In the view's order."""


class ReferenceListBody(BaseModel):
    options: list[ReferenceOption] = Field(max_length=MAX_OPTIONS)


@router.get("/lists")
async def get_reference_lists_all(
    tenant_id: UUID, lists: Lists, owner: Annotated[str | None, Query(max_length=40)] = None
) -> ReferenceListsResponse:
    found = await lists.lists(tenant_id, owner)
    return ReferenceListsResponse(lists=[ReferenceList.of(item) for item in found])


@router.get("/views/{name}")
async def get_reference_view(
    tenant_id: UUID, name: Annotated[str, Path(max_length=40)], lists: Lists
) -> ReferenceViewResponse:
    """A named set of several owners' lists, in the order and groups one screen shows them,
    such as `intake` for Intake's Lists tab. Each list is changed by its own owner and key."""
    found = await lists.view(tenant_id, name)
    return ReferenceViewResponse(
        name=name,
        groups=list(dict.fromkeys(item.definition.group for item in found)),
        lists=[ReferenceList.of(item) for item in found],
    )


@router.get("/lists/{owner}/{key}")
async def get_reference_list(tenant_id: UUID, owner: str, key: str, lists: Lists) -> ReferenceList:
    return ReferenceList.of(await lists.one(tenant_id, owner, key))


@router.put("/lists/{owner}/{key}", **CHANGE_LISTS)
async def save_reference_list(
    tenant_id: UUID, owner: str, key: str, body: ReferenceListBody, lists: Lists
) -> ReferenceList:
    options = [Option(o.code, o.label, o.active) for o in body.options]
    return ReferenceList.of(await lists.save(tenant_id, owner, key, options))


@router.delete("/lists/{owner}/{key}", **CHANGE_LISTS)
async def reset_reference_list(
    tenant_id: UUID, owner: str, key: str, lists: Lists
) -> ReferenceList:
    return ReferenceList.of(await lists.reset(tenant_id, owner, key))
