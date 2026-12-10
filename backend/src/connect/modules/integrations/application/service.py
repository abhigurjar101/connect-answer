"""The integrations use cases: connections, field maps, messages in (received, mapped,
applied, or a person's), messages out (queued, sent, failed), and the jobs that receive and
send.

Who may do it is decided before the call, by the route's permission. Every call names the
organization; a record of another organization is answered as not found. `_move_in` and
`_move_out` are the only ways a message's status changes, with a history line.

The model proposes, code decides, and here there is no model: a message is mapped by its
connection's field map and applied only through the owner modules' services. A person is
matched only when every agreed identifier is exactly the same; anything unclear (no map, a
value missing, several people or a near one on file, an owner's refusal) becomes a "Needs
you" item, never a guess. Everything one message makes is kept, or none of it. Logs carry
the message id and kind only.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import structlog

from connect.integrations.ports import (
    Hl7Endpoint,
    Hl7Transport,
    NotConnected,
    OutsideSystemError,
    PartnerFeed,
    PartnerFile,
    PartnerMessage,
)
from connect.modules.integrations.application.ports import (
    Appointments,
    ConnectionSort,
    Contacts,
    Coverage,
    Documents,
    InSort,
    IntegrationStore,
    MessageQuery,
    Orders,
    OutSort,
    Savepoint,
    WorkQueue,
)
from connect.modules.integrations.domain.hl7 import (
    Hl7Problem,
    Message,
    Party,
    acknowledge,
    parse,
    read_ack,
    refuse_unreadable,
)
from connect.modules.integrations.domain.hl7_records import (
    PREFIX,
    AppointmentOut,
    ChargesOut,
    PersonOut,
    ResultFacts,
    adt_message,
    dft_message,
    kind_of,
    oru_message,
    read_appointment,
    read_person,
    read_results,
    siu_message,
    taken,
)
from connect.modules.integrations.domain.mapping import (
    FieldMap,
    Mapped,
    MappingProblem,
    Rule,
    check_rules,
    map_payload,
)
from connect.modules.integrations.domain.records import (
    CONNECTION_KINDS,
    DEFAULT_MATCH,
    DIRECTIONS,
    IN_STATUSES,
    MAX_NAME,
    OUT_STATUSES,
    Connection,
    Direction,
    InboundMessage,
    InStatus,
    Link,
    LinkKind,
    MessageDirection,
    MessageMove,
    Origin,
    OutboundMessage,
    OutStatus,
    check_in_move,
    check_out_move,
    clean_adapter,
    clean_external_id,
    clean_kind,
    clean_match_on,
    clean_secret_ref,
    clean_settings,
    clean_subscriptions,
    clean_text,
    one_of,
)
from connect.modules.integrations.domain.results import (
    HL7_ADAPTER,
    AckDirection,
    AckRecord,
    Hl7Settings,
    Result,
    clean_result,
    hl7_settings,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
)
from connect.platform.common.time import utcnow

log = structlog.get_logger(__name__)

MAX_PAGE = 200
RECEIVE_BATCH = 100
RECEIVE_BATCHES = 5
"""At most this many batches per connection and run; the rest come next run."""
WORK_BATCH = 200
SEND_BATCH = 100
MAX_SEND_ATTEMPTS = 5
MAX_FILE_ATTEMPTS = 5
FIRST_WAIT = timedelta(minutes=5)
"""The wait after the first failed try; it doubles after each."""
NEEDS_YOU = "integrations_needs_you"
"""The kind of "Needs you" item integrations raises."""
ORDER_STATUS = "order.status"
NEAR_MATCH: tuple[str, ...] = ("last_name", "dob")
"""A person on file with the same last name and birth date but not every identifier the
same is close: a person decides."""
HL7_ADT, HL7_SIU, HL7_ORU, HL7_DFT = "hl7.adt", "hl7.siu", "hl7.oru", "hl7.dft"
RESULTS_PAGE = 100

_applying_from: ContextVar[UUID | None] = ContextVar("integrations_applying_from", default=None)
"""The connection whose message is being applied: a change it makes is not sent back to
it."""


class _NeedsPerson(Exception):
    """Why a message waits for a person, in words without its values."""


class _NotYet(Exception):
    """The outside system did not answer; the message is tried again later."""


@dataclass(frozen=True, slots=True)
class ConnectionDraft:
    name: str
    kind: str
    direction: str
    active: bool = False
    adapter: str = "fake"
    settings: Mapping[str, object] = field(default_factory=dict[str, object])
    secret_ref: str = ""
    subscriptions: Sequence[str] = ()
    match_on: Sequence[str] = DEFAULT_MATCH


def _page(limit: int, offset: int) -> tuple[int, int]:
    return max(1, min(limit, MAX_PAGE)), max(0, offset)


def _plain(value: object, depth: int = 0) -> Any:
    """A payload as plain structured data: text, numbers, true or false, lists and objects
    with text names, at most 10 deep."""
    if depth > 10:
        raise ValidationError("a payload is at most 10 levels deep")
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, Mapping):
        found: dict[str, Any] = {}
        for key, item in value.items():  # pyright: ignore[reportUnknownVariableType]
            if not isinstance(key, str):
                raise ValidationError("a payload's names are text")
            found[key] = _plain(item, depth + 1)
        return found
    if isinstance(value, list | tuple):
        return [_plain(item, depth + 1) for item in value]  # pyright: ignore
    raise ValidationError("a payload is plain structured data")


class IntegrationService:
    def __init__(
        self,
        store: IntegrationStore,
        *,
        contacts: Contacts | None = None,
        orders: Orders | None = None,
        documents: Documents | None = None,
        coverage: Coverage | None = None,
        queue: WorkQueue | None = None,
        feeds: Mapping[str, PartnerFeed] | None = None,
        savepoint: Savepoint | None = None,
        appointments: Appointments | None = None,
        hl7: Hl7Transport | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._contacts = contacts
        self._orders = orders
        self._documents = documents
        self._coverage = coverage
        self._queue = queue
        self._feeds: Mapping[str, PartnerFeed] = feeds or {}
        self._savepoint = savepoint
        self._appointments = appointments
        self._hl7 = hl7
        self._now = now
        self._new_id = new_id

    def connected(self, connection: Connection) -> bool:
        """Whether an adapter for this connection is wired here."""
        if connection.adapter == HL7_ADAPTER:
            return self._hl7 is not None
        return connection.adapter in self._feeds

    def _point(self) -> AbstractAsyncContextManager[object]:
        return self._savepoint() if self._savepoint is not None else nullcontext()

    # ---- connections -------------------------------------------------------------------

    async def connection(self, tenant_id: UUID, connection_id: UUID) -> Connection:
        found = await self._store.get_connection(tenant_id, connection_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that connection is not in your records")
        return found

    async def connections(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        active: bool | None = None,
        direction: Direction | None = None,
        sort: ConnectionSort = "name",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Connection], int]:
        limit, offset = _page(limit, offset)
        return await self._store.connections(
            tenant_id,
            q=" ".join(q.split())[:80],
            active=active,
            direction=direction,
            sort=sort,
            limit=limit,
            offset=offset,
        )

    def _cleaned(self, draft: ConnectionDraft) -> dict[str, Any]:
        if clean_adapter(draft.adapter) == HL7_ADAPTER:
            hl7_settings(clean_settings(draft.settings))
        return {
            "name": clean_text(draft.name, limit=MAX_NAME, what="a name", required=True),
            "kind": one_of(draft.kind, CONNECTION_KINDS, "a kind of connection"),
            "direction": one_of(draft.direction, DIRECTIONS, "a direction"),
            "active": bool(draft.active),
            "adapter": clean_adapter(draft.adapter),
            "settings": clean_settings(draft.settings),
            "secret_ref": clean_secret_ref(draft.secret_ref),
            "subscriptions": clean_subscriptions(draft.subscriptions),
            "match_on": clean_match_on(draft.match_on),
        }

    async def add_connection(self, tenant_id: UUID, by: UUID, draft: ConnectionDraft) -> Connection:
        now = self._now()
        connection = Connection(
            id=self._new_id(),
            tenant_id=tenant_id,
            created_at=now,
            updated_at=now,
            created_by=by,
            updated_by=by,
            **self._cleaned(draft),
        )
        await self._store.add_connection(connection)
        return connection

    async def change_connection(
        self, tenant_id: UUID, by: UUID, connection_id: UUID, draft: ConnectionDraft
    ) -> Connection:
        """Where receiving stands, when it last ran and its last error stay as they were."""
        found = await self.connection(tenant_id, connection_id)
        changed = replace(found, **self._cleaned(draft), updated_at=self._now(), updated_by=by)
        await self._store.save_connection(changed)
        return changed

    # ---- field maps ---------------------------------------------------------------------

    async def add_map(
        self,
        tenant_id: UUID,
        by: UUID,
        connection_id: UUID,
        kind: str,
        rules: Sequence[Rule],
        note: str = "",
    ) -> FieldMap:
        """A new version of the connection's map for this kind. Earlier versions stay, and a
        message keeps the version it was mapped with."""
        connection = await self.connection(tenant_id, connection_id)
        cleaned_kind = clean_kind(kind)
        current = await self._store.current_map(tenant_id, connection.id, cleaned_kind)
        field_map = FieldMap(
            id=self._new_id(),
            tenant_id=tenant_id,
            connection_id=connection.id,
            kind=cleaned_kind,
            version=(current.version if current else 0) + 1,
            rules=check_rules(rules),
            created_at=self._now(),
            created_by=by,
            note=clean_text(note, limit=500, what="a note"),
        )
        await self._store.add_map(field_map)
        return field_map

    async def maps(self, tenant_id: UUID, connection_id: UUID) -> list[FieldMap]:
        connection = await self.connection(tenant_id, connection_id)
        return await self._store.map_kinds(tenant_id, connection.id)

    async def map_versions(self, tenant_id: UUID, connection_id: UUID, kind: str) -> list[FieldMap]:
        connection = await self.connection(tenant_id, connection_id)
        return await self._store.map_versions(tenant_id, connection.id, clean_kind(kind))

    # ---- lists ---------------------------------------------------------------------------

    def _query(
        self,
        *,
        q: str,
        statuses: Sequence[str],
        allowed: tuple[str, ...],
        connection_id: UUID | None,
        since: datetime | None,
        until: datetime | None,
        sort: str,
        limit: int,
        offset: int,
    ) -> MessageQuery:
        if since is not None and until is not None and until < since:
            raise ValidationError("the end of the dates is before their start")
        for status in statuses:
            one_of(status, allowed, "a message status")
        limit, offset = _page(limit, offset)
        return MessageQuery(
            q=" ".join(q.split())[:80],
            statuses=tuple(statuses),
            connection_id=connection_id,
            since=since,
            until=until,
            sort=sort,
            limit=limit,
            offset=offset,
        )

    async def inbound(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        statuses: Sequence[InStatus] = (),
        connection_id: UUID | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        sort: InSort = "-received_at",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[InboundMessage], int]:
        query = self._query(
            q=q,
            statuses=statuses,
            allowed=IN_STATUSES,
            connection_id=connection_id,
            since=since,
            until=until,
            sort=sort,
            limit=limit,
            offset=offset,
        )
        return await self._store.inbound(tenant_id, query)

    async def outbound(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        statuses: Sequence[OutStatus] = (),
        connection_id: UUID | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        sort: OutSort = "-created_at",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[OutboundMessage], int]:
        query = self._query(
            q=q,
            statuses=statuses,
            allowed=OUT_STATUSES,
            connection_id=connection_id,
            since=since,
            until=until,
            sort=sort,
            limit=limit,
            offset=offset,
        )
        return await self._store.outbound(tenant_id, query)

    async def inbound_message(self, tenant_id: UUID, message_id: UUID) -> InboundMessage:
        found = await self._store.get_inbound(tenant_id, message_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that message is not in your records")
        return found

    async def outbound_message(self, tenant_id: UUID, message_id: UUID) -> OutboundMessage:
        found = await self._store.get_outbound(tenant_id, message_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that message is not in your records")
        return found

    async def history(
        self, tenant_id: UUID, direction: MessageDirection, message_id: UUID
    ) -> list[MessageMove]:
        if direction == "in":
            await self.inbound_message(tenant_id, message_id)
        else:
            await self.outbound_message(tenant_id, message_id)
        return await self._store.moves(tenant_id, direction, message_id)

    # ---- moves ---------------------------------------------------------------------------

    async def _history(
        self,
        tenant_id: UUID,
        direction: MessageDirection,
        message_id: UUID,
        from_status: str | None,
        to_status: str,
        *,
        origin: Origin,
        by: UUID | None,
        reason: str,
    ) -> None:
        await self._store.add_move(
            MessageMove(
                id=self._new_id(),
                tenant_id=tenant_id,
                message_id=message_id,
                direction=direction,
                from_status=from_status,
                to_status=to_status,
                at=self._now(),
                origin=origin,
                by_user=by,
                reason=reason,
            )
        )

    async def _move_in(
        self,
        message: InboundMessage,
        to: InStatus,
        *,
        origin: Origin = "system",
        by: UUID | None = None,
        reason: str = "",
        changed: InboundMessage | None = None,
    ) -> InboundMessage:
        cleaned = check_in_move(message.status, to, reason, origin=origin)
        moved = replace(
            changed or message, status=to, status_reason=cleaned, updated_at=self._now()
        )
        await self._store.save_inbound(moved)
        await self._history(
            message.tenant_id,
            "in",
            message.id,
            message.status,
            to,
            origin=origin,
            by=by,
            reason=cleaned,
        )
        log.info("integrations.message_moved", message_id=str(message.id), kind=message.kind)
        return moved

    async def _move_out(
        self,
        message: OutboundMessage,
        to: OutStatus,
        *,
        origin: Origin = "system",
        by: UUID | None = None,
        reason: str = "",
        changed: OutboundMessage | None = None,
    ) -> OutboundMessage:
        cleaned = check_out_move(message.status, to, reason)
        moved = replace(
            changed or message, status=to, status_reason=cleaned, updated_at=self._now()
        )
        await self._store.save_outbound(moved)
        await self._history(
            message.tenant_id,
            "out",
            message.id,
            message.status,
            to,
            origin=origin,
            by=by,
            reason=cleaned,
        )
        log.info("integrations.message_moved", message_id=str(message.id), kind=message.kind)
        return moved

    # ---- messages in ---------------------------------------------------------------------

    async def take(self, tenant_id: UUID, connection: Connection, message: PartnerMessage) -> bool:
        """Keep one message the outside system sent, once per external id. False: it was
        kept before, and nothing changes."""
        now = self._now()
        kept = InboundMessage(
            id=self._new_id(),
            tenant_id=tenant_id,
            connection_id=connection.id,
            kind=clean_kind(message.kind),
            external_id=clean_external_id(message.external_id),
            payload=_plain(message.payload),
            status="received",
            sent_at=message.at,
            received_at=now,
            updated_at=now,
        )
        added = await self._store.add_inbound(kept)
        if added:
            await self._history(
                tenant_id, "in", kept.id, None, "received", origin="system", by=None, reason=""
            )
        return added

    async def receive(self, tenant_id: UUID) -> int:
        """Ask each active connection that sends to the client for what is new, keep each
        message once, and work what was kept. Returns how many messages were new."""
        kept = 0
        for connection in await self._store.active_connections(tenant_id):
            feed = self._feeds.get(connection.adapter)
            if not connection.inbound or feed is None:
                continue
            cursor, error = connection.cursor, ""
            try:
                for _ in range(RECEIVE_BATCHES):
                    batch = await asyncio.to_thread(
                        feed.receive,
                        connection=str(connection.id),
                        after=cursor,
                        limit=RECEIVE_BATCH,
                    )
                    for message in batch.messages:
                        try:
                            kept += await self.take(tenant_id, connection, message)
                        except ValidationError as problem:
                            log.info("integrations.message_refused", kind=message.kind[:60])
                            error = str(problem)
                    cursor = batch.cursor
                    if len(batch.messages) < RECEIVE_BATCH:
                        break
            except OutsideSystemError:
                error = "the outside system did not answer"
            await self._store.save_connection(
                replace(connection, cursor=cursor, received_at=self._now(), last_error=error)
            )
        await self.work(tenant_id)
        return kept

    async def work(self, tenant_id: UUID) -> int:
        """Map and apply the messages received or mapped. Returns how many were worked."""
        worked = 0
        for message_id in await self._store.inbound_to_work(tenant_id, limit=WORK_BATCH):
            await self.process(tenant_id, message_id)
            worked += 1
        return worked

    async def _locked_in(self, tenant_id: UUID, message_id: UUID) -> InboundMessage:
        found = await self._store.lock_inbound(tenant_id, message_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that message is not in your records")
        return found

    async def _map(self, message: InboundMessage) -> tuple[FieldMap | None, str]:
        versions = await self._store.map_versions(
            message.tenant_id, message.connection_id, message.kind
        )
        if not versions:
            return None, f"there is no field map for {message.kind} messages"
        if message.status == "mapped":
            for found in versions:
                if found.version == message.map_version:
                    return found, ""
        return versions[0], ""

    async def process(self, tenant_id: UUID, message_id: UUID) -> InboundMessage:
        """Map a received message by its connection's current field map and apply it
        through the owner modules. Anything unclear waits for a person."""
        message = await self._locked_in(tenant_id, message_id)
        if message.status not in ("received", "mapped"):
            return message
        connection = await self.connection(tenant_id, message.connection_id)
        if message.kind.startswith(PREFIX):
            return await self._process_hl7(message, connection)
        field_map, problem = await self._map(message)
        if field_map is None:
            return await self._needs(message, connection, problem)
        try:
            mapped = map_payload(field_map.rules, message.payload)
        except MappingProblem as found:
            return await self._needs(message, connection, str(found))
        if message.status == "received":
            message = await self._move_in(
                message,
                "mapped",
                reason=f"field map version {field_map.version}",
                changed=replace(message, map_version=field_map.version),
            )
        try:
            file = await self._file(connection, mapped)
        except _NotYet:
            return await self._wait(message, connection)
        except _NeedsPerson as found:
            return await self._needs(message, connection, str(found))
        try:
            async with self._point():
                records = await self._apply(message, connection, mapped, file)
        except OutsideSystemError:
            return await self._wait(message, connection)
        except (_NeedsPerson, ValidationError, ConflictError, NotFoundError) as found:
            return await self._needs(message, connection, str(found))
        return await self._applied(message, records)

    async def _applied(self, message: InboundMessage, records: dict[str, str]) -> InboundMessage:
        applied = await self._move_in(
            message,
            "applied",
            changed=replace(message, records=records, work_item_id=None, attempts=0),
        )
        if message.work_item_id is not None and self._queue is not None:
            await self._queue.settle(
                message.tenant_id, message.work_item_id, resolved=True, words="applied"
            )
        return applied

    async def _wait(self, message: InboundMessage, connection: Connection) -> InboundMessage:
        attempts = message.attempts + 1
        if attempts >= MAX_FILE_ATTEMPTS:
            return await self._needs(
                message,
                connection,
                f"the file could not be fetched or kept after {MAX_FILE_ATTEMPTS} tries",
            )
        waiting = replace(
            message,
            attempts=attempts,
            status_reason="the file could not be fetched or kept yet; it is tried again",
            updated_at=self._now(),
        )
        await self._store.save_inbound(waiting)
        return waiting

    async def _file(self, connection: Connection, mapped: Mapped) -> PartnerFile | None:
        if not mapped.has("document"):
            return None
        if self._documents is None:
            raise _NeedsPerson("files are not taken here")
        feed = self._feeds.get(connection.adapter)
        if feed is None:
            raise _NotYet()
        reference = str(mapped.group("document")["reference"])
        try:
            return await asyncio.to_thread(
                feed.file, connection=str(connection.id), reference=reference
            )
        except OutsideSystemError:
            raise _NotYet() from None

    async def _needs(
        self, message: InboundMessage, connection: Connection, reason: str
    ) -> InboundMessage:
        item = message.work_item_id
        words = reason[:400]
        if item is None and self._queue is not None:
            item = await self._queue.raise_item(message, connection, words)
        log.info("integrations.needs_person", message_id=str(message.id), kind=message.kind)
        return await self._move_in(
            message, "needs_person", reason=words, changed=replace(message, work_item_id=item)
        )

    async def _apply(
        self,
        message: InboundMessage,
        connection: Connection,
        mapped: Mapped,
        file: PartnerFile | None,
    ) -> dict[str, str]:
        if not mapped.groups:
            raise _NeedsPerson("the field map gives nothing to make from the message")
        if not mapped.has("contact") and not (
            message.resolved_contact_id is not None or message.create_contact
        ):
            raise _NeedsPerson("the message names no person")
        tenant_id = message.tenant_id
        records: dict[str, str] = {}
        contact_id = await self._contact(message, connection, mapped.group("contact"))
        records["contact"] = str(contact_id)
        if mapped.has("policy"):
            if self._coverage is None:
                raise _NeedsPerson("policies are not taken here")
            values = {k: str(v) for k, v in mapped.group("policy").items()}
            records["policy"] = str(await self._coverage.add_policy(tenant_id, contact_id, values))
        order_id: UUID | None = None
        if mapped.has("order"):
            order_id = await self._order(message, connection, contact_id, mapped.group("order"))
            records["order"] = str(order_id)
        if file is not None and self._documents is not None:
            values = mapped.group("document")
            owner_type, owner_id = ("order", order_id) if order_id else ("contact", contact_id)
            records["document"] = str(
                await self._documents.attach(
                    tenant_id,
                    owner_type=owner_type,
                    owner_id=owner_id,
                    kind=str(values.get("kind", "")),
                    title=str(values.get("title", "")) or file.name or message.kind,
                    file=file,
                )
            )
        return records

    async def _link(
        self, message: InboundMessage, kind: LinkKind, external_id: str, record_id: UUID
    ) -> None:
        await self._store.add_link(
            Link(
                tenant_id=message.tenant_id,
                connection_id=message.connection_id,
                kind=kind,
                external_id=external_id,
                record_id=record_id,
                created_at=self._now(),
            )
        )

    async def _contact(
        self,
        message: InboundMessage,
        connection: Connection,
        values: Mapping[str, Any],
        *,
        confirm: bool = False,
    ) -> UUID:
        """`confirm`: a person on file matched by identifiers only (not yet by the
        connection's own id) is confirmed by a person first."""
        if self._contacts is None:
            raise _NeedsPerson("people are not taken here")
        tenant_id = message.tenant_id
        text = {k: str(v) for k, v in values.items()}
        external = text.pop("external_id", "")
        if message.resolved_contact_id is not None:
            if not await self._contacts.exists(tenant_id, message.resolved_contact_id):
                raise _NeedsPerson("the person chosen is no longer on file")
            chosen = message.resolved_contact_id
        elif message.create_contact:
            chosen = await self._add_contact(tenant_id, text, anyway=True)
        else:
            if external:
                linked = await self._store.find_link(tenant_id, connection.id, "contact", external)
                if linked is not None and await self._contacts.exists(tenant_id, linked):
                    return linked
            missing = [name for name in connection.match_on if not text.get(name)]
            if missing:
                raise _NeedsPerson(
                    "the message lacks the "
                    + ", ".join(m.replace("_", " ") for m in missing)
                    + " to match the person"
                )
            found = await self._contacts.matching(tenant_id, text, connection.match_on)
            if len(found) > 1:
                raise _NeedsPerson("more than one person on file matches")
            if found and confirm:
                raise _NeedsPerson(
                    "a person on file matches: a person confirms it is the same one before"
                    " anything is applied"
                )
            if found:
                chosen = found[0]
            else:
                near = await self._contacts.matching(tenant_id, text, NEAR_MATCH)
                if near:
                    raise _NeedsPerson(
                        "a person on file has the same last name and birth date but not"
                        " every identifier the same"
                    )
                chosen = await self._add_contact(tenant_id, text, anyway=False)
        if (
            external
            and await self._store.find_link(tenant_id, connection.id, "contact", external) is None
        ):
            await self._link(message, "contact", external, chosen)
        return chosen

    async def _add_contact(
        self, tenant_id: UUID, values: Mapping[str, str], *, anyway: bool
    ) -> UUID:
        if self._contacts is None:
            raise _NeedsPerson("people are not taken here")
        if not values.get("first_name") or not values.get("last_name"):
            raise _NeedsPerson("the message has no first and last name to add the person")
        return await self._contacts.add(tenant_id, values, anyway=anyway)

    async def _order(
        self,
        message: InboundMessage,
        connection: Connection,
        contact_id: UUID,
        values: Mapping[str, Any],
    ) -> UUID:
        if self._orders is None:
            raise _NeedsPerson("orders are not taken here")
        external = str(values.get("external_id", ""))
        if external:
            linked = await self._store.find_link(
                message.tenant_id, connection.id, "order", external
            )
            if linked is not None:
                return linked
        fields = {k: v for k, v in values.items() if k not in ("items", "external_id")}
        order_id = await self._orders.add_draft(
            message.tenant_id, contact_id, fields, tuple(values.get("items", ()))
        )
        if external:
            await self._link(message, "order", external, order_id)
        return order_id

    async def retry_inbound(self, tenant_id: UUID, by: UUID, message_id: UUID) -> InboundMessage:
        """A person sends a message that needs a person, or was rejected, through again."""
        message = await self._locked_in(tenant_id, message_id)
        await self._move_in(
            message,
            "received",
            origin="person",
            by=by,
            reason="tried again by a person",
            changed=replace(message, attempts=0),
        )
        return await self.process(tenant_id, message_id)

    async def resolve(
        self,
        tenant_id: UUID,
        by: UUID,
        message_id: UUID,
        *,
        contact_id: UUID | None = None,
        create_contact: bool = False,
    ) -> InboundMessage:
        """A person decides who the message is about: a contact on file, or a new one. The
        message is then applied with that choice."""
        if (contact_id is None) == (not create_contact):
            raise ValidationError("choose a person on file or to add a new one")
        message = await self._locked_in(tenant_id, message_id)
        if message.status != "needs_person":
            raise ConflictError("only a message that needs a person is resolved")
        if contact_id is not None and (
            self._contacts is None or not await self._contacts.exists(tenant_id, contact_id)
        ):
            raise ValidationError("that contact is not in your records")
        await self._move_in(
            message,
            "received",
            origin="person",
            by=by,
            reason="a person chose a contact on file"
            if contact_id is not None
            else "a person chose to add a new contact",
            changed=replace(
                message, resolved_contact_id=contact_id, create_contact=create_contact, attempts=0
            ),
        )
        return await self.process(tenant_id, message_id)

    async def reject_inbound(
        self, tenant_id: UUID, by: UUID, message_id: UUID, reason: str
    ) -> InboundMessage:
        message = await self._locked_in(tenant_id, message_id)
        rejected = await self._move_in(
            message,
            "rejected",
            origin="person",
            by=by,
            reason=reason,
            changed=replace(message, work_item_id=None),
        )
        if message.work_item_id is not None and self._queue is not None:
            await self._queue.settle(
                tenant_id, message.work_item_id, resolved=False, words="rejected"
            )
        return rejected

    # ---- messages out --------------------------------------------------------------------

    async def queue(
        self,
        tenant_id: UUID,
        connection: Connection,
        *,
        kind: str,
        external_id: str,
        payload: Mapping[str, object],
        record_type: str = "",
        record_id: UUID | None = None,
    ) -> bool:
        """Queue one message for a connection, once per external id."""
        if not connection.outbound:
            raise ValidationError("the connection does not send to the outside system")
        now = self._now()
        message = OutboundMessage(
            id=self._new_id(),
            tenant_id=tenant_id,
            connection_id=connection.id,
            kind=clean_kind(kind),
            external_id=clean_external_id(external_id),
            payload=_plain(payload),
            status="queued",
            created_at=now,
            updated_at=now,
            next_attempt_at=now,
            record_type=record_type,
            record_id=record_id,
        )
        added = await self._store.add_outbound(message)
        if added:
            await self._history(
                tenant_id, "out", message.id, None, "queued", origin="system", by=None, reason=""
            )
        return added

    async def order_moved(
        self,
        tenant_id: UUID,
        *,
        order_id: UUID,
        number: str,
        from_status: str,
        to_status: str,
        at: datetime,
    ) -> int:
        """An order's status changed: queue it for each active connection that asked for
        order status changes and sent that order in. Returns how many were queued."""
        asked = [
            c
            for c in await self._store.active_connections(tenant_id)
            if c.outbound and ORDER_STATUS in c.subscriptions
        ]
        if not asked:
            return 0
        known = await self._store.links_to(tenant_id, "order", order_id, [c.id for c in asked])
        queued = 0
        for connection in asked:
            partner_id = known.get(connection.id)
            if partner_id is None:
                continue
            queued += await self.queue(
                tenant_id,
                connection,
                kind=ORDER_STATUS,
                external_id=f"order-status:{order_id}:{to_status}:{at.isoformat()}",
                payload={
                    "order_number": number,
                    "partner_order_id": partner_id,
                    "status": to_status,
                    "previous_status": from_status,
                    "changed_at": at.isoformat(),
                },
                record_type="order",
                record_id=order_id,
            )
        return queued

    async def send_due(self, tenant_id: UUID) -> int:
        """Send each queued message whose try is due. Returns how many were sent."""
        sent = 0
        now = self._now()
        for message_id in await self._store.outbound_due(tenant_id, now, limit=SEND_BATCH):
            after = await self._send(tenant_id, message_id)
            sent += after.status == "sent"
        return sent

    async def _send(self, tenant_id: UUID, message_id: UUID) -> OutboundMessage:
        message = await self._store.lock_outbound(tenant_id, message_id)
        if message is None or message.tenant_id != tenant_id:
            raise NotFoundError("that message is not in your records")
        if message.status != "queued":
            return message
        connection = await self.connection(tenant_id, message.connection_id)
        if connection.adapter == HL7_ADAPTER:
            return await self._send_hl7(message, connection)
        feed = self._feeds.get(connection.adapter)
        now = self._now()
        attempts = message.attempts + 1
        error = ""
        if feed is None:
            error = "no adapter for this connection is connected here"
        elif not connection.active:
            error = "the connection is off"
        else:
            try:
                outcome = await asyncio.to_thread(
                    feed.send,
                    connection=str(connection.id),
                    message=PartnerMessage(
                        kind=message.kind,
                        external_id=message.external_id,
                        payload=message.payload,
                        at=message.created_at,
                    ),
                )
            except OutsideSystemError:
                error = "the outside system did not answer"
            else:
                tried = replace(
                    message,
                    attempts=attempts,
                    last_attempt_at=now,
                    last_error="" if outcome.accepted else outcome.detail[:300],
                    partner_reference=outcome.reference[:200],
                )
                if outcome.accepted:
                    return await self._move_out(
                        message, "sent", changed=replace(tried, sent_at=now)
                    )
                return await self._move_out(
                    message,
                    "failed",
                    reason=f"refused by the outside system: {outcome.detail[:200]}",
                    changed=tried,
                )
        return await self._later(message, error)

    async def _later(
        self, message: OutboundMessage, error: str, *, ack_code: str | None = None
    ) -> OutboundMessage:
        """No answer: tried again after the wait, or failed after the last try."""
        now = self._now()
        attempts = message.attempts + 1
        tried = replace(
            message,
            attempts=attempts,
            last_attempt_at=now,
            last_error=error,
            next_attempt_at=now + FIRST_WAIT * (2 ** (attempts - 1)),
            updated_at=now,
            ack_code=message.ack_code if ack_code is None else ack_code,
        )
        if attempts >= MAX_SEND_ATTEMPTS:
            return await self._move_out(
                message, "failed", reason=f"{error} after {attempts} tries", changed=tried
            )
        await self._store.save_outbound(tried)
        return tried

    async def retry_outbound(self, tenant_id: UUID, by: UUID, message_id: UUID) -> OutboundMessage:
        """A person sends a failed message again, from its first try."""
        message = await self._store.lock_outbound(tenant_id, message_id)
        if message is None or message.tenant_id != tenant_id:
            raise NotFoundError("that message is not in your records")
        return await self._move_out(
            message,
            "queued",
            origin="person",
            by=by,
            reason="sent again by a person",
            changed=replace(message, attempts=0, next_attempt_at=self._now(), last_error=""),
        )

    # ---- HL7 version 2: messages in ------------------------------------------------------

    async def connections_listening(self, tenant_id: UUID) -> list[Connection]:
        """The active HL7 connections that take messages (the listener's)."""
        return [
            c
            for c in await self._store.active_connections(tenant_id)
            if c.adapter == HL7_ADAPTER and c.inbound
        ]

    def _control(self) -> str:
        """A control id for a message or an acknowledgement the client sends."""
        return "C" + self._new_id().hex[:19].upper()

    async def _ack(
        self,
        connection: Connection,
        direction: AckDirection,
        *,
        code: str,
        control_id: str,
        text: str,
        raw: str,
        message_id: UUID | None,
    ) -> None:
        await self._store.add_ack(
            AckRecord(
                id=self._new_id(),
                tenant_id=connection.tenant_id,
                connection_id=connection.id,
                direction=direction,
                code=code,
                control_id=control_id[:199],
                at=self._now(),
                message_id=message_id,
                text=text[:300],
                raw=raw,
            )
        )

    async def accept_hl7(self, tenant_id: UUID, connection_id: UUID, raw: str) -> str:
        """Keep one HL7 message a partner sent, once per control id, and give back the
        acknowledgement to send: `AA` once it is kept (applying it comes after, and
        anything unclear then goes to a person), `AR` for text that is not a message, a
        connection that does not take messages, or a kind the client does not take."""
        connection = await self.connection(tenant_id, connection_id)
        now = self._now()
        control = self._control()
        if connection.adapter != HL7_ADAPTER or not connection.active or not connection.inbound:
            words = "this connection does not take messages"
            answer = refuse_unreadable(raw, control_id=control, at=now, text=words)
            await self._ack(
                connection,
                "out",
                code="AR",
                control_id="",
                text=words,
                raw=answer,
                message_id=None,
            )
            return answer
        try:
            message = parse(raw)
            if not message.control_id:
                raise Hl7Problem("the message has no control id (MSH-10)")
        except Hl7Problem as problem:
            answer = refuse_unreadable(raw, control_id=control, at=now, text=str(problem))
            await self._ack(
                connection,
                "out",
                code="AR",
                control_id="",
                text=str(problem),
                raw=answer,
                message_id=None,
            )
            log.info("integrations.hl7_unreadable", connection_id=str(connection.id))
            return answer
        kind = kind_of(message)
        await self.take(
            tenant_id,
            connection,
            PartnerMessage(
                kind=kind,
                external_id=message.control_id[:200],
                payload={
                    "hl7": message.encode(),
                    "type": f"{message.message_type}^{message.trigger}",
                    "control_id": message.control_id,
                    "version": message.version,
                },
                at=message.sent_at or now,
            ),
        )
        kept = await self._store.inbound_by_external(
            tenant_id, connection.id, message.control_id[:200]
        )
        code: Any = "AA"
        words = ""
        if not taken(message):
            code = "AR"
            words = f"{message.message_type}^{message.trigger} messages are not taken"
            if kept is not None and kept.status in ("received", "mapped"):
                kept = await self._move_in(kept, "rejected", reason=words)
        answer = acknowledge(message, code, control_id=control, at=now, text=words)
        if kept is not None:
            kept = replace(kept, ack_code=code)
            await self._store.save_inbound(kept)
        await self._ack(
            connection,
            "out",
            code=code,
            control_id=message.control_id,
            text=words,
            raw=answer,
            message_id=kept.id if kept else None,
        )
        log.info("integrations.hl7_taken", connection_id=str(connection.id), kind=kind)
        return answer

    async def accepted_id(self, tenant_id: UUID, connection_id: UUID, raw: str) -> UUID | None:
        """The message in kept for this text, to work it at once after it is kept."""
        try:
            control = parse(raw).control_id
        except Hl7Problem:
            return None
        found = await self._store.inbound_by_external(tenant_id, connection_id, control[:200])
        return found.id if found is not None else None

    async def _process_hl7(self, message: InboundMessage, connection: Connection) -> InboundMessage:
        try:
            parsed = parse(str(message.payload.get("hl7", "")))
        except Hl7Problem as problem:
            return await self._needs(message, connection, f"the message cannot be read: {problem}")
        if not taken(parsed):
            return await self._needs(
                message,
                connection,
                f"{parsed.message_type}^{parsed.trigger} messages are not taken",
            )
        try:
            settings = hl7_settings(connection.settings)
        except ValidationError as problem:
            return await self._needs(message, connection, str(problem))
        if message.status == "received":
            message = await self._move_in(
                message, "mapped", reason=f"read as HL7 {parsed.version or 'v2'}"
            )
        token = _applying_from.set(connection.id)
        try:
            async with self._point():
                records = await self._apply_hl7(message, connection, parsed, settings)
        except OutsideSystemError:
            return await self._wait(message, connection)
        except (_NeedsPerson, ValidationError, ConflictError, NotFoundError) as found:
            return await self._needs(message, connection, str(found))
        finally:
            _applying_from.reset(token)
        return await self._applied(message, records)

    async def _apply_hl7(
        self,
        message: InboundMessage,
        connection: Connection,
        parsed: Message,
        settings: Hl7Settings,
    ) -> dict[str, str]:
        person = read_person(parsed)
        if not person and message.resolved_contact_id is None:
            raise _NeedsPerson("the message names no patient (PID)")
        contact_id = await self._contact(
            message, connection, person, confirm=settings.confirm_matches
        )
        records = {"contact": str(contact_id)}
        kind = parsed.message_type
        if kind == "ADT":
            await self._hl7_person(message, contact_id, person, settings)
        elif kind == "SIU":
            appointment = await self._hl7_appointment(
                message, connection, contact_id, parsed, settings
            )
            if appointment is not None:
                records["appointment"] = str(appointment)
        elif kind == "ORU":
            kept = await self._hl7_results(message, connection, contact_id, parsed, settings)
            records["result"] = str(kept[0])
            if len(kept) > 1:
                records["results"] = ",".join(str(k) for k in kept)
        return records

    async def _hl7_person(
        self,
        message: InboundMessage,
        contact_id: UUID,
        person: Mapping[str, str],
        settings: Hl7Settings,
    ) -> None:
        """A person's details from the feed: only the fields the message gives and that
        differ, through contacts' own change; nothing is emptied."""
        if self._contacts is None:
            raise _NeedsPerson("people are not taken here")
        values = {k: v for k, v in person.items() if k != "external_id" and v}
        changed = await self._contacts.differs(message.tenant_id, contact_id, values)
        if not changed:
            return
        if settings.update_people == "confirm_each" and message.resolved_contact_id is None:
            raise _NeedsPerson(
                "the message changes the person's "
                + ", ".join(name.replace("_", " ") for name in changed)
                + ": a person confirms"
            )
        await self._contacts.update(message.tenant_id, contact_id, {k: values[k] for k in changed})

    async def _set_link(
        self, message: InboundMessage, kind: LinkKind, external_id: str, record_id: UUID
    ) -> None:
        await self._store.set_link(
            Link(
                tenant_id=message.tenant_id,
                connection_id=message.connection_id,
                kind=kind,
                external_id=external_id,
                record_id=record_id,
                created_at=self._now(),
            )
        )

    async def _hl7_appointment(
        self,
        message: InboundMessage,
        connection: Connection,
        contact_id: UUID,
        parsed: Message,
        settings: Hl7Settings,
    ) -> UUID | None:
        if self._appointments is None:
            raise _NeedsPerson("appointments are not taken here")
        tenant_id = message.tenant_id
        facts = read_appointment(parsed, settings.fixed_zone(self._now()))
        if not facts.external_id:
            raise _NeedsPerson("the message gives no appointment id (SCH-1 or SCH-2)")
        external = facts.external_id[:200]
        linked = await self._store.find_link(tenant_id, connection.id, "appointment", external)
        status = await self._appointments.status(tenant_id, linked) if linked is not None else None
        if linked is not None and status is None:
            raise _NeedsPerson("the appointment the partner names is no longer on file")
        moved_by = f"from {connection.name}"[:200]
        if facts.event == "S15":
            if linked is None or status in ("cancelled", "rescheduled", "done"):
                return linked
            await self._appointments.cancel(tenant_id, linked, f"cancelled {moved_by}")
            return linked
        if facts.event == "S12" and linked is not None:
            return linked
        if facts.starts_at is None:
            raise _NeedsPerson("the message gives no start time for the appointment")
        if linked is None:
            if facts.event != "S12":
                raise _NeedsPerson("the appointment to change is not on file: a person books it")
            booked = await self._appointments.book(
                tenant_id,
                contact_id=contact_id,
                starts_at=facts.starts_at,
                minutes=facts.minutes or settings.appointment_minutes,
                purpose=(facts.reason or facts.kind or f"Booked {moved_by}")[:200],
                resource_id=settings.resource_id,
                type_id=settings.appointment_type_id,
                mode=settings.appointment_mode,
            )
            await self._set_link(message, "appointment", external, booked)
            return booked
        current = await self._appointments.starts_at(tenant_id, linked)
        if current is not None and current == facts.starts_at:
            return linked
        if status in ("cancelled", "rescheduled", "done", "no_show"):
            raise _NeedsPerson(f"the appointment to move is {status.replace('_', ' ')}")
        moved = await self._appointments.reschedule(
            tenant_id, linked, starts_at=facts.starts_at, reason=f"moved {moved_by}"
        )
        await self._set_link(message, "appointment", external, moved)
        return moved

    async def _hl7_results(
        self,
        message: InboundMessage,
        connection: Connection,
        contact_id: UUID,
        parsed: Message,
        settings: Hl7Settings,
    ) -> list[UUID]:
        tenant_id = message.tenant_id
        found = read_results(parsed, settings.fixed_zone(self._now()))
        if not found:
            raise _NeedsPerson("the message has no ordered test (OBR)")
        kept: list[UUID] = []
        for facts in found:
            order_id: UUID | None = None
            for number in (facts.placer_order, facts.filler_order):
                if number and order_id is None:
                    order_id = await self._store.find_link(
                        tenant_id, connection.id, "order", number[:200]
                    )
            external = facts.external_id[:200]
            earlier = await self._store.find_link(tenant_id, connection.id, "result", external)
            result = Result(
                id=self._new_id(),
                tenant_id=tenant_id,
                contact_id=contact_id,
                status=_status(facts.status),
                facts=facts,
                source="feed",
                created_at=self._now(),
                order_id=order_id,
                connection_id=connection.id,
                inbound_id=message.id,
                replaces_id=earlier,
            )
            await self._store.add_result(result)
            await self._set_link(message, "result", external, result.id)
            await self._export_result(result)
            kept.append(result.id)
        return kept

    # ---- results ---------------------------------------------------------------------------

    async def results(
        self, tenant_id: UUID, contact_id: UUID, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[Result], int]:
        limit, offset = _page(limit, offset)
        return await self._store.results(tenant_id, contact_id, limit=limit, offset=offset)

    async def result(self, tenant_id: UUID, result_id: UUID) -> Result:
        found = await self._store.get_result(tenant_id, result_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that result is not in your records")
        return found

    async def add_result(
        self,
        tenant_id: UUID,
        by: UUID,
        contact_id: UUID,
        facts: ResultFacts,
        *,
        order_id: UUID | None = None,
        replaces_id: UUID | None = None,
    ) -> Result:
        """A person types a result. It is sent to each HL7 connection that asked for
        results."""
        if self._contacts is None or not await self._contacts.exists(tenant_id, contact_id):
            raise ValidationError("that contact is not in your records")
        if replaces_id is not None:
            earlier = await self.result(tenant_id, replaces_id)
            if earlier.contact_id != contact_id:
                raise ValidationError("a result corrects one of the same person")
        cleaned = clean_result(facts)
        result = Result(
            id=self._new_id(),
            tenant_id=tenant_id,
            contact_id=contact_id,
            status=_status(cleaned.status),
            facts=cleaned,
            source="person",
            created_at=self._now(),
            order_id=order_id,
            replaces_id=replaces_id,
            created_by=by,
        )
        await self._store.add_result(result)
        await self._export_result(result)
        return result

    async def acks(
        self, tenant_id: UUID, direction: MessageDirection, message_id: UUID
    ) -> list[AckRecord]:
        if direction == "in":
            await self.inbound_message(tenant_id, message_id)
        else:
            await self.outbound_message(tenant_id, message_id)
        return await self._store.acks(tenant_id, direction, message_id)

    # ---- HL7 version 2: messages out -----------------------------------------------------

    async def _targets(
        self, tenant_id: UUID, subscription: str
    ) -> list[tuple[Connection, Hl7Settings]]:
        """The active HL7 connections that send out and asked for this. One whose settings
        cannot be read is passed over (a person sees its last error)."""
        found: list[tuple[Connection, Hl7Settings]] = []
        source = _applying_from.get()
        for connection in await self._store.active_connections(tenant_id):
            if (
                connection.adapter != HL7_ADAPTER
                or not connection.outbound
                or subscription not in connection.subscriptions
                or connection.id == source
            ):
                continue
            try:
                found.append((connection, hl7_settings(connection.settings)))
            except ValidationError:
                log.info("integrations.hl7_settings_unreadable", connection_id=str(connection.id))
        return found

    async def _partner_ids(
        self, tenant_id: UUID, kind: LinkKind, record_id: UUID, connections: Sequence[Connection]
    ) -> dict[UUID, str]:
        if not connections:
            return {}
        return await self._store.links_to(tenant_id, kind, record_id, [c.id for c in connections])

    async def _queue_hl7(
        self,
        connection: Connection,
        *,
        kind: str,
        control_id: str,
        text: str,
        record_type: str,
        record_id: UUID,
    ) -> int:
        return int(
            await self.queue(
                connection.tenant_id,
                connection,
                kind=kind,
                external_id=control_id,
                payload={"hl7": text, "type": kind.removeprefix(PREFIX).upper()},
                record_type=record_type,
                record_id=record_id,
            )
        )

    async def contact_changed(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        values: Mapping[str, str],
        *,
        created: bool,
    ) -> int:
        """A person was added (`ADT^A04`) or changed (`ADT^A08`): queued for each HL7
        connection that asked, for a person it knows (or every person, if it says so).
        Returns how many were queued."""
        targets = await self._targets(tenant_id, HL7_ADT)
        if not targets:
            return 0
        known = await self._partner_ids(tenant_id, "contact", contact_id, [c for c, _ in targets])
        event = "A04" if created else "A08"
        queued = 0
        for connection, settings in targets:
            partner = known.get(connection.id, "")
            if settings.send_scope == "linked" and not partner:
                continue
            control = self._control()
            text = adt_message(
                Party.of(connection.settings),
                event=event,
                control_id=control,
                at=self._now(),
                person=PersonOut(str(contact_id), values, partner),
            )
            queued += await self._queue_hl7(
                connection,
                kind=f"{HL7_ADT}.{event.lower()}",
                control_id=control,
                text=text,
                record_type="contact",
                record_id=contact_id,
            )
        return queued

    async def appointment_changed(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID,
        values: Mapping[str, str],
        appointment: AppointmentOut,
        event: str,
        rescheduled_from: UUID | None = None,
    ) -> int:
        """A booking was made (`S12`), moved (`S13`), changed (`S14`) or cancelled
        (`S15`): queued for each HL7 connection that asked, for a person it knows."""
        targets = await self._targets(tenant_id, HL7_SIU)
        if not targets:
            return 0
        connections = [c for c, _ in targets]
        appointment_id = UUID(appointment.appointment_id)
        people = await self._partner_ids(tenant_id, "contact", contact_id, connections)
        bookings = await self._partner_ids(tenant_id, "appointment", appointment_id, connections)
        if rescheduled_from is not None:
            earlier = await self._partner_ids(
                tenant_id, "appointment", rescheduled_from, connections
            )
            for key, value in earlier.items():
                bookings.setdefault(key, value)
        queued = 0
        for connection, settings in targets:
            person = people.get(connection.id, "")
            booking = bookings.get(connection.id, "")
            if settings.send_scope == "linked" and not (person or booking):
                continue
            if booking and rescheduled_from is not None:
                await self._store.set_link(
                    Link(
                        tenant_id=tenant_id,
                        connection_id=connection.id,
                        kind="appointment",
                        external_id=booking,
                        record_id=appointment_id,
                        created_at=self._now(),
                    )
                )
            control = self._control()
            text = siu_message(
                Party.of(connection.settings),
                event=event,
                control_id=control,
                at=self._now(),
                appointment=replace(appointment, partner_id=booking),
                person=PersonOut(str(contact_id), values, person),
            )
            queued += await self._queue_hl7(
                connection,
                kind=f"{HL7_SIU}.{event.lower()}",
                control_id=control,
                text=text,
                record_type="appointment",
                record_id=appointment_id,
            )
        return queued

    async def _export_result(self, result: Result) -> int:
        targets = await self._targets(result.tenant_id, HL7_ORU)
        targets = [(c, s) for c, s in targets if c.id != result.connection_id]
        if not targets or self._contacts is None:
            return 0
        values = await self._contacts.values(result.tenant_id, result.contact_id)
        if values is None:
            return 0
        people = await self._partner_ids(
            result.tenant_id, "contact", result.contact_id, [c for c, _ in targets]
        )
        queued = 0
        for connection, settings in targets:
            partner = people.get(connection.id, "")
            if settings.send_scope == "linked" and not partner:
                continue
            control = self._control()
            text = oru_message(
                Party.of(connection.settings),
                control_id=control,
                at=self._now(),
                result=result.facts,
                result_id=str(result.id),
                person=PersonOut(str(result.contact_id), values, partner),
            )
            queued += await self._queue_hl7(
                connection,
                kind=f"{HL7_ORU}.r01",
                control_id=control,
                text=text,
                record_type="result",
                record_id=result.id,
            )
        return queued

    async def charges_made(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID,
        values: Mapping[str, str],
        charges: ChargesOut,
    ) -> int:
        """The charges of a delivered order (`DFT^P03`): queued once per set of charges
        for each HL7 connection that asked, for a person or an order it knows."""
        if not charges.charges:
            return 0
        targets = await self._targets(tenant_id, HL7_DFT)
        if not targets:
            return 0
        connections = [c for c, _ in targets]
        people = await self._partner_ids(tenant_id, "contact", contact_id, connections)
        order_id = UUID(charges.order_id)
        orders = await self._partner_ids(tenant_id, "order", order_id, connections)
        digest = hashlib.sha256(
            "|".join(sorted(c.charge_id for c in charges.charges)).encode()
        ).hexdigest()
        control = "D" + digest[:19].upper()
        queued = 0
        for connection, settings in targets:
            partner = people.get(connection.id, "")
            if settings.send_scope == "linked" and not (partner or orders.get(connection.id)):
                continue
            text = dft_message(
                Party.of(connection.settings),
                control_id=control,
                at=self._now(),
                person=PersonOut(str(contact_id), values, partner),
                charges=charges,
            )
            queued += await self._queue_hl7(
                connection,
                kind=f"{HL7_DFT}.p03",
                control_id=control,
                text=text,
                record_type="order",
                record_id=order_id,
            )
        return queued

    async def _send_hl7(self, message: OutboundMessage, connection: Connection) -> OutboundMessage:
        if self._hl7 is None:
            return await self._later(message, "HL7 is not set up here")
        if not connection.active:
            return await self._later(message, "the connection is off")
        try:
            settings = hl7_settings(connection.settings)
        except ValidationError as problem:
            return await self._later(message, str(problem)[:300])
        endpoint = Hl7Endpoint(
            tenant_id=connection.tenant_id,
            connection_id=connection.id,
            transport=settings.transport,
            host=settings.host,
            port=settings.port,
            tls=settings.tls,
            url=settings.url,
            secret_ref=connection.secret_ref,
        )
        try:
            answer = await asyncio.to_thread(
                self._hl7.send, endpoint, str(message.payload.get("hl7", ""))
            )
        except NotConnected as problem:
            return await self._later(message, f"the connection is not set up: {problem}"[:300])
        except OutsideSystemError:
            return await self._later(message, "the partner did not answer")
        try:
            ack = read_ack(answer)
        except Hl7Problem:
            await self._ack(
                connection,
                "in",
                code="",
                control_id="",
                text="the answer could not be read",
                raw=answer[:20000],
                message_id=message.id,
            )
            return await self._later(message, "the partner's answer could not be read")
        await self._ack(
            connection,
            "in",
            code=ack.code,
            control_id=ack.control_id,
            text=ack.text,
            raw=answer[:20000],
            message_id=message.id,
        )
        if ack.control_id and ack.control_id != message.external_id:
            return await self._later(
                message, "the partner answered another message", ack_code=ack.code
            )
        now = self._now()
        tried = replace(
            message,
            attempts=message.attempts + 1,
            last_attempt_at=now,
            last_error="" if ack.accepted else ack.text[:300],
            partner_reference=ack.control_id[:200],
            ack_code=ack.code,
        )
        if ack.accepted:
            return await self._move_out(message, "sent", changed=replace(tried, sent_at=now))
        words = ack.text[:200] or "no reason given"
        return await self._move_out(
            message,
            "failed",
            reason=f"the partner answered {ack.code}: {words}",
            changed=tried,
        )


def _status(value: str) -> Any:
    return value if value in ("preliminary", "final", "corrected", "cancelled") else "final"
