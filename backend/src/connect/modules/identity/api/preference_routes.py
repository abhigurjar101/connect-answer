"""The signed-in person's own preferences, and their organization's defaults.

    GET /me/preferences                 every known preference: chosen, default, effective
    PUT /me/preferences                 the person's own choices (`null` clears one)
    PUT /me/preferences/organization    the organization's defaults (owner or admin)

The first key is `ui`: `new` or `classic`, the look of the workspace.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text

from connect.modules.identity.api.dependencies import organization_session
from connect.modules.identity.application.preferences import MANAGERS, Preferences
from connect.modules.identity.domain.preferences import Preference
from connect.modules.identity.infrastructure.preference_store import SqlPreferenceStore
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, UnauthorizedError
from connect.platform.config.settings import Settings

router = APIRouter(prefix="/me/preferences", tags=["auth"])


@dataclass(frozen=True, slots=True)
class PreferenceCaller:
    user_id: UUID
    role: str | None
    preferences: Preferences


async def get_preference_caller(
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[PreferenceCaller]:
    if principal.kind != "client":
        raise PermissionDeniedError("this is for people signed in to an organization")
    if len(principal.tenant_ids) != 1:
        raise UnauthorizedError("sign-in required")
    tenant_id = next(iter(principal.tenant_ids))
    async with organization_session(settings, tenant_id) as session:
        role = await session.scalar(
            text("SELECT role FROM user_role WHERE user_id = :user"), {"user": principal.user_id}
        )
        if role is None:
            raise UnauthorizedError("sign-in required")
        yield PreferenceCaller(
            user_id=principal.user_id,
            role=str(role),
            preferences=Preferences(store=SqlPreferenceStore(session)),
        )


CallerDep = Annotated[PreferenceCaller, Depends(get_preference_caller)]

UiValue = Literal["new", "classic"]


class PreferenceModel(BaseModel):
    key: str
    # The person's own choice; null follows the organization.
    chosen: str | None
    # The organization's default; null follows the platform.
    organization_default: str | None
    effective: str

    @classmethod
    def of(cls, item: Preference) -> PreferenceModel:
        return cls(
            key=item.key,
            chosen=item.chosen,
            organization_default=item.organization_default,
            effective=item.effective,
        )


class PreferencesResponse(BaseModel):
    preferences: list[PreferenceModel]
    # The person may set the organization's defaults (owner or admin).
    can_set_defaults: bool


class PreferencesBody(BaseModel):
    """Only the keys sent change; `null` clears one."""

    ui: UiValue | None = None


def _changes(body: PreferencesBody) -> dict[str, str | None]:
    return {key: getattr(body, key) for key in body.model_fields_set}


def _response(caller: PreferenceCaller, found: list[Preference]) -> PreferencesResponse:
    return PreferencesResponse(
        preferences=[PreferenceModel.of(item) for item in found],
        can_set_defaults=caller.role in MANAGERS,
    )


@router.get("")
async def get_preferences(caller: CallerDep) -> PreferencesResponse:
    return _response(caller, await caller.preferences.read(caller.user_id))


@router.put("")
async def save_preferences(body: PreferencesBody, caller: CallerDep) -> PreferencesResponse:
    found = await caller.preferences.choose(caller.user_id, _changes(body))
    return _response(caller, found)


@router.put("/organization")
async def save_organization_defaults(
    body: PreferencesBody, caller: CallerDep
) -> PreferencesResponse:
    found = await caller.preferences.set_defaults(caller.user_id, caller.role, _changes(body))
    return _response(caller, found)
