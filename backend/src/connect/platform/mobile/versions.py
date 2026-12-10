"""Which versions of the phone app may still be used.

Per platform (iOS, Android) staff keep the lowest version that still works and the newest
one in the stores. The app asks at start: below the lowest it must update before going on;
below the newest it is told an update is ready. With no rule kept, every version works.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.platform.common.errors import ValidationError

AppPlatform = Literal["ios", "android"]
PLATFORMS: tuple[AppPlatform, ...] = ("ios", "android")
UpdateNeed = Literal["required", "ready", "none"]
_VERSION = re.compile(r"^\d{1,4}(\.\d{1,4}){0,2}$")


def parse_version(version: str) -> tuple[int, int, int]:
    cleaned = version.strip()
    if not _VERSION.match(cleaned):
        raise ValidationError("give a version like 1.4.2")
    parts = [int(part) for part in cleaned.split(".")]
    while len(parts) < 3:
        parts.append(0)
    return parts[0], parts[1], parts[2]


@dataclass(frozen=True, slots=True)
class AppVersionRule:
    platform: AppPlatform
    minimum: str
    latest: str
    message: str = ""
    store_url: str = ""
    updated_at: datetime | None = None
    updated_by: str = ""


def check_rule(rule: AppVersionRule) -> AppVersionRule:
    if parse_version(rule.minimum) > parse_version(rule.latest):
        raise ValidationError("the lowest working version cannot be above the newest")
    if len(rule.message) > 300:
        raise ValidationError("keep the message to 300 characters")
    if rule.store_url and not rule.store_url.startswith("https://"):
        raise ValidationError("the store address starts with https://")
    return rule


def need(rule: AppVersionRule | None, version: str) -> UpdateNeed:
    if rule is None:
        return "none"
    have = parse_version(version)
    if have < parse_version(rule.minimum):
        return "required"
    if have < parse_version(rule.latest):
        return "ready"
    return "none"


class SqlAppVersions:
    """`platform_app_versions` on the platform database."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def rules(self) -> list[AppVersionRule]:
        found = await self._session.execute(
            text(
                "SELECT platform, minimum, latest, message, store_url, updated_at, updated_by "
                "FROM platform_app_versions ORDER BY platform"
            )
        )
        return [
            AppVersionRule(
                platform=row.platform,
                minimum=row.minimum,
                latest=row.latest,
                message=row.message,
                store_url=row.store_url,
                updated_at=row.updated_at,
                updated_by=row.updated_by,
            )
            for row in found
        ]

    async def rule(self, platform: AppPlatform) -> AppVersionRule | None:
        return next((r for r in await self.rules() if r.platform == platform), None)

    async def save(self, rule: AppVersionRule, *, by: str, by_id: UUID, now: datetime) -> None:
        await self._session.execute(
            text(
                "INSERT INTO platform_app_versions (platform, minimum, latest, message, "
                "store_url, updated_at, updated_by, updated_by_id) "
                "VALUES (:p, :min, :new, :m, :u, :at, :by, :id) ON CONFLICT (platform) DO UPDATE "
                "SET minimum = :min, latest = :new, message = :m, store_url = :u, "
                "updated_at = :at, updated_by = :by, updated_by_id = :id"
            ),
            {
                "p": rule.platform,
                "min": rule.minimum,
                "new": rule.latest,
                "m": rule.message,
                "u": rule.store_url,
                "at": now,
                "by": by,
                "id": by_id,
            },
        )
