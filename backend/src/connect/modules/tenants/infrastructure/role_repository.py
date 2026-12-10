"""The organization's roles and their permission levels, in its own database (t_0003, t_0072)."""

from __future__ import annotations

import builtins
from collections.abc import Mapping
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.tenants.domain.custom_roles import RoleRecord, role_name
from connect.platform.common.errors import ConflictError
from connect.platform.security.catalog import Level

_SAME_NAME = ConflictError("another role already has this name")
_COLUMNS = "code, name, description, is_system, based_on, updated_at"


def _record(row: Any) -> RoleRecord:
    code, name, description, is_system, based_on, updated_at = row
    return RoleRecord(
        code=str(code),
        name=str(name),
        description=str(description),
        is_system=bool(is_system),
        based_on=None if based_on is None else str(based_on),
        updated_at=updated_at,
    )


class SqlRoleStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list(self) -> builtins.list[RoleRecord]:
        rows = await self._session.execute(text(f"SELECT {_COLUMNS} FROM role"))
        return [_record(tuple(row)) for row in rows]

    async def get(self, code: str) -> RoleRecord | None:
        row = (
            await self._session.execute(
                text(f"SELECT {_COLUMNS} FROM role WHERE code = :code"), {"code": code}
            )
        ).first()
        return None if row is None else _record(tuple(row))

    async def _write(self, sql: str, record: RoleRecord) -> None:
        try:
            async with self._session.begin_nested():
                await self._session.execute(
                    text(sql),
                    {
                        "code": record.code,
                        "name": record.name,
                        "description": record.description,
                        "based_on": record.based_on,
                        "updated_at": record.updated_at,
                    },
                )
        except IntegrityError as exc:
            raise _SAME_NAME from exc

    async def add(self, record: RoleRecord) -> None:
        await self._write(
            "INSERT INTO role (code, name, description, is_system, based_on, created_at,"
            " updated_at) VALUES (:code, :name, :description, false, :based_on, :updated_at,"
            " :updated_at)",
            record,
        )

    async def save(self, record: RoleRecord) -> None:
        await self._write(
            "UPDATE role SET name = :name, description = :description, updated_at = :updated_at"
            " WHERE code = :code AND NOT is_system",
            record,
        )

    async def delete(self, code: str) -> None:
        await self._session.execute(
            text("DELETE FROM role WHERE code = :code AND NOT is_system"), {"code": code}
        )

    async def levels(self, code: str) -> Mapping[str, Level]:
        rows = await self._session.execute(
            text(
                "SELECT rp.functionality_code, rp.level FROM role_permission rp"
                " JOIN auth_functionality f ON f.code = rp.functionality_code AND f.is_active"
                " WHERE rp.role_code = :role"
            ),
            {"role": code},
        )
        return {str(item): Level(level) for item, level in rows}

    async def set_level(self, code: str, functionality: str, level: Level) -> None:
        await self._session.execute(
            text(
                "INSERT INTO role_permission (role_code, functionality_code, level)"
                " VALUES (:role, :code, :level) ON CONFLICT (role_code, functionality_code)"
                " DO UPDATE SET level = EXCLUDED.level"
            ),
            {"role": code, "code": functionality, "level": int(level)},
        )

    async def holders(self) -> dict[str, int]:
        rows = await self._session.execute(
            text("SELECT role, count(*) FROM user_role GROUP BY role")
        )
        return {str(role): int(count) for role, count in rows}

    async def invited(self) -> dict[str, int]:
        rows = await self._session.execute(
            text(
                "SELECT role, count(*) FROM tenant_invitation"
                " WHERE accepted_at IS NULL AND revoked_at IS NULL GROUP BY role"
            )
        )
        return {str(role): int(count) for role, count in rows}

    async def names(self) -> dict[str, str]:
        return {record.code: role_name(record) for record in await self.list()}
