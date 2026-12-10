"""Template versions and the approval switch in the organization's database (t_0107)."""

from __future__ import annotations

import builtins
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.messaging.domain.template_versions import ApprovalSetting, TemplateVersion

_COLUMNS = (
    "tenant_id, owner, key, channel, version, body, state, saved_at, saved_by, approved_at,"
    " approved_by, approval_note"
)


def _version(row: Any) -> TemplateVersion:
    return TemplateVersion(
        tenant_id=row.tenant_id,
        owner=row.owner,
        key=row.key,
        channel=row.channel,
        version=int(row.version),
        body=row.body or "",
        state=row.state,
        saved_at=row.saved_at,
        saved_by=row.saved_by,
        approved_at=row.approved_at,
        approved_by=row.approved_by,
        approval_note=row.approval_note or "",
    )


class SqlTemplateVersionStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def latest(
        self, tenant_id: UUID, owner: str, key: str, channel: str
    ) -> TemplateVersion | None:
        row = (
            await self._session.execute(
                text(
                    f"SELECT {_COLUMNS} FROM public.messaging_template_versions"
                    " WHERE tenant_id = :t AND owner = :o AND key = :k AND channel = :c"
                    " ORDER BY version DESC LIMIT 1"
                ),
                {"t": tenant_id, "o": owner, "k": key, "c": channel},
            )
        ).first()
        return _version(row) if row is not None else None

    async def add_version(self, version: TemplateVersion) -> None:
        await self._session.execute(
            text(
                f"INSERT INTO public.messaging_template_versions ({_COLUMNS}) VALUES"
                " (:t, :o, :k, :c, :v, :body, :state, :saved_at, :saved_by, :approved_at,"
                " :approved_by, :note)"
            ),
            self._values(version),
        )

    async def save_version(self, version: TemplateVersion) -> None:
        await self._session.execute(
            text(
                "UPDATE public.messaging_template_versions SET state = :state,"
                " approved_at = :approved_at, approved_by = :approved_by, approval_note = :note"
                " WHERE tenant_id = :t AND owner = :o AND key = :k AND channel = :c"
                " AND version = :v"
            ),
            self._values(version),
        )

    @staticmethod
    def _values(version: TemplateVersion) -> dict[str, Any]:
        return {
            "t": version.tenant_id,
            "o": version.owner,
            "k": version.key,
            "c": version.channel,
            "v": version.version,
            "body": version.body,
            "state": version.state,
            "saved_at": version.saved_at,
            "saved_by": version.saved_by,
            "approved_at": version.approved_at,
            "approved_by": version.approved_by,
            "note": version.approval_note,
        }

    async def versions(
        self, tenant_id: UUID, owner: str, key: str, channel: str
    ) -> builtins.list[TemplateVersion]:
        rows = await self._session.execute(
            text(
                f"SELECT {_COLUMNS} FROM public.messaging_template_versions"
                " WHERE tenant_id = :t AND owner = :o AND key = :k AND channel = :c"
                " ORDER BY version DESC LIMIT 500"
            ),
            {"t": tenant_id, "o": owner, "k": key, "c": channel},
        )
        return [_version(r) for r in rows]

    async def in_use(self, tenant_id: UUID) -> builtins.list[TemplateVersion]:
        rows = await self._session.execute(
            text(
                f"SELECT {_COLUMNS} FROM public.messaging_template_versions"
                " WHERE tenant_id = :t AND state = 'in_use' ORDER BY owner, key, channel"
            ),
            {"t": tenant_id},
        )
        return [_version(r) for r in rows]

    async def setting(self, tenant_id: UUID) -> ApprovalSetting | None:
        row = (
            await self._session.execute(
                text(
                    "SELECT tenant_id, approved_only, updated_at, updated_by"
                    " FROM public.messaging_template_settings WHERE tenant_id = :t"
                ),
                {"t": tenant_id},
            )
        ).first()
        if row is None:
            return None
        return ApprovalSetting(
            tenant_id=row.tenant_id,
            approved_only=bool(row.approved_only),
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_setting(self, setting: ApprovalSetting) -> None:
        await self._session.execute(
            text(
                "INSERT INTO public.messaging_template_settings"
                " (tenant_id, approved_only, updated_at, updated_by) VALUES (:t, :on, :at, :by)"
                " ON CONFLICT (tenant_id) DO UPDATE SET approved_only = EXCLUDED.approved_only,"
                " updated_at = EXCLUDED.updated_at, updated_by = EXCLUDED.updated_by"
            ),
            {
                "t": setting.tenant_id,
                "on": setting.approved_only,
                "at": setting.updated_at,
                "by": setting.updated_by,
            },
        )
