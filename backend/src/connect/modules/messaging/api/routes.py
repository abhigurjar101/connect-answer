"""Messaging over HTTP: templates, the messages of a contact or a record, sending again a
message that did not go, the quiet hours and keyword answers, a person's own text, a
document by secure link, the phone-number lookup (a paid add-on) and broadcasts.

Looking needs `messaging.see`; sending (again, a text, a document link, a broadcast
written or cancelled, a lookup) needs `messaging.send`; changing or resetting a template
needs `messaging.templates.change`, and the settings `messaging.settings.change` (both
administrators by default). Approving a broadcast needs `messaging.broadcasts.approve`,
and never by the person who wrote or last changed it. The provider's webhooks and the
document link are in `webhook_routes.py`. Every route names the
organization in the path, the signed-in person must belong to it, and a message of another
organization is answered as not found. `legacy_id` is never returned and nothing is
deleted. Intake's template and message routes keep their shapes and reach the same records.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.messaging.api.dependencies import MessagingClient, get_messaging
from connect.modules.messaging.api.permissions import (
    APPROVE_BROADCASTS,
    CHANGE_SETTINGS,
    CHANGE_TEMPLATES,
    SEE,
    SEND,
)
from connect.modules.messaging.application.service import BroadcastView, TemplateView
from connect.modules.messaging.domain.contact_times import ContactTimes
from connect.modules.messaging.domain.conversations import ConversationMark
from connect.modules.messaging.domain.links import DocumentLink
from connect.modules.messaging.domain.messages import Attempt, Message, QuietHours

router = APIRouter(prefix="/tenants/{tenant_id}/messaging", tags=["messaging"])

Client = Annotated[MessagingClient, Depends(get_messaging)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]


class MessagingTemplateModel(BaseModel):
    owner: str
    """The module that sends it."""
    key: str
    channel: str
    label: str
    audience: str
    purpose: str
    built_in: str
    """The built-in wording, used while `body` is empty."""
    body: str
    version: int
    """0 while the built-in wording has never been changed."""
    updated_at: datetime | None
    fields: list[str]
    """The merge fields this template may use."""
    field_labels: dict[str, str]
    sample: dict[str, str]
    """Made-up values for the fields, to show the wording filled before it is saved."""
    limit: int
    """The longest wording its channel takes."""

    @classmethod
    def of(cls, view: TemplateView) -> MessagingTemplateModel:
        definition = view.definition
        return cls(
            owner=definition.owner,
            key=definition.key,
            channel=definition.channel,
            label=definition.label,
            audience=definition.audience,
            purpose=definition.purpose,
            built_in=definition.built_in,
            body=view.body,
            version=view.version,
            updated_at=view.updated_at,
            fields=list(definition.fields),
            field_labels={name: definition.known[name] for name in definition.fields},
            sample=definition.sample_values,
            limit=definition.limit,
        )


class MessagingTemplatesResponse(BaseModel):
    templates: list[MessagingTemplateModel]


class MessagingTemplateBody(BaseModel):
    body: str = Field(default="", max_length=8000)
    """Empty goes back to the built-in wording."""


class MessagingMessageModel(BaseModel):
    id: UUID
    direction: str
    channel: str
    status: str
    record_type: str
    record_id: UUID | None
    contact_id: UUID | None
    address: str
    """The number or email address used."""
    audience: str
    purpose: str
    module: str
    employee: str
    template_key: str
    template_version: int
    created_at: datetime
    not_before: datetime | None
    sent_at: datetime | None
    provider_ref: str
    attempt: int
    final: bool
    sent_by: UUID | None
    problem: str
    """Why it did not go, or what went wrong."""
    body: str
    """The words, when they were kept. Empty otherwise: Intake keeps none."""
    source: str
    asks: str = ""
    """For a message out: the question it asks, in the sending module's words."""
    reply_until: datetime | None = None
    answered_by: UUID | None = None
    """The reply that answered the question."""
    answer_of: UUID | None = None
    """For a reply: the question it answered."""
    routed_to: str = ""
    """For a reply: the module it was passed to."""
    allowed_why: str = ""
    """For a message the consent gate let through: which consent or rule allowed it."""
    consent_purpose: str = ""
    """What the sender asked of contact permission beyond the purpose, such as
    `acquisition`."""
    ai_voice: bool = False
    recorded: bool = False

    @classmethod
    def of(cls, message: Message) -> MessagingMessageModel:
        return cls(
            id=message.id,
            direction=message.direction,
            channel=message.channel,
            status=message.status,
            record_type=message.record_type,
            record_id=message.record_id,
            contact_id=message.contact_id,
            address=message.address,
            audience=message.audience,
            purpose=message.purpose,
            module=message.module,
            employee=message.employee,
            template_key=message.template_key,
            template_version=message.template_version,
            created_at=message.created_at,
            not_before=message.not_before,
            sent_at=message.sent_at,
            provider_ref=message.provider_ref,
            attempt=message.attempt,
            final=message.final,
            sent_by=message.sent_by,
            problem=message.problem,
            body=message.body,
            source=message.source,
            asks=message.asks,
            reply_until=message.reply_until,
            answered_by=message.answered_by,
            answer_of=message.answer_of,
            routed_to=message.routed_to,
            allowed_why=message.allowed_why,
            consent_purpose=message.consent_purpose,
            ai_voice=message.ai_voice,
            recorded=message.recorded,
        )


class MessagingMessagesResponse(BaseModel):
    messages: list[MessagingMessageModel]
    """Newest first."""
    total: int


class MessagingAttemptModel(BaseModel):
    at: datetime
    status: str
    provider_ref: str
    problem: str
    by: UUID | None

    @classmethod
    def of(cls, attempt: Attempt) -> MessagingAttemptModel:
        return cls(
            at=attempt.at,
            status=attempt.status,
            provider_ref=attempt.provider_ref,
            problem=attempt.problem,
            by=attempt.by,
        )


class MessagingMessageResponse(BaseModel):
    message: MessagingMessageModel
    attempts: list[MessagingAttemptModel]
    """Oldest first."""


class MessagingSettingsModel(BaseModel):
    quiet_start: str
    quiet_end: str
    """No care or marketing text or call goes from `quiet_start` to `quiet_end`, in the
    contact's time zone (else the default branch's). A message held by them waits and goes
    when they end."""
    keyword_replies: bool = False
    """Answer STOP, START and HELP in the client's own words (the templates of
    `messaging`). Off: the text provider answers them."""
    updated_at: datetime | None
    inbound_url: str = ""
    """Where the text provider sends this organization's incoming texts."""
    status_url: str = ""
    """Where the text provider sends this organization's delivery reports."""
    webhooks_on: bool = False
    """Whether the provider's signature can be checked here, so its webhooks are taken."""
    lookup_on: bool = False
    """Whether phone-number lookup (a paid add-on) is switched on."""
    links_on: bool = False
    """Whether a document can be sent by text as a secure link here."""

    @classmethod
    def of(cls, hours: QuietHours, client: MessagingClient | None = None) -> MessagingSettingsModel:
        runtime = client.runtime if client is not None else None
        tenant = client.tenant_id if client is not None else None
        return cls(
            quiet_start=hours.start,
            quiet_end=hours.end,
            keyword_replies=hours.keyword_replies,
            updated_at=hours.updated_at,
            inbound_url=runtime.webhook_url(tenant, "inbound") if runtime and tenant else "",
            status_url=runtime.webhook_url(tenant, "status") if runtime and tenant else "",
            webhooks_on=runtime is not None and runtime.webhooks is not None,
            lookup_on=client is not None and client.messaging.lookup_connected(),
            links_on=runtime is not None and bool(runtime.link_key),
        )


class MessagingSettingsBody(BaseModel):
    quiet_start: str = Field(min_length=5, max_length=5)
    quiet_end: str = Field(min_length=5, max_length=5)
    keyword_replies: bool | None = None
    """Left as it is when not given."""


# ---- templates --------------------------------------------------------------------------


@router.get("/templates", **SEE)
async def list_messaging_templates(
    client: Client, owner: Annotated[str | None, Query(max_length=40)] = None
) -> MessagingTemplatesResponse:
    views = await client.messaging.templates(client.tenant_id, owner)
    return MessagingTemplatesResponse(templates=[MessagingTemplateModel.of(v) for v in views])


@router.get("/templates/{owner}/{key}/{channel}", **SEE)
async def get_messaging_template(
    owner: str, key: str, channel: str, client: Client
) -> MessagingTemplateModel:
    return MessagingTemplateModel.of(
        await client.messaging.template(client.tenant_id, owner, key, channel)
    )


@router.put("/templates/{owner}/{key}/{channel}", **CHANGE_TEMPLATES)
async def save_messaging_template(
    owner: str, key: str, channel: str, body: MessagingTemplateBody, client: Client
) -> MessagingTemplateModel:
    return MessagingTemplateModel.of(
        await client.messaging.save_template(
            client.tenant_id, owner, key, channel, body.body, by=client.user_id
        )
    )


@router.post("/templates/{owner}/{key}/{channel}/reset", **CHANGE_TEMPLATES)
async def reset_messaging_template(
    owner: str, key: str, channel: str, client: Client
) -> MessagingTemplateModel:
    """Go back to the built-in wording. The saved wording becomes a new, empty version."""
    return MessagingTemplateModel.of(
        await client.messaging.reset_template(
            client.tenant_id, owner, key, channel, by=client.user_id
        )
    )


# ---- messages ---------------------------------------------------------------------------


@router.get("/messages", **SEE)
async def list_messaging_messages(
    client: Client,
    contact_id: UUID | None = None,
    record_type: Annotated[str | None, Query(min_length=2, max_length=40)] = None,
    record_id: UUID | None = None,
    channel: Literal["text", "email", "fax", "portal", "voice"] | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> MessagingMessagesResponse:
    """A contact's messages, or a record's (by its type and id), newest first; one
    channel's only when `channel` is given."""
    found, total = await client.messaging.page(
        client.tenant_id,
        contact_id=contact_id,
        record_type=record_type,
        record_id=record_id,
        channel=channel,
        limit=limit,
        offset=offset,
    )
    return MessagingMessagesResponse(
        messages=[MessagingMessageModel.of(m) for m in found], total=total
    )


@router.get("/messages/{message_id}", **SEE)
async def get_messaging_message(message_id: UUID, client: Client) -> MessagingMessageResponse:
    message = await client.messaging.existing(client.tenant_id, message_id)
    attempts = await client.messaging.attempts(client.tenant_id, message_id)
    return MessagingMessageResponse(
        message=MessagingMessageModel.of(message),
        attempts=[MessagingAttemptModel.of(a) for a in attempts],
    )


@router.post("/messages/{message_id}/resend", **SEND)
async def resend_messaging_message(message_id: UUID, client: Client) -> MessagingMessageResponse:
    """Send again a message that did not go. The consent gate and the quiet hours apply
    again. A message Intake sends again itself is refused here."""
    message = await client.messaging.resend(client.tenant_id, message_id, by=client.user_id)
    attempts = await client.messaging.attempts(client.tenant_id, message_id)
    return MessagingMessageResponse(
        message=MessagingMessageModel.of(message),
        attempts=[MessagingAttemptModel.of(a) for a in attempts],
    )


# ---- settings ---------------------------------------------------------------------------


@router.get("/settings", **SEE)
async def get_messaging_settings(client: Client) -> MessagingSettingsModel:
    return MessagingSettingsModel.of(await client.messaging.quiet_hours(client.tenant_id), client)


@router.put("/settings", **CHANGE_SETTINGS)
async def save_messaging_settings(
    body: MessagingSettingsBody, client: Client
) -> MessagingSettingsModel:
    return MessagingSettingsModel.of(
        await client.messaging.save_quiet_hours(
            client.tenant_id,
            body.quiet_start,
            body.quiet_end,
            by=client.user_id,
            keyword_replies=body.keyword_replies,
        ),
        client,
    )


# ---- a text a person writes -------------------------------------------------------------


class MessagingTextBody(BaseModel):
    contact_id: UUID
    body: str = Field(min_length=1, max_length=1600)
    purpose: Literal["transactional", "care", "marketing"] = "care"


@router.post("/texts", **SEND)
async def send_messaging_text(body: MessagingTextBody, client: Client) -> MessagingMessageModel:
    """Text one contact at the number their text consent was given for. The consent gate
    and the quiet hours apply; a text that did not go says why."""
    return MessagingMessageModel.of(
        await client.messaging.send_text(
            client.tenant_id,
            by=client.user_id,
            contact_id=body.contact_id,
            body=body.body,
            purpose=body.purpose,
        )
    )


class MessagingNumberTextBody(BaseModel):
    number: str = Field(min_length=10, max_length=20)
    body: str = Field(min_length=1, max_length=1600)


@router.post("/numbers/texts", **SEND)
async def send_messaging_number_text(
    body: MessagingNumberTextBody, client: Client
) -> MessagingMessageModel:
    """Answer a number that texted in and is not tied to a contact yet: a reply only, while
    its last text came in within 30 days and it has not said STOP. A number of a contact is
    texted from that contact's conversation; a number that never texted in, never."""
    return MessagingMessageModel.of(
        await client.messaging.send_to_number(
            client.tenant_id, by=client.user_id, number=body.number, body=body.body
        )
    )


# ---- a person's marks on texting conversations --------------------------------------


class MessagingMarkModel(BaseModel):
    contact_id: UUID | None
    number: str
    """The number as it was asked for; empty for a contact's conversation."""
    unread: bool
    archived: bool
    favourite: bool
    updated_at: datetime

    @classmethod
    def of(cls, mark: ConversationMark) -> MessagingMarkModel:
        return cls(
            contact_id=mark.contact_id,
            number=mark.number,
            unread=mark.unread,
            archived=mark.archived,
            favourite=mark.favourite,
            updated_at=mark.updated_at,
        )


class MessagingMarksBody(BaseModel):
    contact_ids: list[UUID] = Field(default_factory=list, max_length=200)
    numbers: list[str] = Field(default_factory=list, max_length=200)


class MessagingMarksResponse(BaseModel):
    marks: list[MessagingMarkModel]
    """Only the conversations the person marked."""


class MessagingMarkBody(BaseModel):
    contact_id: UUID | None = None
    number: str = Field(default="", max_length=20)
    unread: bool | None = None
    archived: bool | None = None
    favourite: bool | None = None


@router.post("/conversation-marks/lookup", **SEE)
async def lookup_messaging_marks(
    body: MessagingMarksBody, client: Client
) -> MessagingMarksResponse:
    """The person's own marks (unread, archived, favourite) on these conversations."""
    found = await client.messaging.marks(
        client.tenant_id, client.user_id, body.contact_ids, body.numbers
    )
    return MessagingMarksResponse(marks=[MessagingMarkModel.of(m) for m in found])


@router.put("/conversation-marks", **SEE)
async def save_messaging_mark(body: MessagingMarkBody, client: Client) -> MessagingMarkModel:
    """Change the person's own mark on one conversation, a contact's or a number's; a
    field left out stays as it was."""
    return MessagingMarkModel.of(
        await client.messaging.mark(
            client.tenant_id,
            client.user_id,
            contact_id=body.contact_id,
            number=body.number,
            unread=body.unread,
            archived=body.archived,
            favourite=body.favourite,
        )
    )


# ---- a document by secure link ----------------------------------------------------------


class MessagingDocumentLinkModel(BaseModel):
    id: UUID
    document_id: UUID
    contact_id: UUID
    message_id: UUID | None
    created_at: datetime
    created_by: UUID
    expires_at: datetime
    revoked_at: datetime | None
    revoked_by: UUID | None
    opened: int
    """How many times the link was opened."""
    last_opened_at: datetime | None

    @classmethod
    def of(cls, link: DocumentLink) -> MessagingDocumentLinkModel:
        return cls(
            id=link.id,
            document_id=link.document_id,
            contact_id=link.contact_id,
            message_id=link.message_id,
            created_at=link.created_at,
            created_by=link.created_by,
            expires_at=link.expires_at,
            revoked_at=link.revoked_at,
            revoked_by=link.revoked_by,
            opened=link.opened,
            last_opened_at=link.last_opened_at,
        )


class MessagingDocumentLinksResponse(BaseModel):
    links: list[MessagingDocumentLinkModel]
    """Newest first. The link itself is never shown again: only the text carried it."""


class MessagingDocumentBody(BaseModel):
    contact_id: UUID
    document_id: UUID
    days: int = Field(default=3, ge=1, le=14)
    """How many days the link works."""


class MessagingDocumentSentResponse(BaseModel):
    link: MessagingDocumentLinkModel
    message: MessagingMessageModel


@router.post("/document-links", **SEND)
async def send_messaging_document(
    body: MessagingDocumentBody, client: Client
) -> MessagingDocumentSentResponse:
    """Text a contact a secure, expiring link to one of their own documents."""
    link, message = await client.messaging.send_document(
        client.tenant_id,
        by=client.user_id,
        contact_id=body.contact_id,
        document_id=body.document_id,
        days=body.days,
    )
    return MessagingDocumentSentResponse(
        link=MessagingDocumentLinkModel.of(link), message=MessagingMessageModel.of(message)
    )


class MessagingRecordBody(BaseModel):
    channel: Literal["text", "email", "voice"]
    """`voice` asks for a call: it is recorded and held until calls are connected."""
    body: str = Field(min_length=1, max_length=1600)
    purpose: Literal["transactional", "care", "marketing"] = "care"
    document_ids: list[UUID] = Field(default_factory=list, max_length=10)
    """The contact's own documents, sent as secure, expiring links."""
    days: int = Field(default=3, ge=1, le=14)


class MessagingRecordSentResponse(BaseModel):
    message: MessagingMessageModel
    links: list[MessagingDocumentLinkModel]


@router.post("/contacts/{contact_id}/send", **SEND)
async def send_messaging_from_record(
    contact_id: UUID, body: MessagingRecordBody, client: Client
) -> MessagingRecordSentResponse:
    """Message a contact from their record by text, email or a call request, with chosen
    documents as secure links. The allowed-channels rule decides first; a message that did
    not go says why."""
    message, links = await client.messaging.send_to_contact(
        client.tenant_id,
        by=client.user_id,
        contact_id=contact_id,
        channel=body.channel,
        body=body.body,
        purpose=body.purpose,
        document_ids=body.document_ids,
        days=body.days,
    )
    return MessagingRecordSentResponse(
        message=MessagingMessageModel.of(message),
        links=[MessagingDocumentLinkModel.of(link) for link in links],
    )


@router.get("/document-links", **SEE)
async def list_messaging_document_links(
    client: Client, contact_id: UUID | None = None, document_id: UUID | None = None
) -> MessagingDocumentLinksResponse:
    found = await client.messaging.document_links(
        client.tenant_id, contact_id=contact_id, document_id=document_id
    )
    return MessagingDocumentLinksResponse(links=[MessagingDocumentLinkModel.of(k) for k in found])


@router.post("/document-links/{link_id}/revoke", **SEND)
async def revoke_messaging_document_link(
    link_id: UUID, client: Client
) -> MessagingDocumentLinkModel:
    """Take a link back: it no longer opens."""
    return MessagingDocumentLinkModel.of(
        await client.messaging.revoke_link(client.tenant_id, link_id, by=client.user_id)
    )


# ---- phone-number lookup (a paid add-on) ------------------------------------------------


class MessagingLookupBody(BaseModel):
    number: str = Field(min_length=7, max_length=20)


class MessagingPhoneLineModel(BaseModel):
    number: str
    valid: bool
    line_type: str
    """mobile, landline, voip or unknown. Only a mobile takes texts."""
    carrier: str


@router.post("/lookup", **SEND)
async def lookup_messaging_number(
    body: MessagingLookupBody, client: Client
) -> MessagingPhoneLineModel:
    """Whether a number is a mobile, a landline or an internet number, and its carrier.
    A paid add-on of the text provider: 503 until it is switched on."""
    found = await client.messaging.lookup_number(body.number)
    return MessagingPhoneLineModel(
        number=found.number, valid=found.valid, line_type=found.line_type, carrier=found.carrier
    )


# ---- broadcasts -------------------------------------------------------------------------


class MessagingBroadcastModel(BaseModel):
    id: UUID
    name: str
    body: str
    purpose: str
    contact_ids: list[UUID]
    status: str
    """draft, approved or cancelled."""
    created_at: datetime
    created_by: UUID
    updated_at: datetime
    updated_by: UUID | None
    approved_at: datetime | None
    approved_by: UUID | None
    cancelled_at: datetime | None
    cancelled_by: UUID | None
    cancel_reason: str
    counts: dict[str, int]
    """How many of its texts are in each status, once approved."""

    @classmethod
    def of(cls, view: BroadcastView) -> MessagingBroadcastModel:
        b = view.broadcast
        return cls(
            id=b.id,
            name=b.name,
            body=b.body,
            purpose=b.purpose,
            contact_ids=list(b.contact_ids),
            status=b.status,
            created_at=b.created_at,
            created_by=b.created_by,
            updated_at=b.updated_at,
            updated_by=b.updated_by,
            approved_at=b.approved_at,
            approved_by=b.approved_by,
            cancelled_at=b.cancelled_at,
            cancelled_by=b.cancelled_by,
            cancel_reason=b.cancel_reason,
            counts=dict(view.counts),
        )


class MessagingBroadcastsResponse(BaseModel):
    broadcasts: list[MessagingBroadcastModel]
    total: int


class MessagingBroadcastBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=1600)
    purpose: Literal["care", "marketing"] = "care"
    contact_ids: list[UUID] = Field(min_length=1, max_length=1000)


class MessagingReasonBody(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


@router.get("/broadcasts", **SEE)
async def list_messaging_broadcasts(
    client: Client,
    status: Annotated[str | None, Query(max_length=20)] = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> MessagingBroadcastsResponse:
    found, total = await client.messaging.broadcast_list(
        client.tenant_id, status=status, limit=limit, offset=offset
    )
    return MessagingBroadcastsResponse(
        broadcasts=[MessagingBroadcastModel.of(BroadcastView(b, {})) for b in found], total=total
    )


@router.post("/broadcasts", **SEND)
async def add_messaging_broadcast(
    body: MessagingBroadcastBody, client: Client
) -> MessagingBroadcastModel:
    """A draft. Nothing is sent until a second person approves it."""
    return MessagingBroadcastModel.of(
        await client.messaging.write_broadcast(
            client.tenant_id,
            by=client.user_id,
            name=body.name,
            body=body.body,
            purpose=body.purpose,
            contact_ids=body.contact_ids,
        )
    )


@router.get("/broadcasts/{broadcast_id}", **SEE)
async def get_messaging_broadcast(broadcast_id: UUID, client: Client) -> MessagingBroadcastModel:
    return MessagingBroadcastModel.of(
        await client.messaging.broadcast(client.tenant_id, broadcast_id)
    )


@router.put("/broadcasts/{broadcast_id}", **SEND)
async def change_messaging_broadcast(
    broadcast_id: UUID, body: MessagingBroadcastBody, client: Client
) -> MessagingBroadcastModel:
    """Change a draft."""
    return MessagingBroadcastModel.of(
        await client.messaging.write_broadcast(
            client.tenant_id,
            by=client.user_id,
            name=body.name,
            body=body.body,
            purpose=body.purpose,
            contact_ids=body.contact_ids,
            broadcast_id=broadcast_id,
        )
    )


@router.post("/broadcasts/{broadcast_id}/approve", **APPROVE_BROADCASTS)
async def approve_messaging_broadcast(
    broadcast_id: UUID, client: Client
) -> MessagingBroadcastModel:
    """A second person approves the draft; its texts then go, each through the consent gate
    and the quiet hours. The person who wrote or last changed it is refused."""
    return MessagingBroadcastModel.of(
        await client.messaging.approve_broadcast(client.tenant_id, broadcast_id, by=client.user_id)
    )


@router.post("/broadcasts/{broadcast_id}/cancel", **SEND)
async def cancel_messaging_broadcast(
    broadcast_id: UUID, body: MessagingReasonBody, client: Client
) -> MessagingBroadcastModel:
    """Cancel a draft, or stop an approved broadcast's texts still waiting."""
    return MessagingBroadcastModel.of(
        await client.messaging.cancel_broadcast(
            client.tenant_id, broadcast_id, by=client.user_id, reason=body.reason
        )
    )


# ---- when a contact prefers to be reached --------------------------------------------------


class MessagingContactTimesModel(BaseModel):
    set: bool
    """Whether the contact named times; when not, messages go at any time outside the
    quiet hours."""
    starts: str = ""
    ends: str = ""
    days: list[int] = Field(default_factory=list)
    """ISO weekdays (1 Monday to 7 Sunday); empty for every day."""
    text: str = ""
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    @classmethod
    def of(cls, times: ContactTimes | None) -> MessagingContactTimesModel:
        if times is None:
            return cls(set=False)
        return cls(
            set=True,
            starts=times.starts,
            ends=times.ends,
            days=list(times.days),
            text=times.text,
            updated_at=times.updated_at,
            updated_by=times.updated_by,
        )


class MessagingContactTimesBody(BaseModel):
    starts: str = Field(min_length=5, max_length=5)
    ends: str = Field(min_length=5, max_length=5)
    days: list[int] = Field(default_factory=list, max_length=7)


@router.get("/contacts/{contact_id}/times", **SEE)
async def get_messaging_contact_times(
    contact_id: UUID, client: Client
) -> MessagingContactTimesModel:
    """When the contact prefers to be texted or called."""
    return MessagingContactTimesModel.of(
        await client.messaging.contact_times(client.tenant_id, contact_id)
    )


@router.put("/contacts/{contact_id}/times", **SEND)
async def save_messaging_contact_times(
    contact_id: UUID, body: MessagingContactTimesBody, client: Client
) -> MessagingContactTimesModel:
    """A care or marketing text or call outside these times waits for their next start; a
    message the contact asked for goes at once."""
    return MessagingContactTimesModel.of(
        await client.messaging.save_contact_times(
            client.tenant_id,
            by=client.user_id,
            contact_id=contact_id,
            starts=body.starts,
            ends=body.ends,
            days=body.days,
        )
    )


@router.delete("/contacts/{contact_id}/times", **SEND)
async def clear_messaging_contact_times(
    contact_id: UUID, client: Client
) -> MessagingContactTimesModel:
    """Forget the contact's times: messages go at any time outside the quiet hours."""
    await client.messaging.clear_contact_times(client.tenant_id, contact_id)
    return MessagingContactTimesModel.of(None)
