"""Connections, field maps, messages in and out, history and links in the tenant's
database.

A message's payload is sealed as JSON, bound to its table, field and id. A message is kept
once per connection and external id (`ON CONFLICT DO NOTHING`); so is a link. A second
connection with the same name and a field map version given twice are answered as a
`ConflictError`.
"""

from __future__ import annotations

import builtins
import json
from collections.abc import Collection, Mapping
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from connect.modules.integrations.application.ports import (
    ConnectionSort,
    MessageQuery,
)
from connect.modules.integrations.domain.hl7_records import Observation, ResultFacts
from connect.modules.integrations.domain.mapping import FieldMap, Rule
from connect.modules.integrations.domain.records import (
    CONNECTION_KINDS,
    DIRECTIONS,
    Connection,
    Direction,
    InboundMessage,
    Link,
    LinkKind,
    MessageDirection,
    MessageMove,
    OutboundMessage,
    in_status_of,
    one_of,
    out_status_of,
)
from connect.modules.integrations.domain.results import (
    AckDirection,
    AckRecord,
    Result,
    ResultSource,
    ResultStatus,
)
from connect.modules.integrations.infrastructure.models import (
    AckRow,
    ConnectionRow,
    FieldMapRow,
    HistoryRow,
    InboundRow,
    LinkRow,
    OutboundRow,
    ResultRow,
)
from connect.platform.common.errors import ConflictError
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place


def _like(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _sorted(sort: str, columns: Mapping[str, InstrumentedAttribute[Any]]) -> Any:
    column = columns[sort.lstrip("-")]
    return column.desc() if sort.startswith("-") else column.asc()


def _seal(cipher: FieldCipher, table: str, row_id: UUID, payload: Mapping[str, Any]) -> bytes:
    return cipher.seal(json.dumps(payload, sort_keys=True), place(table, "payload", row_id))


def _open(cipher: FieldCipher, table: str, row_id: UUID, value: bytes) -> dict[str, Any]:
    found = json.loads(cipher.open(bytes(value), place(table, "payload", row_id)))
    return found if isinstance(found, dict) else {}  # pyright: ignore[reportUnknownVariableType]


def _connection(row: ConnectionRow) -> Connection:
    return Connection(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        kind=one_of(row.kind, CONNECTION_KINDS, "a kind of connection"),
        direction=one_of(row.direction, DIRECTIONS, "a direction"),
        created_at=row.created_at,
        updated_at=row.updated_at,
        active=row.active,
        adapter=row.adapter,
        settings=dict(row.settings),
        secret_ref=row.secret_ref,
        subscriptions=tuple(row.subscriptions),
        match_on=tuple(row.match_on),
        cursor=row.cursor,
        received_at=row.received_at,
        last_error=row.last_error,
        created_by=row.created_by,
        updated_by=row.updated_by,
        source="legacy" if row.source == "legacy" else "person",
        legacy_id=row.legacy_id,
    )


def _connection_values(connection: Connection) -> dict[str, Any]:
    return {
        "name": connection.name,
        "kind": connection.kind,
        "direction": connection.direction,
        "active": connection.active,
        "adapter": connection.adapter,
        "settings": dict(connection.settings),
        "secret_ref": connection.secret_ref,
        "subscriptions": list(connection.subscriptions),
        "match_on": list(connection.match_on),
        "cursor": connection.cursor,
        "received_at": connection.received_at,
        "last_error": connection.last_error,
        "updated_at": connection.updated_at,
        "updated_by": connection.updated_by,
    }


def _map(row: FieldMapRow) -> FieldMap:
    return FieldMap(
        id=row.id,
        tenant_id=row.tenant_id,
        connection_id=row.connection_id,
        kind=row.kind,
        version=row.version,
        rules=tuple(
            Rule(
                path=str(r.get("path", "")),
                target=str(r.get("target", "")),
                required=bool(r.get("required", False)),
                default=str(r.get("default", "")),
            )
            for r in row.rules
        ),
        created_at=row.created_at,
        created_by=row.created_by,
        note=row.note,
    )


_IN = "integrations_inbound"
_OUT = "integrations_outbound"
_RESULTS = "integrations_results"
_ACKS = "integrations_acks"


def _inbound(row: InboundRow, cipher: FieldCipher) -> InboundMessage:
    return InboundMessage(
        id=row.id,
        tenant_id=row.tenant_id,
        connection_id=row.connection_id,
        kind=row.kind,
        external_id=row.external_id,
        payload=_open(cipher, _IN, row.id, row.payload_sealed),
        status=in_status_of(row.status),
        sent_at=row.sent_at,
        received_at=row.received_at,
        updated_at=row.updated_at,
        status_reason=row.status_reason,
        map_version=row.map_version,
        records=dict(row.records),
        resolved_contact_id=row.resolved_contact_id,
        create_contact=row.create_contact,
        work_item_id=row.work_item_id,
        attempts=row.attempts,
        ack_code=row.ack_code,
    )


def _outbound(row: OutboundRow, cipher: FieldCipher) -> OutboundMessage:
    return OutboundMessage(
        id=row.id,
        tenant_id=row.tenant_id,
        connection_id=row.connection_id,
        kind=row.kind,
        external_id=row.external_id,
        payload=_open(cipher, _OUT, row.id, row.payload_sealed),
        status=out_status_of(row.status),
        created_at=row.created_at,
        updated_at=row.updated_at,
        next_attempt_at=row.next_attempt_at,
        record_type=row.record_type,
        record_id=row.record_id,
        status_reason=row.status_reason,
        attempts=row.attempts,
        last_attempt_at=row.last_attempt_at,
        last_error=row.last_error,
        partner_reference=row.partner_reference,
        sent_at=row.sent_at,
        ack_code=row.ack_code,
    )


class SqlIntegrationStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _cipher(self) -> FieldCipher:
        return await field_cipher(self._session)

    # ---- connections -------------------------------------------------------------------

    async def add_connection(self, connection: Connection) -> None:
        await self._session.flush()
        try:
            async with self._session.begin_nested():
                self._session.add(
                    ConnectionRow(
                        id=connection.id,
                        tenant_id=connection.tenant_id,
                        created_at=connection.created_at,
                        created_by=connection.created_by,
                        source=connection.source,
                        legacy_id=connection.legacy_id,
                        **_connection_values(connection),
                    )
                )
                await self._session.flush()
        except IntegrityError as error:
            if "integrations_connections_one_name" in str(error.orig):
                raise ConflictError("a connection already has that name") from error
            raise

    async def get_connection(self, tenant_id: UUID, connection_id: UUID) -> Connection | None:
        row = await self._session.scalar(
            select(ConnectionRow)
            .where(ConnectionRow.tenant_id == tenant_id, ConnectionRow.id == connection_id)
            .execution_options(populate_existing=True)
        )
        return _connection(row) if row is not None else None

    async def save_connection(self, connection: Connection) -> None:
        try:
            async with self._session.begin_nested():
                await self._session.execute(
                    update(ConnectionRow)
                    .where(
                        ConnectionRow.tenant_id == connection.tenant_id,
                        ConnectionRow.id == connection.id,
                    )
                    .values(**_connection_values(connection))
                )
        except IntegrityError as error:
            if "integrations_connections_one_name" in str(error.orig):
                raise ConflictError("a connection already has that name") from error
            raise

    async def connections(
        self,
        tenant_id: UUID,
        *,
        q: str,
        active: bool | None,
        direction: Direction | None,
        sort: ConnectionSort,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Connection], int]:
        where: list[Any] = [ConnectionRow.tenant_id == tenant_id]
        if q:
            where.append(ConnectionRow.name.ilike(_like(q), escape="\\"))
        if active is not None:
            where.append(ConnectionRow.active.is_(active))
        if direction is not None:
            where.append(ConnectionRow.direction == direction)
        total = await self._session.scalar(
            select(func.count()).select_from(ConnectionRow).where(*where)
        )
        order = _sorted(sort, {"name": ConnectionRow.name, "created_at": ConnectionRow.created_at})
        rows = await self._session.scalars(
            select(ConnectionRow)
            .where(*where)
            .order_by(order, ConnectionRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [_connection(r) for r in rows], int(total or 0)

    async def active_connections(self, tenant_id: UUID) -> builtins.list[Connection]:
        rows = await self._session.scalars(
            select(ConnectionRow)
            .where(ConnectionRow.tenant_id == tenant_id, ConnectionRow.active.is_(True))
            .order_by(ConnectionRow.created_at, ConnectionRow.id)
            .execution_options(populate_existing=True)
        )
        return [_connection(r) for r in rows]

    # ---- field maps ---------------------------------------------------------------------

    async def add_map(self, field_map: FieldMap) -> None:
        await self._session.flush()
        try:
            async with self._session.begin_nested():
                self._session.add(
                    FieldMapRow(
                        id=field_map.id,
                        tenant_id=field_map.tenant_id,
                        connection_id=field_map.connection_id,
                        kind=field_map.kind,
                        version=field_map.version,
                        rules=[
                            {
                                "path": r.path,
                                "target": r.target,
                                "required": r.required,
                                "default": r.default,
                            }
                            for r in field_map.rules
                        ],
                        note=field_map.note,
                        created_at=field_map.created_at,
                        created_by=field_map.created_by,
                    )
                )
                await self._session.flush()
        except IntegrityError as error:
            if "integrations_field_maps_unique" in str(error.orig):
                raise ConflictError("someone saved this map meanwhile; try again") from error
            raise

    async def current_map(self, tenant_id: UUID, connection_id: UUID, kind: str) -> FieldMap | None:
        found = await self.map_versions(tenant_id, connection_id, kind)
        return found[0] if found else None

    async def map_versions(
        self, tenant_id: UUID, connection_id: UUID, kind: str
    ) -> builtins.list[FieldMap]:
        rows = await self._session.scalars(
            select(FieldMapRow)
            .where(
                FieldMapRow.tenant_id == tenant_id,
                FieldMapRow.connection_id == connection_id,
                FieldMapRow.kind == kind,
            )
            .order_by(FieldMapRow.version.desc())
        )
        return [_map(r) for r in rows]

    async def map_kinds(self, tenant_id: UUID, connection_id: UUID) -> builtins.list[FieldMap]:
        rows = await self._session.scalars(
            select(FieldMapRow)
            .where(FieldMapRow.tenant_id == tenant_id, FieldMapRow.connection_id == connection_id)
            .order_by(FieldMapRow.kind, FieldMapRow.version.desc())
        )
        found: dict[str, FieldMap] = {}
        for row in rows:
            found.setdefault(row.kind, _map(row))
        return list(found.values())

    # ---- messages in --------------------------------------------------------------------

    async def add_inbound(self, message: InboundMessage) -> bool:
        cipher = await self._cipher()
        statement = (
            insert(InboundRow)
            .values(
                id=message.id,
                tenant_id=message.tenant_id,
                connection_id=message.connection_id,
                kind=message.kind,
                external_id=message.external_id,
                payload_sealed=_seal(cipher, _IN, message.id, message.payload),
                status=message.status,
                status_reason=message.status_reason,
                map_version=message.map_version,
                records=dict(message.records),
                resolved_contact_id=message.resolved_contact_id,
                create_contact=message.create_contact,
                work_item_id=message.work_item_id,
                attempts=message.attempts,
                sent_at=message.sent_at,
                received_at=message.received_at,
                updated_at=message.updated_at,
                ack_code=message.ack_code,
            )
            .on_conflict_do_nothing(
                index_elements=[InboundRow.connection_id, InboundRow.external_id]
            )
            .returning(InboundRow.id)
        )
        return (await self._session.scalar(statement)) is not None

    async def _in(self, tenant_id: UUID, message_id: UUID, *, lock: bool) -> InboundMessage | None:
        query = select(InboundRow).where(
            InboundRow.tenant_id == tenant_id, InboundRow.id == message_id
        )
        if lock:
            query = query.with_for_update()
        row = await self._session.scalar(query.execution_options(populate_existing=True))
        return _inbound(row, await self._cipher()) if row is not None else None

    async def get_inbound(self, tenant_id: UUID, message_id: UUID) -> InboundMessage | None:
        return await self._in(tenant_id, message_id, lock=False)

    async def lock_inbound(self, tenant_id: UUID, message_id: UUID) -> InboundMessage | None:
        return await self._in(tenant_id, message_id, lock=True)

    async def save_inbound(self, message: InboundMessage) -> None:
        await self._session.execute(
            update(InboundRow)
            .where(InboundRow.tenant_id == message.tenant_id, InboundRow.id == message.id)
            .values(
                status=message.status,
                status_reason=message.status_reason,
                map_version=message.map_version,
                records=dict(message.records),
                resolved_contact_id=message.resolved_contact_id,
                create_contact=message.create_contact,
                work_item_id=message.work_item_id,
                attempts=message.attempts,
                updated_at=message.updated_at,
                ack_code=message.ack_code,
            )
        )

    def _filters(
        self,
        row: type[InboundRow] | type[OutboundRow],
        tenant_id: UUID,
        query: MessageQuery,
        at: InstrumentedAttribute[datetime],
    ) -> list[Any]:
        where: list[Any] = [row.tenant_id == tenant_id]
        if query.statuses:
            where.append(row.status.in_(list(query.statuses)))
        if query.connection_id is not None:
            where.append(row.connection_id == query.connection_id)
        if query.since is not None:
            where.append(at >= query.since)
        if query.until is not None:
            where.append(at <= query.until)
        if query.q:
            pattern = _like(query.q)
            where.append(
                or_(
                    row.kind.ilike(pattern, escape="\\"),
                    row.external_id.ilike(pattern, escape="\\"),
                )
            )
        return where

    async def inbound(
        self, tenant_id: UUID, query: MessageQuery
    ) -> tuple[builtins.list[InboundMessage], int]:
        where = self._filters(InboundRow, tenant_id, query, InboundRow.received_at)
        total = await self._session.scalar(
            select(func.count()).select_from(InboundRow).where(*where)
        )
        order = _sorted(
            query.sort,
            {
                "received_at": InboundRow.received_at,
                "kind": InboundRow.kind,
                "status": InboundRow.status,
            },
        )
        rows = await self._session.scalars(
            select(InboundRow)
            .where(*where)
            .order_by(order, InboundRow.id)
            .limit(query.limit)
            .offset(query.offset)
            .execution_options(populate_existing=True)
        )
        cipher = await self._cipher()
        return [_inbound(r, cipher) for r in rows], int(total or 0)

    async def inbound_to_work(self, tenant_id: UUID, *, limit: int) -> builtins.list[UUID]:
        rows = await self._session.scalars(
            select(InboundRow.id)
            .where(
                InboundRow.tenant_id == tenant_id,
                InboundRow.status.in_(["received", "mapped"]),
            )
            .order_by(InboundRow.received_at, InboundRow.id)
            .limit(limit)
        )
        return list(rows)

    # ---- messages out -------------------------------------------------------------------

    async def add_outbound(self, message: OutboundMessage) -> bool:
        cipher = await self._cipher()
        statement = (
            insert(OutboundRow)
            .values(
                id=message.id,
                tenant_id=message.tenant_id,
                connection_id=message.connection_id,
                kind=message.kind,
                external_id=message.external_id,
                payload_sealed=_seal(cipher, _OUT, message.id, message.payload),
                status=message.status,
                status_reason=message.status_reason,
                record_type=message.record_type,
                record_id=message.record_id,
                attempts=message.attempts,
                next_attempt_at=message.next_attempt_at,
                last_attempt_at=message.last_attempt_at,
                last_error=message.last_error,
                partner_reference=message.partner_reference,
                sent_at=message.sent_at,
                created_at=message.created_at,
                updated_at=message.updated_at,
                ack_code=message.ack_code,
            )
            .on_conflict_do_nothing(
                index_elements=[OutboundRow.connection_id, OutboundRow.external_id]
            )
            .returning(OutboundRow.id)
        )
        return (await self._session.scalar(statement)) is not None

    async def _out(
        self, tenant_id: UUID, message_id: UUID, *, lock: bool
    ) -> OutboundMessage | None:
        query = select(OutboundRow).where(
            OutboundRow.tenant_id == tenant_id, OutboundRow.id == message_id
        )
        if lock:
            query = query.with_for_update()
        row = await self._session.scalar(query.execution_options(populate_existing=True))
        return _outbound(row, await self._cipher()) if row is not None else None

    async def get_outbound(self, tenant_id: UUID, message_id: UUID) -> OutboundMessage | None:
        return await self._out(tenant_id, message_id, lock=False)

    async def lock_outbound(self, tenant_id: UUID, message_id: UUID) -> OutboundMessage | None:
        return await self._out(tenant_id, message_id, lock=True)

    async def save_outbound(self, message: OutboundMessage) -> None:
        await self._session.execute(
            update(OutboundRow)
            .where(OutboundRow.tenant_id == message.tenant_id, OutboundRow.id == message.id)
            .values(
                status=message.status,
                status_reason=message.status_reason,
                attempts=message.attempts,
                next_attempt_at=message.next_attempt_at,
                last_attempt_at=message.last_attempt_at,
                last_error=message.last_error,
                partner_reference=message.partner_reference,
                sent_at=message.sent_at,
                updated_at=message.updated_at,
                ack_code=message.ack_code,
            )
        )

    async def outbound(
        self, tenant_id: UUID, query: MessageQuery
    ) -> tuple[builtins.list[OutboundMessage], int]:
        where = self._filters(OutboundRow, tenant_id, query, OutboundRow.created_at)
        total = await self._session.scalar(
            select(func.count()).select_from(OutboundRow).where(*where)
        )
        order = _sorted(
            query.sort,
            {
                "created_at": OutboundRow.created_at,
                "kind": OutboundRow.kind,
                "status": OutboundRow.status,
            },
        )
        rows = await self._session.scalars(
            select(OutboundRow)
            .where(*where)
            .order_by(order, OutboundRow.id)
            .limit(query.limit)
            .offset(query.offset)
            .execution_options(populate_existing=True)
        )
        cipher = await self._cipher()
        return [_outbound(r, cipher) for r in rows], int(total or 0)

    async def outbound_due(
        self, tenant_id: UUID, now: datetime, *, limit: int
    ) -> builtins.list[UUID]:
        rows = await self._session.scalars(
            select(OutboundRow.id)
            .where(
                OutboundRow.tenant_id == tenant_id,
                OutboundRow.status == "queued",
                OutboundRow.next_attempt_at <= now,
            )
            .order_by(OutboundRow.next_attempt_at, OutboundRow.id)
            .limit(limit)
        )
        return list(rows)

    # ---- history and links --------------------------------------------------------------

    async def add_move(self, move: MessageMove) -> None:
        self._session.add(
            HistoryRow(
                id=move.id,
                tenant_id=move.tenant_id,
                message_id=move.message_id,
                direction=move.direction,
                from_status=move.from_status,
                to_status=move.to_status,
                at=move.at,
                origin=move.origin,
                by_user=move.by_user,
                reason=move.reason,
            )
        )
        await self._session.flush()

    async def moves(
        self, tenant_id: UUID, direction: MessageDirection, message_id: UUID
    ) -> builtins.list[MessageMove]:
        rows = await self._session.scalars(
            select(HistoryRow)
            .where(
                HistoryRow.tenant_id == tenant_id,
                HistoryRow.direction == direction,
                HistoryRow.message_id == message_id,
            )
            .order_by(HistoryRow.at, HistoryRow.seq)
        )
        return [
            MessageMove(
                id=r.id,
                tenant_id=r.tenant_id,
                message_id=r.message_id,
                direction="in" if r.direction == "in" else "out",
                from_status=r.from_status,
                to_status=r.to_status,
                at=r.at,
                origin="person" if r.origin == "person" else "system",
                by_user=r.by_user,
                reason=r.reason,
            )
            for r in rows
        ]

    async def add_link(self, link: Link) -> None:
        await self._session.execute(
            insert(LinkRow)
            .values(
                tenant_id=link.tenant_id,
                connection_id=link.connection_id,
                kind=link.kind,
                external_id=link.external_id,
                record_id=link.record_id,
                created_at=link.created_at,
            )
            .on_conflict_do_nothing()
        )

    async def find_link(
        self, tenant_id: UUID, connection_id: UUID, kind: LinkKind, external_id: str
    ) -> UUID | None:
        return await self._session.scalar(
            select(LinkRow.record_id).where(
                LinkRow.tenant_id == tenant_id,
                LinkRow.connection_id == connection_id,
                LinkRow.kind == kind,
                LinkRow.external_id == external_id,
            )
        )

    async def links_to(
        self, tenant_id: UUID, kind: LinkKind, record_id: UUID, connection_ids: Collection[UUID]
    ) -> dict[UUID, str]:
        if not connection_ids:
            return {}
        rows = await self._session.execute(
            select(LinkRow.connection_id, LinkRow.external_id).where(
                LinkRow.tenant_id == tenant_id,
                LinkRow.kind == kind,
                LinkRow.record_id == record_id,
                LinkRow.connection_id.in_(list(connection_ids)),
            )
        )
        return {connection_id: external for connection_id, external in rows.all()}

    async def set_link(self, link: Link) -> None:
        statement = insert(LinkRow).values(
            tenant_id=link.tenant_id,
            connection_id=link.connection_id,
            kind=link.kind,
            external_id=link.external_id,
            record_id=link.record_id,
            created_at=link.created_at,
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[LinkRow.connection_id, LinkRow.kind, LinkRow.external_id],
                set_={"record_id": statement.excluded.record_id},
                where=LinkRow.tenant_id == link.tenant_id,
            )
        )

    async def inbound_by_external(
        self, tenant_id: UUID, connection_id: UUID, external_id: str
    ) -> InboundMessage | None:
        row = await self._session.scalar(
            select(InboundRow)
            .where(
                InboundRow.tenant_id == tenant_id,
                InboundRow.connection_id == connection_id,
                InboundRow.external_id == external_id,
            )
            .execution_options(populate_existing=True)
        )
        return _inbound(row, await self._cipher()) if row is not None else None

    async def outbound_of_record(
        self, tenant_id: UUID, connection_id: UUID, record_type: str, record_id: UUID
    ) -> builtins.list[OutboundMessage]:
        rows = await self._session.scalars(
            select(OutboundRow)
            .where(
                OutboundRow.tenant_id == tenant_id,
                OutboundRow.connection_id == connection_id,
                OutboundRow.record_type == record_type,
                OutboundRow.record_id == record_id,
            )
            .order_by(OutboundRow.created_at, OutboundRow.id)
        )
        cipher = await self._cipher()
        return [_outbound(r, cipher) for r in rows]

    # ---- results and acknowledgements ---------------------------------------------------

    async def add_result(self, result: Result) -> None:
        cipher = await self._cipher()
        facts = result.facts
        body = {
            "external_id": facts.external_id,
            "placer_order": facts.placer_order,
            "filler_order": facts.filler_order,
            "test_code": facts.test_code,
            "test_name": facts.test_name,
            "status": facts.status,
            "observations": [
                {
                    "code": o.code,
                    "name": o.name,
                    "value": o.value,
                    "value_type": o.value_type,
                    "units": o.units,
                    "reference_range": o.reference_range,
                    "flag": o.flag,
                    "status": o.status,
                    "observed_at": o.observed_at,
                }
                for o in facts.observations
            ],
            "notes": list(facts.notes),
        }
        self._session.add(
            ResultRow(
                id=result.id,
                tenant_id=result.tenant_id,
                contact_id=result.contact_id,
                order_id=result.order_id,
                connection_id=result.connection_id,
                inbound_id=result.inbound_id,
                replaces_id=result.replaces_id,
                status=result.status,
                source=result.source,
                observed_at=facts.observed_at,
                reported_at=facts.reported_at,
                body_sealed=cipher.seal(
                    json.dumps(body, sort_keys=True), place(_RESULTS, "body", result.id)
                ),
                created_at=result.created_at,
                created_by=result.created_by,
            )
        )
        await self._session.flush()

    def _result(self, row: ResultRow, cipher: FieldCipher) -> Result:
        body: dict[str, Any] = json.loads(
            cipher.open(bytes(row.body_sealed), place(_RESULTS, "body", row.id))
        )
        observations = tuple(
            Observation(
                code=str(o.get("code", "")),
                name=str(o.get("name", "")),
                value=str(o.get("value", "")),
                value_type=str(o.get("value_type", "")),
                units=str(o.get("units", "")),
                reference_range=str(o.get("reference_range", "")),
                flag=str(o.get("flag", "")),
                status=str(o.get("status", "")),
                observed_at=str(o.get("observed_at", "")),
            )
            for o in body.get("observations", [])
        )
        status: ResultStatus = (
            "preliminary"
            if row.status == "preliminary"
            else "corrected"
            if row.status == "corrected"
            else "cancelled"
            if row.status == "cancelled"
            else "final"
        )
        source: ResultSource = "feed" if row.source == "feed" else "person"
        return Result(
            id=row.id,
            tenant_id=row.tenant_id,
            contact_id=row.contact_id,
            status=status,
            facts=ResultFacts(
                external_id=str(body.get("external_id", "")),
                placer_order=str(body.get("placer_order", "")),
                filler_order=str(body.get("filler_order", "")),
                test_code=str(body.get("test_code", "")),
                test_name=str(body.get("test_name", "")),
                status=status,
                observed_at=row.observed_at,
                reported_at=row.reported_at,
                observations=observations,
                notes=tuple(str(n) for n in body.get("notes", [])),
            ),
            source=source,
            created_at=row.created_at,
            order_id=row.order_id,
            connection_id=row.connection_id,
            inbound_id=row.inbound_id,
            replaces_id=row.replaces_id,
            created_by=row.created_by,
        )

    async def get_result(self, tenant_id: UUID, result_id: UUID) -> Result | None:
        row = await self._session.scalar(
            select(ResultRow).where(ResultRow.tenant_id == tenant_id, ResultRow.id == result_id)
        )
        return self._result(row, await self._cipher()) if row is not None else None

    async def results(
        self, tenant_id: UUID, contact_id: UUID, *, limit: int, offset: int
    ) -> tuple[builtins.list[Result], int]:
        where = [ResultRow.tenant_id == tenant_id, ResultRow.contact_id == contact_id]
        total = await self._session.scalar(
            select(func.count()).select_from(ResultRow).where(*where)
        )
        rows = await self._session.scalars(
            select(ResultRow)
            .where(*where)
            .order_by(ResultRow.created_at.desc(), ResultRow.id)
            .limit(limit)
            .offset(offset)
        )
        cipher = await self._cipher()
        return [self._result(r, cipher) for r in rows], int(total or 0)

    async def add_ack(self, ack: AckRecord) -> None:
        cipher = await self._cipher()
        self._session.add(
            AckRow(
                id=ack.id,
                tenant_id=ack.tenant_id,
                connection_id=ack.connection_id,
                direction=ack.direction,
                message_id=ack.message_id,
                code=ack.code,
                control_id=ack.control_id,
                text=ack.text,
                raw_sealed=cipher.seal(ack.raw, place(_ACKS, "raw", ack.id)),
                at=ack.at,
            )
        )
        await self._session.flush()

    async def acks(
        self, tenant_id: UUID, direction: MessageDirection, message_id: UUID
    ) -> builtins.list[AckRecord]:
        ack_direction: AckDirection = "out" if direction == "in" else "in"
        rows = await self._session.scalars(
            select(AckRow)
            .where(
                AckRow.tenant_id == tenant_id,
                AckRow.direction == ack_direction,
                AckRow.message_id == message_id,
            )
            .order_by(AckRow.at, AckRow.id)
        )
        cipher = await self._cipher()
        return [
            AckRecord(
                id=r.id,
                tenant_id=r.tenant_id,
                connection_id=r.connection_id,
                direction=ack_direction,
                code=r.code,
                control_id=r.control_id,
                at=r.at,
                message_id=r.message_id,
                text=r.text,
                raw=cipher.open(bytes(r.raw_sealed), place(_ACKS, "raw", r.id)),
            )
            for r in rows
        ]
