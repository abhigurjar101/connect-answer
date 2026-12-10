"""Messaging's public routes: the text provider's webhooks and a document's secure link.

No signed-in person calls these, so each proves itself another way:

- `POST /messaging/provider/{tenant_id}/inbound` and `.../status`: the text provider
  posts a form (an incoming text, or a delivery report) signed over this exact address and
  its fields, checked by the `ProviderWebhooks` port. A request with no or a wrong
  signature, or for an organization that does not exist, is answered 403 alike and read no
  further. An incoming text the provider sends again changes nothing. The answer is an
  empty provider reply: every text back goes through messaging's one send path.
- `GET /messaging/document/{token}`: a signed, expiring link to one document, sent by
  text. A link that was changed, made up, expired or taken back is answered 404.

Nothing here logs a number or the words of a text.
"""

from __future__ import annotations

from typing import Annotated
from urllib.parse import parse_qsl
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from connect.integrations.ports import ProviderWebhooks
from connect.modules.messaging.api.dependencies import MessagingRuntime, get_messaging_runtime
from connect.modules.messaging.domain.links import read_link
from connect.platform.auth.dependencies import get_request_settings
from connect.platform.common.errors import ConnectError, NotFoundError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases

log = structlog.get_logger(__name__)

public_router = APIRouter(prefix="/messaging", tags=["messaging"])

Runtime = Annotated[MessagingRuntime, Depends(get_messaging_runtime)]
RequestSettings = Annotated[Settings, Depends(get_request_settings)]

_EMPTY_REPLY = '<?xml version="1.0" encoding="UTF-8"?><Response></Response>'


def _refused() -> JSONResponse:
    return JSONResponse({"detail": "This request is not signed for this organization."}, 403)


def _reply() -> Response:
    return Response(content=_EMPTY_REPLY, media_type="text/xml")


async def _signed(
    request: Request, runtime: MessagingRuntime, tenant_id: UUID, kind: str
) -> tuple[ProviderWebhooks, dict[str, str]] | None:
    """The provider's form, when its signature is good for this address; None otherwise."""
    webhooks = runtime.webhooks
    if webhooks is None:
        return None
    signature = request.headers.get(webhooks.signature_header, "")
    if not signature:
        return None
    form = dict(parse_qsl((await request.body()).decode("utf-8", "replace"), True))
    url = runtime.webhook_url(tenant_id, kind)
    if not webhooks.valid(url=url, params=form, signature=signature):
        return None
    return webhooks, form


@public_router.post("/provider/{tenant_id}/inbound", include_in_schema=False)
async def receive_provider_text(
    tenant_id: UUID, request: Request, runtime: Runtime, settings: RequestSettings
) -> Response:
    signed = await _signed(request, runtime, tenant_id, "inbound")
    if signed is None:
        return _refused()
    webhooks, form = signed
    text = webhooks.inbound(form)
    build = runtime.with_replies or runtime.service
    try:
        async with get_databases(settings).tenant(tenant_id) as session:
            try:
                inbound = await build(session).receive(
                    tenant_id,
                    channel="text",
                    address=text.sender,
                    body=text.body,
                    provider_ref=text.reference,
                )
                await session.commit()
            except Exception:
                await session.rollback()
                raise
    except ConnectError:
        return _refused()
    log.info(
        "messaging.inbound",
        tenant_id=str(tenant_id),
        message_id=str(inbound.message.id),
        keyword=inbound.keyword or "",
        answered=inbound.answer is not None,
        duplicate=inbound.duplicate,
    )
    return _reply()


@public_router.post("/provider/{tenant_id}/status", include_in_schema=False)
async def receive_provider_status(
    tenant_id: UUID, request: Request, runtime: Runtime, settings: RequestSettings
) -> Response:
    signed = await _signed(request, runtime, tenant_id, "status")
    if signed is None:
        return _refused()
    webhooks, form = signed
    report = webhooks.report(form)
    if report.state is None or not report.reference:
        return _reply()
    problem = (
        f"the provider could not deliver it (code {report.error_code})" if report.error_code else ""
    )
    try:
        async with get_databases(settings).tenant(tenant_id) as session:
            try:
                await runtime.service(session).delivery_update(
                    tenant_id, report.reference, report.state, problem
                )
                await session.commit()
            except Exception:
                await session.rollback()
                raise
    except ConnectError:
        return _refused()
    return _reply()


@public_router.get("/document/{tenant_id}/{token}", include_in_schema=False)
async def open_shared_document_link(
    tenant_id: UUID, token: str, runtime: Runtime, settings: RequestSettings
) -> Response:
    """The document a shared secure link names, while it may be opened."""
    gone = JSONResponse({"detail": "This link does not open."}, status_code=404)
    if len(token) > 200:
        return gone
    try:
        async with get_databases(settings).tenant(tenant_id) as session:
            try:
                data, content_type, name = await runtime.service(session).open_shared(
                    tenant_id, token
                )
                await session.commit()
            except Exception:
                await session.rollback()
                raise
    except NotFoundError as error:
        return JSONResponse({"detail": str(error)}, status_code=404)
    except ConnectError:
        return gone
    return _document(data, content_type, name)


def _document(data: bytes, content_type: str, name: str) -> Response:
    safe = "".join(c for c in name if c.isalnum() or c in " ._-")[:80] or "document"
    return Response(
        content=data,
        media_type=content_type or "application/octet-stream",
        headers={
            "Content-Disposition": f'inline; filename="{safe}"',
            "Cache-Control": "no-store",
            "X-Robots-Tag": "noindex",
        },
    )


@public_router.get("/document/{token}", include_in_schema=False)
async def open_document_link(token: str, runtime: Runtime, settings: RequestSettings) -> Response:
    """The document a signed link names, while it may be opened. Each opening is counted."""
    gone = JSONResponse({"detail": "This link does not open."}, status_code=404)
    claim = read_link(runtime.link_key, token) if runtime.link_key and len(token) < 400 else None
    if claim is None:
        return gone
    try:
        async with get_databases(settings).tenant(claim.tenant_id) as session:
            try:
                data, content_type, name = await runtime.service(session).open_link(claim)
                await session.commit()
            except Exception:
                await session.rollback()
                raise
    except NotFoundError as error:
        return JSONResponse({"detail": str(error)}, status_code=404)
    except ConnectError:
        return gone
    safe = "".join(c for c in name if c.isalnum() or c in " ._-")[:80] or "document"
    return Response(
        content=data,
        media_type=content_type or "application/octet-stream",
        headers={
            "Content-Disposition": f'inline; filename="{safe}"',
            "Cache-Control": "no-store",
            "X-Robots-Tag": "noindex",
        },
    )
