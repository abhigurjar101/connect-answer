"""The public route a partner posts HL7 v2 messages to over HTTPS.

`POST /integrations/hl7/{tenant_id}/{connection_id}`: the body is one message as text; the
partner proves itself with `Authorization: Bearer <token>`, the `inbound_token` of the
connection's secret, compared in constant time. No token, a wrong one, a connection that
is not an HL7 one that takes messages, or an organization that does not exist are answered
403 alike and read no further. The answer is the acknowledgement as text: `AA` once the
message is kept (applying it comes after, and anything unclear goes to a person), `AR` when
it cannot be read or is not a kind the client takes. The same message sent again is kept
once and answered again. Nothing here logs the message.
"""

from __future__ import annotations

import hmac
from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from connect.modules.integrations.api.dependencies import (
    IntegrationRuntime,
    get_integrations_runtime,
)
from connect.modules.integrations.domain.hl7 import MAX_MESSAGE
from connect.modules.integrations.domain.results import HL7_ADAPTER
from connect.platform.auth.dependencies import get_request_settings
from connect.platform.common.errors import ConnectError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases

log = structlog.get_logger(__name__)

public_router = APIRouter(prefix="/integrations/hl7", tags=["integrations"])

Runtime = Annotated[IntegrationRuntime, Depends(get_integrations_runtime)]
RequestSettings = Annotated[Settings, Depends(get_request_settings)]
CONTENT_TYPE = "x-application/hl7-v2+er7; charset=utf-8"


def _refused() -> JSONResponse:
    return JSONResponse({"detail": "This request is not signed for this connection."}, 403)


def _bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


@public_router.post("/{tenant_id}/{connection_id}", include_in_schema=False)
async def receive_hl7_message(
    tenant_id: UUID,
    connection_id: UUID,
    request: Request,
    runtime: Runtime,
    settings: RequestSettings,
) -> Response:
    token = _bearer(request)
    if not token or runtime.inbound_tokens is None:
        return _refused()
    body = await request.body()
    if len(body) > MAX_MESSAGE:
        return JSONResponse({"detail": "The message is too long."}, 413)
    text = body.decode("utf-8", errors="replace")
    try:
        async with get_databases(settings).tenant(tenant_id) as session:
            service = runtime.service(session)
            try:
                connection = await service.connection(tenant_id, connection_id)
            except ConnectError:
                return _refused()
            expected = (
                runtime.inbound_tokens(tenant_id, connection.secret_ref)
                if connection.adapter == HL7_ADAPTER and connection.secret_ref
                else ""
            )
            if not expected or not hmac.compare_digest(expected.encode(), token.encode()):
                return _refused()
            answer = await service.accept_hl7(tenant_id, connection_id, text)
            message_id = await service.accepted_id(tenant_id, connection_id, text)
            await session.commit()
        if message_id is not None:
            async with get_databases(settings).tenant(tenant_id) as session:
                try:
                    await runtime.service(session).process(tenant_id, message_id)
                    await session.commit()
                except Exception:
                    await session.rollback()
                    log.warning("integrations.hl7_work_later", message_id=str(message_id))
    except ConnectError:
        return _refused()
    return Response(content=answer, media_type=CONTENT_TYPE)
