"""Integrations over HTTP: connections, their field maps with versions, and the messages in
and out with their detail and history.

Looking needs `integrations.see`; retrying, rejecting and resolving a message need
`integrations.change`; connections and field maps need `integrations.settings.change`.
Every route names the organization in the path, the signed-in person must belong to it,
and a record of another organization is answered as not found. A message's payload is
returned only on its own detail; a secret is never stored or returned (a connection names
one by `secret_ref`); `legacy_id` is never returned and nothing is deleted.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.integrations.api.dependencies import IntegrationClient, get_integrations
from connect.modules.integrations.api.permissions import (
    CHANGE,
    RAW_SEE,
    RESULTS_CHANGE,
    RESULTS_SEE,
    SEE,
    SETTINGS,
)
from connect.modules.integrations.application.ports import ConnectionSort, InSort, OutSort
from connect.modules.integrations.application.service import ConnectionDraft
from connect.modules.integrations.domain.hl7_records import Observation, ResultFacts
from connect.modules.integrations.domain.mapping import FieldMap, Rule
from connect.modules.integrations.domain.records import (
    DEFAULT_MATCH,
    Connection,
    ConnectionKind,
    Direction,
    InboundMessage,
    InStatus,
    MessageDirection,
    MessageMove,
    OutboundMessage,
    OutStatus,
)
from connect.modules.integrations.domain.results import AckRecord, Result, ResultStatus

router = APIRouter(prefix="/tenants/{tenant_id}/integrations", tags=["integrations"])

Client = Annotated[IntegrationClient, Depends(get_integrations)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]
Search = Annotated[str, Query(max_length=80)]


class IntegrationConnectionModel(BaseModel):
    id: UUID
    name: str
    kind: ConnectionKind
    direction: Direction
    active: bool
    adapter: str
    connected: bool
    """Whether an adapter for this connection is wired here."""
    settings: dict[str, Any]
    secret_ref: str
    subscriptions: list[str]
    match_on: list[str]
    received_at: datetime | None
    last_error: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, connection: Connection, connected: bool) -> IntegrationConnectionModel:
        return cls(
            id=connection.id,
            name=connection.name,
            kind=connection.kind,
            direction=connection.direction,
            active=connection.active,
            adapter=connection.adapter,
            connected=connected,
            settings=dict(connection.settings),
            secret_ref=connection.secret_ref,
            subscriptions=list(connection.subscriptions),
            match_on=list(connection.match_on),
            received_at=connection.received_at,
            last_error=connection.last_error,
            created_at=connection.created_at,
            updated_at=connection.updated_at,
        )


class IntegrationConnectionsResponse(BaseModel):
    connections: list[IntegrationConnectionModel]
    total: int


class IntegrationConnectionBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: ConnectionKind
    direction: Direction
    active: bool = False
    adapter: str = Field(default="fake", max_length=40)
    settings: dict[str, Any] = Field(default_factory=dict[str, Any])
    """Plain values. A name that looks like a secret is refused."""
    secret_ref: str = Field(default="", max_length=127)
    """The name of the secret-store entry the adapter reads, never the secret."""
    subscriptions: list[str] = Field(default_factory=list[str], max_length=10)
    match_on: list[str] = Field(default_factory=lambda: list(DEFAULT_MATCH), max_length=10)

    def draft(self) -> ConnectionDraft:
        return ConnectionDraft(
            name=self.name,
            kind=self.kind,
            direction=self.direction,
            active=self.active,
            adapter=self.adapter,
            settings=self.settings,
            secret_ref=self.secret_ref,
            subscriptions=self.subscriptions,
            match_on=self.match_on,
        )


class IntegrationRuleModel(BaseModel):
    path: str = Field(min_length=1, max_length=500)
    target: str = Field(min_length=1, max_length=60)
    required: bool = False
    default: str = Field(default="", max_length=200)


class IntegrationFieldMapModel(BaseModel):
    id: UUID
    connection_id: UUID
    kind: str
    version: int
    rules: list[IntegrationRuleModel]
    note: str
    created_at: datetime
    created_by: UUID | None

    @classmethod
    def of(cls, field_map: FieldMap) -> IntegrationFieldMapModel:
        return cls(
            id=field_map.id,
            connection_id=field_map.connection_id,
            kind=field_map.kind,
            version=field_map.version,
            rules=[
                IntegrationRuleModel(
                    path=r.path, target=r.target, required=r.required, default=r.default
                )
                for r in field_map.rules
            ],
            note=field_map.note,
            created_at=field_map.created_at,
            created_by=field_map.created_by,
        )


class IntegrationFieldMapBody(BaseModel):
    kind: str = Field(min_length=1, max_length=60)
    rules: list[IntegrationRuleModel] = Field(min_length=1, max_length=80)
    note: str = Field(default="", max_length=500)


class IntegrationMoveModel(BaseModel):
    from_status: str | None
    to_status: str
    at: datetime
    origin: str
    by_user: UUID | None
    reason: str

    @classmethod
    def of(cls, move: MessageMove) -> IntegrationMoveModel:
        return cls(
            from_status=move.from_status,
            to_status=move.to_status,
            at=move.at,
            origin=move.origin,
            by_user=move.by_user,
            reason=move.reason,
        )


class IntegrationInboundModel(BaseModel):
    id: UUID
    connection_id: UUID
    kind: str
    external_id: str
    status: InStatus
    status_reason: str
    map_version: int
    records: dict[str, str]
    """What applying it made or matched: `contact`, `order`, `document`, `policy` to ids."""
    work_item_id: UUID | None
    sent_at: datetime
    received_at: datetime
    updated_at: datetime
    ack_code: str = ""
    """For an HL7 message: the acknowledgement sent back (`AA`, `AE`, `AR`)."""

    @classmethod
    def of(cls, message: InboundMessage) -> IntegrationInboundModel:
        return cls(
            id=message.id,
            connection_id=message.connection_id,
            kind=message.kind,
            external_id=message.external_id,
            status=message.status,
            status_reason=message.status_reason,
            map_version=message.map_version,
            records=dict(message.records),
            work_item_id=message.work_item_id,
            sent_at=message.sent_at,
            received_at=message.received_at,
            updated_at=message.updated_at,
            ack_code=message.ack_code,
        )


class IntegrationInboundResponse(BaseModel):
    messages: list[IntegrationInboundModel]
    total: int


class IntegrationAckModel(BaseModel):
    """An HL7 acknowledgement: `out` the client sent for a message in, `in` a partner sent
    for a message out."""

    direction: str
    code: str
    control_id: str
    text: str
    at: datetime

    @classmethod
    def of(cls, ack: AckRecord) -> IntegrationAckModel:
        return cls(
            direction=ack.direction,
            code=ack.code,
            control_id=ack.control_id,
            text=ack.text,
            at=ack.at,
        )


class IntegrationInboundDetail(BaseModel):
    message: IntegrationInboundModel
    payload: dict[str, Any]
    """Without the raw HL7 text, which needs `integrations.raw.see` (`/raw`)."""
    history: list[IntegrationMoveModel]
    acks: list[IntegrationAckModel] = Field(default_factory=list[IntegrationAckModel])


class IntegrationRawAckModel(IntegrationAckModel):
    raw: str


class IntegrationRawMessage(BaseModel):
    """A message's raw text as received or sent, with every acknowledgement's."""

    text: str
    acks: list[IntegrationRawAckModel]


class IntegrationOutboundModel(BaseModel):
    id: UUID
    connection_id: UUID
    kind: str
    external_id: str
    status: OutStatus
    status_reason: str
    record_type: str
    record_id: UUID | None
    attempts: int
    next_attempt_at: datetime
    last_attempt_at: datetime | None
    last_error: str
    partner_reference: str
    sent_at: datetime | None
    created_at: datetime
    updated_at: datetime
    ack_code: str = ""
    """For an HL7 message: the partner's last acknowledgement (`AA`, `AE`, `AR`)."""

    @classmethod
    def of(cls, message: OutboundMessage) -> IntegrationOutboundModel:
        return cls(
            id=message.id,
            connection_id=message.connection_id,
            kind=message.kind,
            external_id=message.external_id,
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


class IntegrationOutboundResponse(BaseModel):
    messages: list[IntegrationOutboundModel]
    total: int


class IntegrationOutboundDetail(BaseModel):
    message: IntegrationOutboundModel
    payload: dict[str, Any]
    """Without the raw HL7 text, which needs `integrations.raw.see` (`/raw`)."""
    history: list[IntegrationMoveModel]
    acks: list[IntegrationAckModel] = Field(default_factory=list[IntegrationAckModel])


class IntegrationReasonBody(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class IntegrationResolveBody(BaseModel):
    contact_id: UUID | None = None
    """A contact on file the message is about."""
    create_contact: bool = False
    """Add a new contact from the message instead."""


def _without_raw(payload: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in payload.items() if k != "hl7"}


async def _raw(
    client: IntegrationClient, direction: MessageDirection, message_id: UUID
) -> IntegrationRawMessage:
    if direction == "in":
        payload = (await client.integrations.inbound_message(client.tenant_id, message_id)).payload
    else:
        payload = (await client.integrations.outbound_message(client.tenant_id, message_id)).payload
    acks = await client.integrations.acks(client.tenant_id, direction, message_id)
    return IntegrationRawMessage(
        text=str(payload.get("hl7", "")),
        acks=[
            IntegrationRawAckModel(
                direction=a.direction,
                code=a.code,
                control_id=a.control_id,
                text=a.text,
                at=a.at,
                raw=a.raw,
            )
            for a in acks
        ],
    )


class IntegrationObservationModel(BaseModel):
    code: str = Field(default="", max_length=60)
    name: str = Field(min_length=1, max_length=200)
    value: str = Field(min_length=1, max_length=2000)
    value_type: str = Field(default="", max_length=3)
    units: str = Field(default="", max_length=40)
    reference_range: str = Field(default="", max_length=60)
    flag: str = Field(default="", max_length=5)
    """`H` high, `L` low, `A` abnormal, `N` normal."""
    status: str = Field(default="", max_length=1)
    observed_at: str = Field(default="", max_length=40)


class IntegrationResultModel(BaseModel):
    id: UUID
    contact_id: UUID
    order_id: UUID | None
    connection_id: UUID | None
    """The connection it came from; none when a person typed it."""
    replaces_id: UUID | None
    status: ResultStatus
    source: str
    test_code: str
    test_name: str
    placer_order: str
    filler_order: str
    observed_at: datetime | None
    reported_at: datetime | None
    observations: list[IntegrationObservationModel]
    notes: list[str]
    created_at: datetime

    @classmethod
    def of(cls, result: Result) -> IntegrationResultModel:
        facts = result.facts
        return cls(
            id=result.id,
            contact_id=result.contact_id,
            order_id=result.order_id,
            connection_id=result.connection_id,
            replaces_id=result.replaces_id,
            status=result.status,
            source=result.source,
            test_code=facts.test_code,
            test_name=facts.test_name,
            placer_order=facts.placer_order,
            filler_order=facts.filler_order,
            observed_at=facts.observed_at,
            reported_at=facts.reported_at,
            observations=[
                IntegrationObservationModel(
                    code=o.code,
                    name=o.name or o.code or "-",
                    value=o.value or "-",
                    value_type=o.value_type,
                    units=o.units,
                    reference_range=o.reference_range,
                    flag=o.flag,
                    status=o.status,
                    observed_at=o.observed_at,
                )
                for o in facts.observations
            ],
            notes=list(facts.notes),
            created_at=result.created_at,
        )


class IntegrationResultsResponse(BaseModel):
    results: list[IntegrationResultModel]
    total: int


class IntegrationResultBody(BaseModel):
    test_name: str = Field(min_length=1, max_length=200)
    test_code: str = Field(default="", max_length=60)
    status: ResultStatus = "final"
    observed_at: datetime | None = None
    order_id: UUID | None = None
    replaces_id: UUID | None = None
    """The earlier result this one corrects."""
    observations: list[IntegrationObservationModel] = Field(default_factory=list, max_length=200)
    notes: list[str] = Field(default_factory=list[str], max_length=20)

    def facts(self) -> ResultFacts:
        return ResultFacts(
            external_id="",
            placer_order="",
            filler_order="",
            test_code=self.test_code,
            test_name=self.test_name,
            status=self.status,
            observed_at=self.observed_at,
            reported_at=None,
            observations=tuple(
                Observation(
                    code=o.code,
                    name=o.name,
                    value=o.value,
                    value_type=o.value_type,
                    units=o.units,
                    reference_range=o.reference_range,
                    flag=o.flag,
                    status=o.status,
                    observed_at=o.observed_at,
                )
                for o in self.observations
            ),
            notes=tuple(self.notes),
        )


# ---- connections ---------------------------------------------------------------------


@router.get("/connections", **SEE)
async def list_integration_connections(
    client: Client,
    q: Search = "",
    active: bool | None = None,
    direction: Direction | None = None,
    sort: ConnectionSort = "name",
    limit: Limit = 50,
    offset: Offset = 0,
) -> IntegrationConnectionsResponse:
    """`q` matches the name."""
    found, total = await client.integrations.connections(
        client.tenant_id,
        q=q,
        active=active,
        direction=direction,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    service = client.integrations
    return IntegrationConnectionsResponse(
        connections=[IntegrationConnectionModel.of(c, service.connected(c)) for c in found],
        total=total,
    )


@router.post("/connections", **SETTINGS)
async def add_integration_connection(
    body: IntegrationConnectionBody, client: Client
) -> IntegrationConnectionModel:
    service = client.integrations
    added = await service.add_connection(client.tenant_id, client.user_id, body.draft())
    return IntegrationConnectionModel.of(added, service.connected(added))


@router.get("/connections/{connection_id}", **SEE)
async def get_integration_connection(
    connection_id: UUID, client: Client
) -> IntegrationConnectionModel:
    service = client.integrations
    found = await service.connection(client.tenant_id, connection_id)
    return IntegrationConnectionModel.of(found, service.connected(found))


@router.put("/connections/{connection_id}", **SETTINGS)
async def change_integration_connection(
    connection_id: UUID, body: IntegrationConnectionBody, client: Client
) -> IntegrationConnectionModel:
    service = client.integrations
    changed = await service.change_connection(
        client.tenant_id, client.user_id, connection_id, body.draft()
    )
    return IntegrationConnectionModel.of(changed, service.connected(changed))


# ---- field maps ------------------------------------------------------------------------


@router.get("/connections/{connection_id}/maps", **SEE)
async def list_integration_maps(
    connection_id: UUID, client: Client
) -> list[IntegrationFieldMapModel]:
    """The current version of each kind's map."""
    found = await client.integrations.maps(client.tenant_id, connection_id)
    return [IntegrationFieldMapModel.of(m) for m in found]


@router.post("/connections/{connection_id}/maps", **SETTINGS)
async def add_integration_map(
    connection_id: UUID, body: IntegrationFieldMapBody, client: Client
) -> IntegrationFieldMapModel:
    """A new version of the map for this kind; the earlier ones stay."""
    added = await client.integrations.add_map(
        client.tenant_id,
        client.user_id,
        connection_id,
        body.kind,
        [
            Rule(path=r.path, target=r.target, required=r.required, default=r.default)
            for r in body.rules
        ],
        body.note,
    )
    return IntegrationFieldMapModel.of(added)


@router.get("/connections/{connection_id}/maps/{kind}/versions", **SEE)
async def list_integration_map_versions(
    connection_id: UUID, kind: str, client: Client
) -> list[IntegrationFieldMapModel]:
    """Newest first."""
    found = await client.integrations.map_versions(client.tenant_id, connection_id, kind)
    return [IntegrationFieldMapModel.of(m) for m in found]


# ---- messages in ---------------------------------------------------------------------


@router.get("/messages/in", **SEE)
async def list_integration_inbound(
    client: Client,
    q: Search = "",
    status: Annotated[list[InStatus] | None, Query()] = None,
    connection_id: UUID | None = None,
    received_from: datetime | None = None,
    received_to: datetime | None = None,
    sort: InSort = "-received_at",
    limit: Limit = 50,
    offset: Offset = 0,
) -> IntegrationInboundResponse:
    """`q` matches the message kind or the outside system's id; payloads are never
    searched."""
    found, total = await client.integrations.inbound(
        client.tenant_id,
        q=q,
        statuses=status or (),
        connection_id=connection_id,
        since=received_from,
        until=received_to,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return IntegrationInboundResponse(
        messages=[IntegrationInboundModel.of(m) for m in found], total=total
    )


async def _inbound_detail(client: IntegrationClient, message_id: UUID) -> IntegrationInboundDetail:
    message = await client.integrations.inbound_message(client.tenant_id, message_id)
    history = await client.integrations.history(client.tenant_id, "in", message_id)
    acks = await client.integrations.acks(client.tenant_id, "in", message_id)
    return IntegrationInboundDetail(
        message=IntegrationInboundModel.of(message),
        payload=_without_raw(message.payload),
        history=[IntegrationMoveModel.of(m) for m in history],
        acks=[IntegrationAckModel.of(a) for a in acks],
    )


@router.get("/messages/in/{message_id}", **SEE)
async def get_integration_inbound(message_id: UUID, client: Client) -> IntegrationInboundDetail:
    return await _inbound_detail(client, message_id)


@router.post("/messages/in/{message_id}/retry", **CHANGE)
async def retry_integration_inbound(message_id: UUID, client: Client) -> IntegrationInboundDetail:
    await client.integrations.retry_inbound(client.tenant_id, client.user_id, message_id)
    return await _inbound_detail(client, message_id)


@router.post("/messages/in/{message_id}/reject", **CHANGE)
async def reject_integration_inbound(
    message_id: UUID, body: IntegrationReasonBody, client: Client
) -> IntegrationInboundDetail:
    await client.integrations.reject_inbound(
        client.tenant_id, client.user_id, message_id, body.reason
    )
    return await _inbound_detail(client, message_id)


@router.post("/messages/in/{message_id}/resolve", **CHANGE)
async def resolve_integration_inbound(
    message_id: UUID, body: IntegrationResolveBody, client: Client
) -> IntegrationInboundDetail:
    """Choose who a message that needs a person is about; it is then applied."""
    await client.integrations.resolve(
        client.tenant_id,
        client.user_id,
        message_id,
        contact_id=body.contact_id,
        create_contact=body.create_contact,
    )
    return await _inbound_detail(client, message_id)


# ---- messages out --------------------------------------------------------------------


@router.get("/messages/out", **SEE)
async def list_integration_outbound(
    client: Client,
    q: Search = "",
    status: Annotated[list[OutStatus] | None, Query()] = None,
    connection_id: UUID | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    sort: OutSort = "-created_at",
    limit: Limit = 50,
    offset: Offset = 0,
) -> IntegrationOutboundResponse:
    """`q` matches the message kind or its id; payloads are never searched."""
    found, total = await client.integrations.outbound(
        client.tenant_id,
        q=q,
        statuses=status or (),
        connection_id=connection_id,
        since=created_from,
        until=created_to,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return IntegrationOutboundResponse(
        messages=[IntegrationOutboundModel.of(m) for m in found], total=total
    )


async def _outbound_detail(
    client: IntegrationClient, message_id: UUID
) -> IntegrationOutboundDetail:
    message = await client.integrations.outbound_message(client.tenant_id, message_id)
    history = await client.integrations.history(client.tenant_id, "out", message_id)
    acks = await client.integrations.acks(client.tenant_id, "out", message_id)
    return IntegrationOutboundDetail(
        message=IntegrationOutboundModel.of(message),
        payload=_without_raw(message.payload),
        history=[IntegrationMoveModel.of(m) for m in history],
        acks=[IntegrationAckModel.of(a) for a in acks],
    )


@router.get("/messages/out/{message_id}", **SEE)
async def get_integration_outbound(message_id: UUID, client: Client) -> IntegrationOutboundDetail:
    return await _outbound_detail(client, message_id)


@router.post("/messages/out/{message_id}/retry", **CHANGE)
async def retry_integration_outbound(message_id: UUID, client: Client) -> IntegrationOutboundDetail:
    """Send a failed message again, from its first try."""
    await client.integrations.retry_outbound(client.tenant_id, client.user_id, message_id)
    return await _outbound_detail(client, message_id)


@router.get("/messages/in/{message_id}/raw", **RAW_SEE)
async def get_integration_inbound_raw(message_id: UUID, client: Client) -> IntegrationRawMessage:
    """The message as the partner sent it, and the acknowledgement sent back."""
    return await _raw(client, "in", message_id)


@router.get("/messages/out/{message_id}/raw", **RAW_SEE)
async def get_integration_outbound_raw(message_id: UUID, client: Client) -> IntegrationRawMessage:
    """The message as sent, and each acknowledgement the partner sent back."""
    return await _raw(client, "out", message_id)


# ---- results -----------------------------------------------------------------------------


@router.get("/contacts/{contact_id}/results", **RESULTS_SEE)
async def list_integration_results(
    contact_id: UUID, client: Client, limit: Limit = 50, offset: Offset = 0
) -> IntegrationResultsResponse:
    """A person's results, newest first; a corrected one names the one it replaces."""
    found, total = await client.integrations.results(
        client.tenant_id, contact_id, limit=limit, offset=offset
    )
    return IntegrationResultsResponse(
        results=[IntegrationResultModel.of(r) for r in found], total=total
    )


@router.get("/results/{result_id}", **RESULTS_SEE)
async def get_integration_result(result_id: UUID, client: Client) -> IntegrationResultModel:
    return IntegrationResultModel.of(await client.integrations.result(client.tenant_id, result_id))


@router.post("/contacts/{contact_id}/results", **RESULTS_CHANGE)
async def add_integration_result(
    contact_id: UUID, body: IntegrationResultBody, client: Client
) -> IntegrationResultModel:
    """A person types a result. It is sent to each HL7 connection that asked for results."""
    added = await client.integrations.add_result(
        client.tenant_id,
        client.user_id,
        contact_id,
        body.facts(),
        order_id=body.order_id,
        replaces_id=body.replaces_id,
    )
    return IntegrationResultModel.of(added)
