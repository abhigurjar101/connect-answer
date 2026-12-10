"""The phone app's version check (public) and its rule for staff (`/admin/app-versions`).

Seeing the rule needs `tenants.read`; changing it needs `apps.manage` and a reason, kept
in the staff audit log.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.platform.auth.dependencies import get_request_settings
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.mobile.versions import (
    AppPlatform,
    AppVersionRule,
    SqlAppVersions,
    UpdateNeed,
    check_rule,
    need,
)
from connect.platform.persistence.databases import get_databases
from connect.platform.staff_ops import StaffOps, get_staff_ops

router = APIRouter(prefix="/admin/app-versions", tags=["app versions"])
public_router = APIRouter(prefix="/public/app-version", tags=["app versions"])

Staff = Annotated[StaffOps, Depends(get_staff_ops)]


class AppVersionRuleModel(BaseModel):
    platform: AppPlatform
    minimum: str
    latest: str
    message: str
    store_url: str
    updated_at: datetime | None
    updated_by: str

    @classmethod
    def of(cls, rule: AppVersionRule) -> AppVersionRuleModel:
        return cls(
            platform=rule.platform,
            minimum=rule.minimum,
            latest=rule.latest,
            message=rule.message,
            store_url=rule.store_url,
            updated_at=rule.updated_at,
            updated_by=rule.updated_by,
        )


class AppVersionRuleBody(BaseModel):
    minimum: str = Field(min_length=1, max_length=14)
    latest: str = Field(min_length=1, max_length=14)
    message: str = Field(default="", max_length=300)
    store_url: str = Field(default="", max_length=500)
    reason: str = Field(min_length=3, max_length=500)


class AppVersionCheckModel(BaseModel):
    update: UpdateNeed
    """`required`: update before going on. `ready`: an update is in the store."""
    latest: str
    message: str
    store_url: str


@public_router.get("")
async def check_app_version(
    platform: AppPlatform,
    version: Annotated[str, Query(min_length=1, max_length=14)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AppVersionCheckModel:
    session = get_databases(settings).platform()
    try:
        rule = await SqlAppVersions(session).rule(platform)
    finally:
        await session.close()
    return AppVersionCheckModel(
        update=need(rule, version),
        latest=rule.latest if rule else "",
        message=rule.message if rule else "",
        store_url=rule.store_url if rule else "",
    )


@router.get("")
async def list_app_version_rules(staff: Staff) -> list[AppVersionRuleModel]:
    staff.require("tenants.read")
    return [AppVersionRuleModel.of(r) for r in await SqlAppVersions(staff.platform).rules()]


@router.put("/{platform}")
async def save_app_version_rule(
    platform: AppPlatform, body: AppVersionRuleBody, staff: Staff
) -> AppVersionRuleModel:
    staff.require("apps.manage")
    now = utcnow()
    rule = check_rule(
        AppVersionRule(
            platform=platform,
            minimum=body.minimum.strip(),
            latest=body.latest.strip(),
            message=" ".join(body.message.split()),
            store_url=body.store_url.strip(),
            updated_at=now,
            updated_by=staff.email,
        )
    )
    await SqlAppVersions(staff.platform).save(rule, by=staff.email, by_id=staff.user_id, now=now)
    await staff.audit.record_action(
        actor_id=staff.user_id,
        actor_email=staff.email,
        action="app_version.changed",
        tenant_id=None,
        subject=f"{platform} {rule.minimum} to {rule.latest}",
        reason=body.reason.strip(),
        now=now,
    )
    return AppVersionRuleModel.of(rule)
