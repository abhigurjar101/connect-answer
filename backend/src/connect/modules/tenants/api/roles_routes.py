"""The organization's roles: the three built in and its own, made by copying a role and
changing its permissions. Owners and administrators only (the use cases check it too)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.tenants.api.setup_dependencies import SetupHandlers, get_setup_handlers
from connect.modules.tenants.application.custom_roles import RoleAccess, RoleSummary
from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import ORGANIZATION_PEOPLE, Level

router = APIRouter(prefix="/tenants/{tenant_id}/roles", tags=["tenant setup"])

SEE = needs(ORGANIZATION_PEOPLE, Level.READ, staff=True)
CHANGE = needs(ORGANIZATION_PEOPLE, Level.WRITE, staff=True)

Handlers = Annotated[SetupHandlers, Depends(get_setup_handlers)]
LevelName = Literal["deny", "read", "write"]


def _level(level: Level) -> LevelName:
    return cast(LevelName, level.name.lower())


class RoleModel(BaseModel):
    code: str
    name: str
    description: str
    built_in: bool
    based_on: str | None
    holders: int
    """How many people hold the role."""
    updated_at: datetime | None

    @classmethod
    def of(cls, item: RoleSummary) -> RoleModel:
        return cls(
            code=item.record.code,
            name=item.name,
            description=item.description,
            built_in=item.record.is_system,
            based_on=item.record.based_on,
            holders=item.holders,
            updated_at=item.record.updated_at,
        )


class RoleLevelModel(BaseModel):
    code: str
    name: str
    level: LevelName
    fixed: str
    """Why this level cannot be changed, or "" when it can."""


class RoleFeatureModel(BaseModel):
    code: str
    name: str
    functionalities: list[RoleLevelModel]


class RoleAccessModel(BaseModel):
    role: RoleModel
    locked: str
    """Why this role cannot be changed here (a built-in role), or "" when it can."""
    features: list[RoleFeatureModel]

    @classmethod
    def of(cls, access: RoleAccess) -> RoleAccessModel:
        return cls(
            role=RoleModel.of(access.summary),
            locked=access.locked,
            features=[
                RoleFeatureModel(
                    code=feature.code,
                    name=feature.name,
                    functionalities=[
                        RoleLevelModel(
                            code=item.code,
                            name=item.name,
                            level=_level(item.level),
                            fixed=item.fixed,
                        )
                        for item in feature.functionalities
                    ],
                )
                for feature in access.features
            ],
        )


class CopyRoleBody(BaseModel):
    from_role: str = Field(max_length=32)
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=300)


class ChangeRoleBody(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=300)


class RoleLevelBody(BaseModel):
    level: LevelName


@router.get("", **SEE)
async def list_roles(handlers: Handlers) -> list[RoleModel]:
    """The built-in roles, then the organization's own, with how many people hold each."""
    return [RoleModel.of(item) for item in await handlers.roles.list(handlers.actor)]


@router.post("", status_code=201, **CHANGE)
async def copy_role(body: CopyRoleBody, handlers: Handlers) -> RoleAccessModel:
    """A new role with the same permissions as `from_role`, to change from there."""
    return RoleAccessModel.of(
        await handlers.roles.copy(
            handlers.actor, from_role=body.from_role, name=body.name, description=body.description
        )
    )


@router.get("/{code}", **SEE)
async def get_role(code: str, handlers: Handlers) -> RoleAccessModel:
    """Every permission and the role's level for it."""
    return RoleAccessModel.of(await handlers.roles.view(handlers.actor, code))


@router.put("/{code}", **CHANGE)
async def change_role(code: str, body: ChangeRoleBody, handlers: Handlers) -> RoleAccessModel:
    return RoleAccessModel.of(
        await handlers.roles.change(
            handlers.actor, code, name=body.name, description=body.description
        )
    )


@router.put("/{code}/permissions/{functionality}", **CHANGE)
async def set_role_permission(
    code: str, functionality: str, body: RoleLevelBody, handlers: Handlers
) -> RoleAccessModel:
    """Change one permission of a custom role. Everyone holding the role gets it at once."""
    return RoleAccessModel.of(
        await handlers.roles.set_level(
            handlers.actor, code, functionality, Level[body.level.upper()]
        )
    )


@router.delete("/{code}", status_code=204, **CHANGE)
async def delete_role(code: str, handlers: Handlers) -> None:
    """Remove a custom role nobody holds and no open invitation names."""
    await handlers.roles.delete(handlers.actor, code)
