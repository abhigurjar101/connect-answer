"""Intake's field checks and learning items on the tenant's database (t_0051).

Patient data is sealed with the organization's data key, like every other patient value
Intake keeps: a check's values before and after and its label, and an item's `sealed` part.
"""

from __future__ import annotations

import builtins
import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.intake.domain.confidence import LEVELS, Confidence
from connect.modules.intake.domain.quality import (
    CHECK_SOURCES,
    METHODS,
    CheckCount,
    CheckSource,
    FieldCheck,
    LearningItem,
    LearningKind,
    LearningState,
    Method,
)
from connect.modules.intake.infrastructure.models import IntakeFieldCheckRow, IntakeLearningRow
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place

# Dictionaries, not scans: each is called for every check of a month (tens of thousands).
_LEVEL_OF: dict[str, Confidence] = {str(level): level for level in LEVELS}
_METHOD_OF: dict[str, Method] = {str(method): method for method in METHODS}
_SOURCE_OF: dict[str, CheckSource] = {str(source): source for source in CHECK_SOURCES}


def _level(value: str | None) -> Confidence | None:
    return _LEVEL_OF.get(value) if value is not None else None


def _method(value: str) -> Method:
    return _METHOD_OF.get(value, "other")


def _source(value: str) -> CheckSource:
    return _SOURCE_OF.get(value, "review")


class SqlLearning:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_checks(self, checks: Sequence[FieldCheck]) -> None:
        if not checks:
            return
        cipher = await field_cipher(self._session)
        for check in checks:
            detail = {
                "before": list(check.before),
                "after": list(check.after),
                "label": check.label,
            }
            sealed = None
            if check.before or check.after or check.label:
                sealed = cipher.seal(
                    json.dumps(detail), place("intake_field_checks", "detail", check.id)
                )
            self._session.add(
                IntakeFieldCheckRow(
                    id=check.id,
                    tenant_id=check.tenant_id,
                    case_id=check.case_id,
                    fax_id=check.fax_id,
                    at=check.at,
                    field=check.field,
                    document=check.document,
                    method=check.method,
                    level=check.level,
                    is_right=check.right,
                    source=check.source,
                    checked_by=check.by,
                    detail_sealed=sealed,
                )
            )
        await self._session.flush()

    async def checks(
        self, tenant_id: UUID, *, since: datetime, until: datetime, opened: bool = True
    ) -> builtins.list[FieldCheck]:
        # Plain columns, not mapped rows: a month of checks is tens of thousands of rows.
        # The sealed part is not even fetched when it will not be opened.
        m = IntakeFieldCheckRow
        columns: list[Any] = [
            m.id,
            m.tenant_id,
            m.case_id,
            m.at,
            m.field,
            m.document,
            m.method,
            m.level,
            m.is_right,
            m.source,
            m.checked_by,
            m.fax_id,
        ]
        if opened:
            columns.append(m.detail_sealed)
        rows: Sequence[Any] = (
            await self._session.execute(
                select(*columns)
                .where(m.tenant_id == tenant_id, m.at >= since, m.at < until)
                .order_by(m.at)
            )
        ).all()
        found: list[FieldCheck] = []
        cipher = None
        for row in rows:
            detail: dict[str, Any] = {}
            if opened and row.detail_sealed is not None:
                cipher = cipher or await field_cipher(self._session)
                detail = cast(
                    dict[str, Any],
                    json.loads(
                        cipher.open(
                            bytes(row.detail_sealed), place("intake_field_checks", "detail", row.id)
                        )
                    ),
                )
            found.append(
                FieldCheck(
                    id=row.id,
                    tenant_id=row.tenant_id,
                    case_id=row.case_id,
                    at=row.at,
                    field=row.field,
                    document=row.document,
                    method=_method(row.method),
                    level=_level(row.level),
                    right=row.is_right,
                    source=_source(row.source),
                    by=row.checked_by,
                    fax_id=row.fax_id,
                    before=tuple(str(v) for v in cast(list[Any], detail.get("before", []))),
                    after=tuple(str(v) for v in cast(list[Any], detail.get("after", []))),
                    label=str(detail.get("label", "")),
                )
            )
        return found

    async def check_counts(
        self, tenant_id: UUID, *, since: datetime, until: datetime
    ) -> builtins.list[CheckCount]:
        # Added up by the database: a few hundred groups, whatever the number of checks.
        # A method, source or level the code does not know reads as `accuracy` read it.
        m = IntakeFieldCheckRow
        rows: Sequence[Any] = (
            await self._session.execute(
                select(
                    m.field,
                    m.document,
                    m.method,
                    m.level,
                    m.source,
                    func.count(),
                    func.count().filter(m.is_right.is_(True)),
                )
                .where(m.tenant_id == tenant_id, m.at >= since, m.at < until)
                .group_by(m.field, m.document, m.method, m.level, m.source)
            )
        ).all()
        return [
            CheckCount(
                field=str(row[0]),
                document=str(row[1]),
                method=_method(str(row[2])),
                level=_level(row[3]),
                source=_source(str(row[4])),
                checked=int(row[5]),
                right=int(row[6]),
            )
            for row in rows
        ]

    async def _sealed(self, item: LearningItem) -> bytes | None:
        if not item.sealed:
            return None
        cipher = await field_cipher(self._session)
        return cipher.seal(
            json.dumps(dict(item.sealed)), place("intake_learning", "sealed", item.id)
        )

    async def _item(self, row: IntakeLearningRow) -> LearningItem:
        sealed: dict[str, Any] = {}
        if row.sealed is not None:
            cipher = await field_cipher(self._session)
            sealed = cast(
                dict[str, Any],
                json.loads(
                    cipher.open(bytes(row.sealed), place("intake_learning", "sealed", row.id))
                ),
            )
        return LearningItem(
            id=row.id,
            tenant_id=row.tenant_id,
            kind=cast(LearningKind, row.kind),
            key=row.key,
            state=cast(LearningState, row.state),
            created_at=row.created_at,
            updated_at=row.updated_at,
            case_id=row.case_id,
            by=row.decided_by,
            data=dict(row.data),
            sealed=sealed,
        )

    async def add_item(self, item: LearningItem) -> None:
        self._session.add(
            IntakeLearningRow(
                id=item.id,
                tenant_id=item.tenant_id,
                kind=item.kind,
                key=item.key,
                state=item.state,
                case_id=item.case_id,
                decided_by=item.by,
                data=dict(item.data),
                sealed=await self._sealed(item),
                created_at=item.created_at,
                updated_at=item.updated_at,
            )
        )
        await self._session.flush()

    async def save_item(self, item: LearningItem) -> None:
        row = await self._session.get(IntakeLearningRow, item.id)
        if row is None or row.tenant_id != item.tenant_id:
            return
        row.state = item.state
        row.decided_by = item.by
        row.data = dict(item.data)
        row.sealed = await self._sealed(item)
        row.updated_at = item.updated_at
        await self._session.flush()

    async def get_item(self, tenant_id: UUID, item_id: UUID) -> LearningItem | None:
        row = await self._session.get(IntakeLearningRow, item_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return await self._item(row)

    async def item_by_key(
        self, tenant_id: UUID, kind: LearningKind, key: str
    ) -> LearningItem | None:
        row = await self._session.scalar(
            select(IntakeLearningRow)
            .where(
                IntakeLearningRow.tenant_id == tenant_id,
                IntakeLearningRow.kind == kind,
                IntakeLearningRow.key == key,
            )
            .order_by(IntakeLearningRow.created_at.desc())
            .limit(1)
        )
        return await self._item(row) if row is not None else None

    async def items(
        self,
        tenant_id: UUID,
        kind: LearningKind,
        *,
        state: LearningState | None = None,
        limit: int = 500,
    ) -> builtins.list[LearningItem]:
        query = select(IntakeLearningRow).where(
            IntakeLearningRow.tenant_id == tenant_id, IntakeLearningRow.kind == kind
        )
        if state is not None:
            query = query.where(IntakeLearningRow.state == state)
        rows = await self._session.scalars(
            query.order_by(IntakeLearningRow.created_at.desc()).limit(limit)
        )
        return [await self._item(row) for row in rows]
