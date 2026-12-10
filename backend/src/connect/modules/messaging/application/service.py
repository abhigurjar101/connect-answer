"""The messaging use cases: templates, the record of messages, the one send path with its
consent gate and quiet hours, and replies that come in.

Who may do it is decided before the call, by the route's permission or by the calling
module. Every call names the organization, and a message or template of another
organization is answered as not found. A message is never deleted. Nothing here logs an
address or the words of a message.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from connect.integrations.ports import (
    CallbackMessaging,
    DeliveryState,
    DeliveryStatus,
    NotConnected,
    OutsideSystemError,
    PhoneLine,
    PhoneLookup,
)
from connect.integrations.ports import PatientMessaging as Provider
from connect.modules.messaging.application.ports import (
    BranchZone,
    BroadcastStore,
    ChannelRule,
    ConsentRule,
    ContactConsent,
    ContactTimesStore,
    DocumentFiles,
    LinkStore,
    MessagingStore,
    ReplyRouter,
    SharedLinks,
)
from connect.modules.messaging.application.recipients import RecipientGate, SendFacts
from connect.modules.messaging.application.template_versions import (
    TemplateVersions,
    TemplateVersionStore,
)
from connect.modules.messaging.domain import broadcasts as broadcast_rules
from connect.modules.messaging.domain import links as link_rules
from connect.modules.messaging.domain import own_templates
from connect.modules.messaging.domain.broadcasts import Broadcast, check_approval, check_change
from connect.modules.messaging.domain.contact_times import (
    ContactTimes,
    clean_contact_times,
    wait_for_contact,
)
from connect.modules.messaging.domain.conversations import (
    MAX_MARKS_ASKED,
    REPLY_DAYS,
    ConversationMark,
    mark_target,
    number_address,
    number_refusal,
)
from connect.modules.messaging.domain.links import DocumentLink, LinkClaim, check_days, sign_link
from connect.modules.messaging.domain.messages import (
    DEFAULT_KEYWORDS,
    GATED,
    SENDING,
    Attempt,
    Channel,
    GateAnswer,
    Keyword,
    Keywords,
    Message,
    Outgoing,
    QuietHours,
    Reach,
    ReplyAnswer,
    Source,
    Status,
    clean_asks,
    clean_quiet_hours,
    clean_record_type,
    fallback_why,
    keyword,
    phone_digits,
    quiet_applies,
    quiet_until,
    refusal,
)
from connect.modules.messaging.domain.templates import (
    Purpose,
    Template,
    TemplateDef,
    clean_body,
    next_version,
    render,
)
from connect.platform.audit import AuditLog
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.time import utcnow
from connect.platform.messaging.business_events import BusinessEvents, actor_of
from connect.platform.messaging.contracts import COMMUNICATION_FAILED, PATIENT_CONTACTED

MAX_PAGE = 200
RETRYABLE: tuple[Status, ...] = ("failed", "blocked", "not_connected", "held")
"""`held`: waited for a person to confirm its recipient (the recipient check)."""
"""A message in one of these did not go, and may be sent again."""
NOT_GONE: tuple[Status, ...] = ("failed", "blocked", "not_connected", "no_consent")
"""A message in one of these did not reach the person: Connect Intelligence is told."""


@dataclass(frozen=True, slots=True)
class TemplateView:
    """A registered template with the client's wording, if they changed it."""

    definition: TemplateDef
    saved: Template | None

    @property
    def body(self) -> str:
        return self.saved.body if self.saved else ""

    @property
    def version(self) -> int:
        return self.saved.version if self.saved else 0

    @property
    def updated_at(self) -> datetime | None:
        return self.saved.updated_at if self.saved else None


@dataclass(frozen=True, slots=True)
class Inbound:
    """A reply that came in, and what it changed."""

    message: Message
    keyword: Keyword | None
    changed: tuple[UUID, ...]
    """The contacts whose text consent the reply turned off or on."""
    answer: ReplyAnswer | None = None
    """What the module whose question it answered did with it."""
    duplicate: bool = False
    """The provider sent this reply before: nothing was done again."""


@dataclass(frozen=True, slots=True)
class BroadcastView:
    broadcast: Broadcast
    counts: Mapping[str, int]
    """How many of its messages are in each status (empty while it is a draft)."""


@dataclass(frozen=True, slots=True)
class LinkSettings:
    """How a document's secure link is made: the key it is signed with (only the server
    holds it) and the address the token is put after."""

    key: bytes
    base_url: str


class MessagingService:
    def __init__(
        self,
        store: MessagingStore,
        consent: ContactConsent,
        *,
        provider: Provider | None = None,
        delivery: DeliveryStatus | None = None,
        templates: Sequence[TemplateDef] = (),
        zones: BranchZone | None = None,
        self_retrying: Collection[str] = (),
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
        keywords: Keywords = DEFAULT_KEYWORDS,
        routers: Mapping[str, ReplyRouter] | None = None,
        broadcasts: BroadcastStore | None = None,
        links: LinkStore | None = None,
        documents: DocumentFiles | None = None,
        link_settings: LinkSettings | None = None,
        status_callback: Callable[[UUID], str] | None = None,
        lookup: PhoneLookup | None = None,
        shared_links: SharedLinks | None = None,
        contact_times: ContactTimesStore | None = None,
        channels: ChannelRule | None = None,
        permission: ConsentRule | None = None,
        events: BusinessEvents | None = None,
        recipients: RecipientGate | None = None,
        versions: TemplateVersionStore | None = None,
        audit: AuditLog | None = None,
    ) -> None:
        # The recipient check before patient data leaves (off for every organization until
        # an administrator switches it on). None: not asked, as before.
        self._recipients = recipients
        # Every saved wording kept as a version, with its approval and the switch "new
        # wording is used only once approved" (t_0107, off for every organization). None:
        # wording is saved as it always was, with no versions kept.
        self._template_versions = (
            TemplateVersions(versions, store, audit=audit, now=now) if versions else None
        )
        # Connect Intelligence is told of each outgoing message's outcome (sent, delivered,
        # or why it did not go), ids and codes only, on the tenant's outbox in the same
        # transaction. None: nobody is told.
        self._business = events
        # Contact permission of `contacts` (consent events, the outbound setting, call
        # terms), asked before every message when wired; it also says why a message went.
        self._permission = permission
        self._shared = shared_links
        self._store = store
        self._consent = consent
        self._provider = provider
        self._delivery = delivery
        self._defs = {
            (d.owner, d.key, d.channel): d for d in (*templates, *own_templates.TEMPLATES)
        }
        self._zones = zones
        self._self_retrying = frozenset(self_retrying)
        self._now = now
        self._new_id = new_id
        self._keywords = keywords
        # The module that asked a question, by its name, given the reply that answers it.
        self._routers = dict(routers or {})
        self._broadcasts = broadcasts
        self._links = links
        self._documents = documents
        self._link_settings = link_settings
        # The organization's own address for the provider's delivery reports.
        self._status_callback = status_callback
        # Phone-number lookup: a paid add-on, None until a client pays for it.
        self._lookup = lookup
        # The shared "allowed channels" rule of contacts, asked before every message.
        self._channels = channels
        # When each contact prefers to be texted or called.
        self._contact_times = contact_times

    # ---- when a contact prefers to be reached ------------------------------------------

    def _times_store(self) -> ContactTimesStore:
        if self._contact_times is None:
            raise ServiceUnavailableError("preferred contact times are not set up")
        return self._contact_times

    async def contact_times(self, tenant_id: UUID, contact_id: UUID) -> ContactTimes | None:
        return await self._times_store().contact_times(tenant_id, contact_id)

    async def save_contact_times(
        self,
        tenant_id: UUID,
        *,
        by: UUID,
        contact_id: UUID,
        starts: str,
        ends: str,
        days: Sequence[int] = (),
    ) -> ContactTimes:
        """When the contact prefers to be texted or called. A care or marketing text or
        call outside it waits for its next start."""
        reach = await self._consent.reach(tenant_id, contact_id)
        if not reach.found:
            raise NotFoundError("that contact is not in your records")
        begins, finishes, chosen = clean_contact_times(starts, ends, tuple(days))
        times = ContactTimes(
            contact_id=contact_id,
            starts=begins,
            ends=finishes,
            days=chosen,
            updated_at=self._now(),
            updated_by=by,
        )
        await self._times_store().save_contact_times(tenant_id, times)
        return times

    async def clear_contact_times(self, tenant_id: UUID, contact_id: UUID) -> None:
        await self._times_store().clear_contact_times(tenant_id, contact_id)

    def connected(self) -> bool:
        """Whether a text and email provider is connected."""
        return self._provider is not None

    def delivery_state(self, provider_ref: str) -> DeliveryState | None:
        """What the provider said about a message when it took it."""
        if self._delivery is None or not provider_ref:
            return None
        return self._delivery.delivery_state(provider_ref)

    # ---- templates ----------------------------------------------------------------------

    def _definition(self, owner: str, key: str, channel: str) -> TemplateDef:
        found = self._defs.get((owner, key, channel))
        if found is None:
            raise NotFoundError("there is no such template")
        return found

    async def templates(self, tenant_id: UUID, owner: str | None = None) -> list[TemplateView]:
        """Every registered template, in the order the modules registered them."""
        saved = {
            (t.owner, t.key, t.channel): t for t in await self._store.templates(tenant_id, owner)
        }
        return [
            TemplateView(definition, saved.get(ident))
            for ident, definition in self._defs.items()
            if owner is None or definition.owner == owner
        ]

    async def template(self, tenant_id: UUID, owner: str, key: str, channel: str) -> TemplateView:
        definition = self._definition(owner, key, channel)
        return TemplateView(definition, await self._store.template(tenant_id, owner, key, channel))

    async def save_template(
        self, tenant_id: UUID, owner: str, key: str, channel: str, body: str, *, by: UUID
    ) -> TemplateView:
        """Save a client's wording. Empty, or the built-in wording itself, goes back to the
        built-in wording. Each save that changes something is a new version."""
        definition = self._definition(owner, key, channel)
        text = clean_body(definition, body)
        if text and text == definition.built_in:
            text = ""
        before = await self._store.template(tenant_id, owner, key, channel)
        if (before is not None and before.body == text) or (before is None and not text):
            return TemplateView(definition, before)
        saved = Template(
            tenant_id=tenant_id,
            owner=owner,
            key=key,
            channel=channel,
            body=text,
            version=next_version(before),
            updated_at=self._now(),
            updated_by=by,
        )
        if self._template_versions is not None:
            return TemplateView(definition, await self._template_versions.keep(saved, before))
        await self._store.save_template(saved)
        return TemplateView(definition, saved)

    async def reset_template(
        self, tenant_id: UUID, owner: str, key: str, channel: str, *, by: UUID
    ) -> TemplateView:
        return await self.save_template(tenant_id, owner, key, channel, "", by=by)

    # ---- what a module (Intake) uses for its own wording --------------------------------

    async def saved_templates(self, tenant_id: UUID, owner: str) -> list[Template]:
        return await self._store.templates(tenant_id, owner)

    async def saved_template(
        self, tenant_id: UUID, owner: str, key: str, channel: str
    ) -> Template | None:
        return await self._store.template(tenant_id, owner, key, channel)

    async def put_template(self, template: Template) -> None:
        """Keep a module's wording as it checked and numbered it."""
        if self._template_versions is not None:
            before = await self._store.template(
                template.tenant_id, template.owner, template.key, template.channel
            )
            await self._template_versions.keep(template, before)
            return
        await self._store.save_template(template)

    @property
    def template_versions(self) -> TemplateVersions:
        """The version history and approval of templates (t_0107)."""
        if self._template_versions is None:
            raise ServiceUnavailableError("template versions are not kept here")
        return self._template_versions

    # ---- the record of messages ---------------------------------------------------------

    async def _event(
        self, message: Message, *, by: UUID | None = None, problem: str | None = None
    ) -> None:
        await self._store.add_attempt(
            Attempt(
                id=self._new_id(),
                tenant_id=message.tenant_id,
                message_id=message.id,
                at=self._now(),
                status=message.status,
                provider_ref=message.provider_ref,
                problem=(message.problem if problem is None else problem)[:500],
                by=by,
            )
        )
        self._tell(message, by)

    def _tell(self, message: Message, by: UUID | None) -> None:
        """Tell Connect Intelligence how an outgoing message went: the record it is about,
        the channel and status, the module and template. Never the words, the address or
        the problem text."""
        if self._business is None or message.direction != "out":
            return
        if message.status in SENDING:
            event = PATIENT_CONTACTED
        elif message.status in NOT_GONE:
            event = COMMUNICATION_FAILED
        else:
            return
        kind, ref = actor_of(by or message.sent_by, message.employee)
        self._business.emit(
            message.tenant_id,
            event,
            record_type=message.record_type,
            record_id=message.record_id,
            actor_kind=kind,
            actor_ref=ref,
            code=message.channel,
            outcome=message.status,
            attributes={
                "message_id": message.id,
                "module": message.module,
                "purpose": message.purpose,
                "audience": message.audience,
                "template": message.template_key,
                "attempt": message.attempt,
            },
        )

    async def record(self, message: Message) -> None:
        """Keep a message that is not sent now: one scheduled, held, cancelled, or one
        that could not go."""
        kept = replace(
            message,
            record_type=clean_record_type(message.record_type),
            problem=message.problem[:500],
        )
        await self._store.add_message(kept)
        await self._event(kept, by=message.sent_by)

    async def update(self, message: Message) -> None:
        """A module's own settling of its message: its status, times, provider reference
        and problem. A change of status is added to the message's history."""
        before = await self._store.get_message(message.tenant_id, message.id)
        if before is None:
            raise NotFoundError("message not found")
        kept = replace(message, problem=message.problem[:500])
        await self._store.save_message(kept)
        if before.status != kept.status:
            await self._event(kept)

    async def get(self, tenant_id: UUID, message_id: UUID) -> Message | None:
        return await self._store.get_message(tenant_id, message_id)

    async def existing(self, tenant_id: UUID, message_id: UUID) -> Message:
        found = await self._store.get_message(tenant_id, message_id)
        if found is None:
            raise NotFoundError("message not found")
        return found

    async def for_record(
        self, tenant_id: UUID, record_type: str, record_id: UUID, *, limit: int = 500
    ) -> list[Message]:
        """Every message about this record, newest first."""
        found, _total = await self._store.messages(
            tenant_id, record_type=record_type, record_id=record_id, limit=limit
        )
        return found

    async def module_messages(
        self, tenant_id: UUID, module: str, template_key: str, *, limit: int = 5000
    ) -> list[Message]:
        """A module's messages of one template, newest first."""
        found, _total = await self._store.messages(
            tenant_id, module=module, template_key=template_key, limit=limit
        )
        return found

    async def page(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID | None = None,
        record_type: str | None = None,
        record_id: UUID | None = None,
        channel: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Message], int]:
        """One page of a contact's or a record's messages, newest first; only one channel's
        when `channel` is given."""
        if contact_id is None and (record_type is None or record_id is None):
            raise ValidationError("name a contact, or a record by its type and id")
        return await self._store.messages(
            tenant_id,
            contact_id=contact_id,
            record_type=clean_record_type(record_type) if record_type else None,
            record_id=record_id,
            channel=channel,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def attempts(self, tenant_id: UUID, message_id: UUID) -> list[Attempt]:
        await self.existing(tenant_id, message_id)
        return await self._store.attempts(tenant_id, message_id)

    async def module_due(self, tenant_id: UUID, module: str, now: datetime) -> list[Message]:
        """A module's scheduled messages whose time has come, which it writes and sends
        again itself (their words are not kept)."""
        return await self._store.due(tenant_id, now, module=module, words_kept=False, limit=200)

    async def due(self, tenant_id: UUID) -> list[Message]:
        """The scheduled messages messaging sends itself: their words are kept."""
        return await self._store.due(
            tenant_id, self._now(), module=None, words_kept=True, limit=200
        )

    async def by_provider(self, tenant_id: UUID, provider_ref: str) -> Message | None:
        if not provider_ref:
            return None
        return await self._store.by_provider(tenant_id, provider_ref)

    async def repoint(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        await self._store.repoint(tenant_id, from_id, to_id)

    # ---- the one send path --------------------------------------------------------------

    async def quiet_hours(self, tenant_id: UUID) -> QuietHours:
        return await self._store.quiet_hours(tenant_id) or QuietHours()

    async def save_quiet_hours(
        self,
        tenant_id: UUID,
        start: str,
        end: str,
        *,
        by: UUID,
        keyword_replies: bool | None = None,
    ) -> QuietHours:
        """The quiet hours, and whether STOP, START and HELP are answered with the client's
        own wording (left as it is when not given)."""
        begins, ends = clean_quiet_hours(start, end)
        before = await self.quiet_hours(tenant_id)
        hours = QuietHours(
            start=begins,
            end=ends,
            keyword_replies=before.keyword_replies if keyword_replies is None else keyword_replies,
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save_quiet_hours(tenant_id, hours)
        return hours

    async def _zone(self, tenant_id: UUID, contact_zone: str) -> str:
        if contact_zone:
            return contact_zone
        return await self._zones.time_zone(tenant_id) if self._zones is not None else ""

    async def _start(self, out: Outgoing) -> tuple[Message, bool]:
        """The message to settle, and whether it is already on file."""
        values: dict[str, Any] = {
            "channel": out.channel,
            "contact_id": out.contact_id,
            "address": out.address,
            "purpose": out.purpose,
            "module": out.module,
            "employee": out.employee,
            "template_key": out.template_key,
            "template_version": out.template_version,
            "audience": out.audience,
            "body": out.body if out.keep_words else "",
            "consent_purpose": out.consent_purpose,
            "ai_voice": out.ai_voice,
            "recorded": out.recorded,
        }
        asks = clean_asks(out.asks)
        if asks:
            values["asks"] = asks
            values["reply_until"] = self._now() + timedelta(days=max(1, min(out.reply_days, 60)))
        if out.message_id is not None:
            found = await self._store.get_message(out.tenant_id, out.message_id)
            if found is not None:
                return replace(found, **values), True
        return (
            Message(
                id=out.message_id or self._new_id(),
                tenant_id=out.tenant_id,
                status="queued",
                created_at=self._now(),
                record_type=clean_record_type(out.record_type),
                record_id=out.record_id,
                attempt=out.attempt,
                final=out.final,
                key=out.key,
                sent_by=out.sent_by,
                source=_source(out),
                **values,
            ),
            False,
        )

    async def _settle(
        self,
        message: Message,
        status: Status,
        on_file: bool,
        *,
        by: UUID | None = None,
        **changes: Any,
    ) -> Message:
        settled = replace(
            message,
            status=status,
            sent_at=self._now() if status in SENDING else message.sent_at,
            **changes,
        )
        settled = replace(settled, problem=settled.problem[:500])
        if on_file:
            await self._store.save_message(settled)
        else:
            await self._store.add_message(settled)
        await self._event(settled, by=by)
        return settled

    async def send(self, out: Outgoing) -> Message:
        """Send one message now, the only way one leaves. The contact's consent is asked
        first: a refusal is kept as `blocked` with its reason and nothing is sent. A care or
        marketing text or call during the quiet hours waits, `scheduled` until they end.
        A provider's failure is kept, then raised."""
        if out.channel not in GATED:
            raise ValidationError(f"{out.channel} is not sent through messaging")
        message, on_file = await self._start(out)
        by = out.sent_by
        if out.contact_id is None:
            return await self._settle(
                message, "blocked", on_file, by=by, problem="the message names no contact"
            )
        reach = await self._consent.reach(out.tenant_id, out.contact_id)
        answer = await self._gate(out, reach)
        if answer.refusal:
            return await self._settle(
                message, "blocked", on_file, by=by, problem=answer.refusal, allowed_why=""
            )
        message = replace(message, allowed_why=answer.why[:500])
        if self._recipients is not None and out.channel in ("text", "email") and out.carries_phi:
            verdict = await self._recipients.check(
                out.tenant_id,
                SendFacts(
                    channel=out.channel,
                    address=out.address,
                    module=out.module or "messaging",
                    record_type="messaging_message",
                    record_id=message.id,
                    contact_id=out.contact_id,
                ),
            )
            if verdict.waits:
                return await self._settle(message, "held", on_file, by=by, problem=verdict.why)
        if quiet_applies(out.purpose, out.channel):
            hours = await self.quiet_hours(out.tenant_id)
            until = quiet_until(
                self._now(), hours, await self._zone(out.tenant_id, reach.time_zone)
            )
            if until is not None:
                return await self._settle(
                    message, "scheduled", on_file, by=by, not_before=until, problem=""
                )
            if self._contact_times is not None:
                times = await self._contact_times.contact_times(out.tenant_id, out.contact_id)
                wait = (
                    wait_for_contact(
                        self._now(), times, await self._zone(out.tenant_id, reach.time_zone)
                    )
                    if times is not None
                    else None
                )
                if wait is not None:
                    return await self._settle(
                        message, "scheduled", on_file, by=by, not_before=wait, problem=""
                    )
        if out.channel == "voice":
            return await self._settle(
                message, "not_connected", on_file, by=by, problem="calls are not sent yet"
            )
        return await self._deliver(out, message, on_file)

    async def _gate(self, out: Outgoing, reach: Reach) -> GateAnswer:
        """The consent gate: contact permission when the host wired it, else the shared
        "allowed channels" rule, else messaging's own copy. What a sender asks beyond the
        message's purpose (a consent purpose, an AI voice, a recording) needs contact
        permission: without it the message does not go."""
        assert out.contact_id is not None
        if self._permission is not None:
            return await self._permission.verdict(
                out.tenant_id,
                out.contact_id,
                purpose=out.purpose,
                channel=out.channel,
                address=out.address,
                consent_purpose=out.consent_purpose,
                ai_voice=out.ai_voice,
                recorded=out.recorded,
            )
        if out.consent_purpose or out.ai_voice or out.recorded:
            return GateAnswer(refusal="contact permission is not set up here")
        if self._channels is not None:
            reason = await self._channels.refusal(
                out.tenant_id,
                out.contact_id,
                purpose=out.purpose,
                channel=out.channel,
                address=out.address,
            )
        else:
            reason = refusal(out.purpose, out.channel, out.address, reach)
        return GateAnswer(
            refusal=reason, why="" if reason else fallback_why(out.purpose, out.channel)
        )

    async def send_to_professional(self, out: Outgoing) -> Message:
        """A one-time code or a sign-in link to an outside professional (a doctor, or a
        person at a facility or lab), who is not a contact: only `transactional` texts and
        emails the person asked for, with no contact named. There is no contact consent to
        ask and no quiet hours, as for any reply a person asked for; the record is kept the
        same way, with the audience `professional`; or `visitor`, for a website chat
        visitor's code."""
        if out.channel not in ("text", "email"):
            raise ValidationError("a professional gets a code by text or email only")
        if out.purpose != "transactional" or out.contact_id is not None:
            raise ValidationError("only a message the professional asked for goes this way")
        audience = "visitor" if out.audience == "visitor" else "professional"
        message, on_file = await self._start(replace(out, audience=audience))
        message = replace(
            message,
            allowed_why="a code or sign-in link the person asked for; they are not a contact, "
            "so no contact consent applies",
        )
        return await self._deliver(out, message, on_file)

    async def _deliver(self, out: Outgoing, message: Message, on_file: bool) -> Message:
        by = out.sent_by
        provider = self._provider
        if provider is None:
            await self._settle(
                message, "not_connected", on_file, by=by, problem="messaging is not connected"
            )
            raise NotConnected("Patient messaging is not connected yet")
        channel: Channel = out.channel
        callback = (
            self._status_callback(out.tenant_id)
            if self._status_callback is not None and channel == "text"
            else ""
        )
        try:
            if callback and isinstance(provider, CallbackMessaging):
                reference = await asyncio.to_thread(
                    provider.send_with_callback,
                    channel=channel,
                    to=out.address,
                    body=out.body,
                    idempotency_key=out.idempotency_key,
                    status_callback=callback,
                )
            else:
                reference = await asyncio.to_thread(
                    provider.send,
                    channel=channel,
                    to=out.address,
                    body=out.body,
                    idempotency_key=out.idempotency_key,
                )
        except OutsideSystemError as error:
            status: Status = "not_connected" if isinstance(error, NotConnected) else "failed"
            await self._settle(message, status, on_file, by=by, problem=str(error))
            raise
        state = self.delivery_state(reference)
        return await self._settle(
            message, state or "sent", on_file, by=by, provider_ref=reference, problem=""
        )

    async def resend(self, tenant_id: UUID, message_id: UUID, *, by: UUID) -> Message:
        """A person sends again a message that did not go. It goes through the same gate.
        A module that sends its own messages again (Intake) does so itself, and a message
        whose words were not kept cannot be sent again from here."""
        message = await self.existing(tenant_id, message_id)
        if message.direction != "out":
            raise ConflictError("a message that came in cannot be sent")
        if message.status not in RETRYABLE:
            raise ConflictError("only a message that did not go can be sent again")
        if message.module in self._self_retrying:
            raise ConflictError(
                f"{message.module.capitalize()} sends this message again itself. Use its "
                "own screen."
            )
        if not message.body:
            raise ConflictError("the words of this message were not kept, so it cannot be resent")
        tries = len(await self._store.attempts(tenant_id, message_id))
        try:
            return await self.send(self._again(message, f"{message.id}:resend:{tries}", by))
        except OutsideSystemError:
            return await self.existing(tenant_id, message_id)

    def _again(self, message: Message, key: str, by: UUID | None) -> Outgoing:
        channel = message.channel
        if channel not in GATED:
            raise ConflictError(f"{channel} is not sent through messaging")
        return Outgoing(
            tenant_id=message.tenant_id,
            channel=channel,
            contact_id=message.contact_id,
            address=message.address,
            body=message.body,
            purpose=message.purpose,
            module=message.module,
            idempotency_key=key,
            record_type=message.record_type,
            record_id=message.record_id,
            template_key=message.template_key,
            template_version=message.template_version,
            audience=message.audience,
            employee=message.employee,
            sent_by=by if by is not None else message.sent_by,
            message_id=message.id,
            key=message.key,
            attempt=message.attempt,
            final=message.final,
            keep_words=True,
            asks=message.asks,
            consent_purpose=message.consent_purpose,
            ai_voice=message.ai_voice,
            recorded=message.recorded,
        )

    async def send_due(self, tenant_id: UUID) -> int:
        """Send the scheduled messages whose words are kept and whose time has come. Each
        goes through the gate again now. Returns how many were tried."""
        due = await self.due(tenant_id)
        for message in due:
            try:
                await self.send(self._again(message, f"{message.id}:due", None))
            except OutsideSystemError, ConflictError:
                continue
        return len(due)

    # ---- a text a person writes ---------------------------------------------------------

    async def _number(self, tenant_id: UUID, contact_id: UUID) -> str:
        reach = await self._consent.reach(tenant_id, contact_id)
        if not reach.found:
            raise ValidationError("that contact is not in your records")
        if not reach.phone:
            raise ValidationError("the contact has no number on file for texts")
        return reach.phone

    async def _send_kept(self, out: Outgoing) -> Message:
        """Send, and answer with the message as kept whatever the provider did: a refusal
        or a provider's failure is on the message, never lost."""
        message_id = out.message_id or self._new_id()
        try:
            return await self.send(replace(out, message_id=message_id))
        except OutsideSystemError:
            return await self.existing(out.tenant_id, message_id)

    async def send_text(
        self, tenant_id: UUID, *, by: UUID, contact_id: UUID, body: str, purpose: Purpose
    ) -> Message:
        """A person texts one contact, at the number their text consent was given for. The
        consent gate and the quiet hours apply as for any text."""
        text = body.replace("\r\n", "\n").strip()
        if not text:
            raise ValidationError("write the text")
        if len(text) > 1600:
            raise ValidationError("keep the text under 1600 characters")
        if purpose not in ("transactional", "care", "marketing"):
            raise ValidationError("say why the text is sent")
        message_id = self._new_id()
        return await self._send_kept(
            Outgoing(
                tenant_id=tenant_id,
                channel="text",
                contact_id=contact_id,
                address=await self._number(tenant_id, contact_id),
                body=text,
                purpose=purpose,
                module="messaging",
                idempotency_key=f"messaging:text:{message_id}",
                audience="contact",
                sent_by=by,
                message_id=message_id,
            )
        )

    async def send_to_number(self, tenant_id: UUID, *, by: UUID, number: str, body: str) -> Message:
        """A person answers a number that texted in and is not tied to a contact yet (see
        `connect.modules.messaging.domain.conversations`). Refused, with nothing kept, for
        a number that belongs to a contact, never texted in, went quiet or said STOP."""
        text = body.replace("\r\n", "\n").strip()
        if not text:
            raise ValidationError("write the text")
        if len(text) > 1600:
            raise ValidationError("keep the text under 1600 characters")
        address = number_address(number)
        if await self._store.contacts_at(tenant_id, "text", address):
            raise ValidationError(
                "this number belongs to a patient: text them from their own conversation"
            )
        now = self._now()
        since = now - timedelta(days=REPLY_DAYS)
        inbound = await self._store.inbound_at(tenant_id, "text", address, since)
        reason = number_refusal(inbound, self._keywords, now)
        if reason:
            raise ValidationError(reason)
        message_id = self._new_id()
        out = Outgoing(
            tenant_id=tenant_id,
            channel="text",
            contact_id=None,
            address=address,
            body=text,
            purpose="transactional",
            module="messaging",
            idempotency_key=f"messaging:number:{message_id}",
            audience="contact",
            sent_by=by,
            message_id=message_id,
        )
        message, on_file = await self._start(out)
        message = replace(
            message,
            allowed_why=f"a reply to a text this number sent in the last {REPLY_DAYS} days, "
            "with no STOP since",
        )
        try:
            return await self._deliver(out, message, on_file)
        except OutsideSystemError:
            return await self.existing(tenant_id, message_id)

    # ---- a person's marks on texting conversations -------------------------------------

    async def marks(
        self, tenant_id: UUID, user_id: UUID, contact_ids: Sequence[UUID], numbers: Sequence[str]
    ) -> list[ConversationMark]:
        contacts = list(dict.fromkeys(contact_ids))
        wanted = list(dict.fromkeys(n.strip() for n in numbers if phone_digits(n)))
        if len(contacts) + len(wanted) > MAX_MARKS_ASKED:
            raise ValidationError(f"ask for at most {MAX_MARKS_ASKED} conversations at once")
        return await self._store.marks(tenant_id, user_id, contacts, wanted)

    async def mark(
        self,
        tenant_id: UUID,
        user_id: UUID,
        *,
        contact_id: UUID | None,
        number: str,
        unread: bool | None = None,
        archived: bool | None = None,
        favourite: bool | None = None,
    ) -> ConversationMark:
        """Change the person's own mark on one conversation; what is not given stays."""
        target, plain = mark_target(contact_id, number)
        found = await self._store.marks(
            tenant_id, user_id, [target] if target else [], [plain] if plain else []
        )
        current = (
            found[0]
            if found
            else ConversationMark(tenant_id, user_id, target, plain, updated_at=self._now())
        )
        changed = replace(
            current,
            unread=current.unread if unread is None else unread,
            archived=current.archived if archived is None else archived,
            favourite=current.favourite if favourite is None else favourite,
            updated_at=self._now(),
        )
        await self._store.save_mark(changed)
        return changed

    # ---- a message a person writes from a contact's record -----------------------------

    async def send_to_contact(
        self,
        tenant_id: UUID,
        *,
        by: UUID,
        contact_id: UUID,
        channel: str,
        body: str,
        purpose: Purpose,
        document_ids: Sequence[UUID] = (),
        days: int = link_rules.DEFAULT_DAYS,
    ) -> tuple[Message, list[DocumentLink]]:
        """A person messages a contact from their record by text, email or a call request,
        with any of the contact's documents as secure links (signed, expiring, each opens
        one document and can be taken back): the files never travel in the message. The
        allowed-channels rule and the quiet hours apply as for any message; what happened
        is kept on the message."""
        if channel not in ("text", "email", "voice"):
            raise ValidationError("send by text, email or a phone call")
        if purpose not in ("transactional", "care", "marketing"):
            raise ValidationError("say why the message is sent")
        text = body.replace("\r\n", "\n").strip()
        if not text:
            raise ValidationError("write the message")
        unique = list(dict.fromkeys(document_ids))
        if len(unique) > 10:
            raise ValidationError("attach at most 10 documents")
        if unique and channel == "voice":
            raise ValidationError("documents go by text or email, not by a call")
        reach = await self._consent.reach(tenant_id, contact_id)
        if not reach.found:
            raise ValidationError("that contact is not in your records")
        address = (
            reach.email_address or reach.email_on_file
            if channel == "email"
            else reach.phone or reach.phone_on_file
        )
        if not address:
            raise ValidationError("the contact has no number or address on file for that")
        links: list[DocumentLink] = []
        if unique:
            store, documents, settings = self._link_parts()
            check_days(days)
            now = self._now()
            lines: list[str] = []
            for document_id in unique:
                found = await documents.describe(tenant_id, document_id)
                if found is None:
                    raise NotFoundError("that document is not in your records")
                if not found.active:
                    raise ValidationError("that document is inactive")
                if contact_id not in found.contact_ids:
                    raise ValidationError("that document is not the contact's")
                link = DocumentLink(
                    id=self._new_id(),
                    tenant_id=tenant_id,
                    document_id=document_id,
                    contact_id=contact_id,
                    created_at=now,
                    created_by=by,
                    expires_at=now + timedelta(days=days),
                )
                await store.add_link(link)
                links.append(link)
                lines.append(f"{settings.base_url.rstrip('/')}/{sign_link(settings.key, link)}")
            until = links[0].expires_at
            text = "\n".join(
                [text, f"Your documents (the links work until {until:%B} {until.day}):", *lines]
            )
        if len(text) > 1600:
            raise ValidationError("keep the message under 1600 characters")
        message_id = self._new_id()
        sent_by: Channel = (
            "email" if channel == "email" else "voice" if channel == "voice" else "text"
        )
        message = await self._send_kept(
            Outgoing(
                tenant_id=tenant_id,
                channel=sent_by,
                contact_id=contact_id,
                address=address,
                body=text,
                purpose=purpose,
                module="messaging",
                idempotency_key=f"messaging:record:{message_id}",
                record_type="contact",
                record_id=contact_id,
                audience="contact",
                sent_by=by,
                message_id=message_id,
            )
        )
        kept: list[DocumentLink] = []
        for link in links:
            sent = replace(link, message_id=message.id)
            if self._links is not None:
                await self._links.save_link(sent)
            kept.append(sent)
        return message, kept

    # ---- replies ------------------------------------------------------------------------

    async def receive(
        self,
        tenant_id: UUID,
        *,
        channel: Channel,
        address: str,
        body: str,
        provider_ref: str = "",
    ) -> Inbound:
        """Keep a text or email that came in, against the contact messaged at that address.
        A text that is only STOP turns off the text consent of every contact messaged at
        that number; START turns it back on, for that number; with the client's keyword
        answers on, each is answered in the client's words. Any other text answers the
        newest question still waiting at that number, once: it is passed to the module
        that asked (resupply), and what it says back is texted. A reply the provider sends
        again (the same reference) changes nothing."""
        if channel not in ("text", "email"):
            raise ValidationError("only a text or an email can come in")
        if not address.strip():
            raise ValidationError("a reply needs the address it came from")
        reference = provider_ref.strip()[:200]
        if reference:
            seen = await self._store.by_provider(tenant_id, reference)
            if seen is not None and seen.direction == "in":
                return Inbound(message=seen, keyword=None, changed=(), duplicate=True)
        contacts = await self._store.contacts_at(tenant_id, channel, address)
        word = keyword(body, self._keywords) if channel == "text" else None
        changed: list[UUID] = []
        if word in ("stop", "start"):
            for contact_id in contacts:
                if await self._consent.set_text_consent(
                    tenant_id, contact_id, word == "start", address
                ):
                    changed.append(contact_id)
        now = self._now()
        settings = await self.quiet_hours(tenant_id)
        message = Message(
            id=self._new_id(),
            tenant_id=tenant_id,
            channel=channel,
            status="received",
            created_at=now,
            direction="in",
            contact_id=contacts[0] if contacts else None,
            address=address.strip(),
            audience="contact",
            purpose="transactional",
            module="messaging",
            sent_at=now,
            provider_ref=reference,
            body=body[:4000],
            source="messaging",
            problem=_keyword_note(word, len(changed), settings.keyword_replies),
        )
        question = (
            await self._store.open_question(tenant_id, channel, address, now)
            if channel == "text" and word is None
            else None
        )
        router = self._routers.get(question.module) if question is not None else None
        if question is None or router is None:
            if question is not None:
                message = replace(message, problem="it answers a question nobody takes now")
            await self._store.add_message(message)
            await self._event(message)
            if word is not None and settings.keyword_replies:
                await self._keyword_reply(message, word)
            return Inbound(message=message, keyword=word, changed=tuple(changed))
        message = replace(
            message,
            contact_id=question.contact_id or message.contact_id,
            record_type=question.record_type,
            record_id=question.record_id,
            answer_of=question.id,
            routed_to=question.module,
        )
        await self._store.add_message(message)
        await self._store.mark_answered(tenant_id, question.id, message.id)
        try:
            answer = await router.answer(question, message)
        except (ValidationError, ConflictError, NotFoundError) as error:
            answer = ReplyAnswer(handled=False, note=f"it could not be recorded: {error}")
        note = answer.note or ("taken as the answer" if answer.handled else "not understood")
        message = replace(message, problem=note[:500])
        await self._store.save_message(message)
        await self._event(message)
        if answer.reply and question.contact_id is not None:
            await self._send_kept(
                Outgoing(
                    tenant_id=tenant_id,
                    channel="text",
                    contact_id=question.contact_id,
                    address=address.strip(),
                    body=answer.reply,
                    purpose="transactional",
                    module=question.module,
                    idempotency_key=f"messaging:reply:{message.id}",
                    record_type=question.record_type,
                    record_id=question.record_id,
                    template_key=answer.template_key,
                    audience="contact",
                    asks=answer.asks,
                )
            )
        return Inbound(message=message, keyword=None, changed=tuple(changed), answer=answer)

    async def _keyword_reply(self, reply: Message, word: Keyword) -> None:
        """Answer STOP, START or HELP in the client's words. A number no contact was ever
        texted at gets no answer: nobody is on file to answer."""
        if reply.contact_id is None:
            return
        key = {
            "stop": own_templates.STOP_REPLY,
            "start": own_templates.START_REPLY,
            "help": own_templates.HELP_REPLY,
        }[word]
        definition = self._definition(own_templates.OWNER, key, "text")
        saved = await self._store.template(reply.tenant_id, own_templates.OWNER, key, "text")
        await self._send_kept(
            Outgoing(
                tenant_id=reply.tenant_id,
                channel="text",
                contact_id=reply.contact_id,
                address=reply.address,
                body=render(definition, saved.body if saved else "", {}),
                purpose="transactional",
                module="messaging",
                idempotency_key=f"messaging:keyword:{reply.id}",
                template_key=key,
                template_version=saved.version if saved else 0,
                audience="contact",
            )
        )

    # ---- the provider's delivery reports ------------------------------------------------

    async def delivery_update(
        self, tenant_id: UUID, provider_ref: str, state: DeliveryState, problem: str = ""
    ) -> Message | None:
        """A provider's later report on a text it took. A message delivered or failed is
        never moved back, and a report of an earlier step changes nothing. None for a
        reference that is not on file."""
        message = await self.by_provider(tenant_id, provider_ref.strip())
        if message is None or message.direction != "out":
            return None
        if not _moves_forward(message.status, state):
            return message
        moved = replace(
            message,
            status=state,
            problem=(problem if state == "failed" else "")[:500],
            sent_at=message.sent_at or self._now(),
        )
        await self._store.save_message(moved)
        await self._event(moved)
        return moved

    # ---- broadcasts ---------------------------------------------------------------------

    def _broadcast_store(self) -> BroadcastStore:
        if self._broadcasts is None:
            raise ServiceUnavailableError("broadcasts are not set up")
        return self._broadcasts

    async def _view(self, broadcast: Broadcast) -> BroadcastView:
        counts = (
            await self._store.status_counts(
                broadcast.tenant_id, broadcast_rules.RECORD_TYPE, broadcast.id
            )
            if broadcast.status != "draft"
            else {}
        )
        return BroadcastView(broadcast, counts)

    async def broadcast(self, tenant_id: UUID, broadcast_id: UUID) -> BroadcastView:
        found = await self._broadcast_store().get_broadcast(tenant_id, broadcast_id)
        if found is None:
            raise NotFoundError("that broadcast is not in your records")
        return await self._view(found)

    async def broadcast_list(
        self, tenant_id: UUID, *, status: str | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[list[Broadcast], int]:
        if status is not None and status not in broadcast_rules.BROADCAST_STATUSES:
            raise ValidationError(f"{status} is not a broadcast status")
        return await self._broadcast_store().broadcasts(
            tenant_id, status=status, limit=max(1, min(limit, MAX_PAGE)), offset=max(0, offset)
        )

    async def write_broadcast(
        self,
        tenant_id: UUID,
        *,
        by: UUID,
        name: str,
        body: str,
        purpose: str,
        contact_ids: Sequence[UUID],
        broadcast_id: UUID | None = None,
    ) -> BroadcastView:
        """A new draft, or a change to a draft. Nothing is sent until a second person
        approves it."""
        store = self._broadcast_store()
        cleaned_name, text, chosen, unique = broadcast_rules.clean_broadcast(
            name, body, purpose, contact_ids
        )
        now = self._now()
        if broadcast_id is None:
            created = Broadcast(
                id=self._new_id(),
                tenant_id=tenant_id,
                name=cleaned_name,
                body=text,
                purpose=chosen,
                contact_ids=unique,
                status="draft",
                created_at=now,
                created_by=by,
                updated_at=now,
                updated_by=by,
            )
            await store.add_broadcast(created)
            return await self._view(created)
        found = await store.lock_broadcast(tenant_id, broadcast_id)
        if found is None:
            raise NotFoundError("that broadcast is not in your records")
        check_change(found)
        changed = replace(
            found,
            name=cleaned_name,
            body=text,
            purpose=chosen,
            contact_ids=unique,
            updated_at=now,
            updated_by=by,
        )
        await store.save_broadcast(changed)
        return await self._view(changed)

    async def approve_broadcast(
        self, tenant_id: UUID, broadcast_id: UUID, *, by: UUID
    ) -> BroadcastView:
        """A second person approves the draft. Each contact gets their own text, waiting to
        go: the send job sends each through the consent gate and the quiet hours. A contact
        with no number on file is kept as blocked, with the reason."""
        store = self._broadcast_store()
        found = await store.lock_broadcast(tenant_id, broadcast_id)
        if found is None:
            raise NotFoundError("that broadcast is not in your records")
        check_approval(found, by)
        now = self._now()
        approved = replace(found, status="approved", approved_at=now, approved_by=by)
        await store.save_broadcast(approved)
        for contact_id in found.contact_ids:
            reach = await self._consent.reach(tenant_id, contact_id)
            base = Message(
                id=self._new_id(),
                tenant_id=tenant_id,
                channel="text",
                status="scheduled",
                created_at=now,
                record_type=broadcast_rules.RECORD_TYPE,
                record_id=found.id,
                contact_id=contact_id,
                address=reach.phone,
                audience="contact",
                purpose=found.purpose,
                module="messaging",
                not_before=now,
                key=f"broadcast:{found.id}:{contact_id}",
                sent_by=by,
                body=found.body,
                source="person",
            )
            if not reach.phone:
                base = replace(
                    base,
                    status="blocked",
                    not_before=None,
                    problem="the contact has no number on file for texts",
                )
            await self.record(base)
        return await self._view(approved)

    async def cancel_broadcast(
        self, tenant_id: UUID, broadcast_id: UUID, *, by: UUID, reason: str
    ) -> BroadcastView:
        """Cancel a draft, or stop an approved broadcast: its texts still waiting are
        cancelled; those already sent stay sent."""
        store = self._broadcast_store()
        found = await store.lock_broadcast(tenant_id, broadcast_id)
        if found is None:
            raise NotFoundError("that broadcast is not in your records")
        if found.status == "cancelled":
            raise ConflictError("the broadcast is already cancelled")
        why = " ".join(reason.split())
        if not why:
            raise ValidationError("say why")
        now = self._now()
        cancelled = replace(
            found, status="cancelled", cancelled_at=now, cancelled_by=by, cancel_reason=why[:500]
        )
        await store.save_broadcast(cancelled)
        if found.status == "approved":
            waiting, _total = await self._store.messages(
                tenant_id,
                record_type=broadcast_rules.RECORD_TYPE,
                record_id=found.id,
                limit=broadcast_rules.MAX_RECIPIENTS,
            )
            for message in waiting:
                if message.status == "scheduled":
                    await self.update(
                        replace(message, status="cancelled", problem="the broadcast was stopped")
                    )
        return await self._view(cancelled)

    # ---- a document by secure link ------------------------------------------------------

    def _link_parts(self) -> tuple[LinkStore, DocumentFiles, LinkSettings]:
        if self._links is None or self._documents is None or self._link_settings is None:
            raise ServiceUnavailableError("sending a document by text is not set up here")
        return self._links, self._documents, self._link_settings

    async def send_document(
        self,
        tenant_id: UUID,
        *,
        by: UUID,
        contact_id: UUID,
        document_id: UUID,
        days: int = link_rules.DEFAULT_DAYS,
    ) -> tuple[DocumentLink, Message]:
        """Text a contact a secure link to one of their documents. The link is signed,
        expires, can be taken back, and opens only that document while it is active. The
        text names neither the document nor the contact."""
        links, documents, settings = self._link_parts()
        check_days(days)
        found = await documents.describe(tenant_id, document_id)
        if found is None:
            raise NotFoundError("that document is not in your records")
        if not found.active:
            raise ValidationError("that document is inactive")
        if contact_id not in found.contact_ids:
            raise ValidationError("that document is not the contact's")
        number = await self._number(tenant_id, contact_id)
        now = self._now()
        link = DocumentLink(
            id=self._new_id(),
            tenant_id=tenant_id,
            document_id=document_id,
            contact_id=contact_id,
            created_at=now,
            created_by=by,
            expires_at=now + timedelta(days=days),
        )
        if self._shared is not None:
            # The shared secure-link service: only the token's hash is kept anywhere.
            shared_id, token, ends = await self._shared.issue(
                tenant_id, contact_id=contact_id, link_id=link.id, days=days, by=by
            )
            link = replace(link, expires_at=ends, shared_link_id=shared_id)
            await links.add_link(link)
            url = f"{settings.base_url.rstrip('/')}/{tenant_id}/{token}"
        else:
            await links.add_link(link)
            url = f"{settings.base_url.rstrip('/')}/{sign_link(settings.key, link)}"
        definition = self._definition(own_templates.OWNER, own_templates.DOCUMENT_LINK, "text")
        saved = await self._store.template(
            tenant_id, own_templates.OWNER, own_templates.DOCUMENT_LINK, "text"
        )
        until = link.expires_at
        body = render(
            definition,
            saved.body if saved else "",
            {"link": url, "until": f"{until:%B} {until.day}"},
        )
        message_id = self._new_id()
        message = await self._send_kept(
            Outgoing(
                tenant_id=tenant_id,
                channel="text",
                contact_id=contact_id,
                address=number,
                body=body,
                purpose="transactional",
                module="messaging",
                idempotency_key=f"messaging:document:{link.id}",
                record_type=link_rules.RECORD_TYPE,
                record_id=document_id,
                template_key=own_templates.DOCUMENT_LINK,
                template_version=saved.version if saved else 0,
                audience="contact",
                sent_by=by,
                message_id=message_id,
            )
        )
        sent = replace(link, message_id=message.id)
        await links.save_link(sent)
        return sent, message

    async def document_links(
        self, tenant_id: UUID, *, contact_id: UUID | None = None, document_id: UUID | None = None
    ) -> list[DocumentLink]:
        links, _documents, _settings = self._link_parts()
        if contact_id is None and document_id is None:
            raise ValidationError("name a contact or a document")
        return await links.links(
            tenant_id, contact_id=contact_id, document_id=document_id, limit=200
        )

    async def revoke_link(self, tenant_id: UUID, link_id: UUID, *, by: UUID) -> DocumentLink:
        """Take a link back: it no longer opens."""
        links, _documents, _settings = self._link_parts()
        found = await links.get_link(tenant_id, link_id)
        if found is None:
            raise NotFoundError("that link is not in your records")
        if found.revoked_at is not None:
            return found
        taken = replace(found, revoked_at=self._now(), revoked_by=by)
        await links.save_link(taken)
        if self._shared is not None and found.shared_link_id is not None:
            await self._shared.withdraw(tenant_id, by, found.shared_link_id)
        return taken

    async def open_link(self, claim: LinkClaim) -> tuple[bytes, str, str]:
        """The document a signed link names, while the link and the document are good.
        Each opening is counted. Every refusal says only that the link does not open."""
        links, _documents, _settings = self._link_parts()
        found = await links.get_link(claim.tenant_id, claim.link_id)
        if found is None or found.expires_at != claim.expires_at or found.shared_link_id:
            raise NotFoundError("this link does not open")
        return await self._open_found(found)

    async def open_shared(self, tenant_id: UUID, token: str) -> tuple[bytes, str, str]:
        """The document a shared secure link names, while it works."""
        links, _documents, _settings = self._link_parts()
        if self._shared is None:
            raise NotFoundError("this link does not open")
        link_id = await self._shared.open(tenant_id, token)
        found = await links.get_link(tenant_id, link_id)
        if found is None:
            raise NotFoundError("this link does not open")
        return await self._open_found(found)

    async def _open_found(self, found: DocumentLink) -> tuple[bytes, str, str]:
        links, documents, _settings = self._link_parts()
        now = self._now()
        if found.usable(now):
            raise NotFoundError(found.usable(now))
        described = await documents.describe(found.tenant_id, found.document_id)
        if described is None or not described.active:
            raise NotFoundError("this document is no longer available")
        data, content_type, name = await documents.fetch(found.tenant_id, found.document_id)
        await links.save_link(replace(found, opened=found.opened + 1, last_opened_at=now))
        return data, content_type, name

    # ---- phone-number lookup (a paid add-on) --------------------------------------------

    def lookup_connected(self) -> bool:
        return self._lookup is not None

    async def lookup_number(self, number: str) -> PhoneLine:
        """Whether a number is a mobile, a landline or an internet number, and its
        carrier. A paid add-on of the text provider: refused until it is switched on."""
        if self._lookup is None:
            raise ServiceUnavailableError(
                "Phone number lookup is a paid add-on of the text provider and is not switched on."
            )
        digits = phone_digits(number)
        if len(digits) != 10:
            raise ValidationError("give a 10-digit phone number")
        try:
            return await asyncio.to_thread(self._lookup.lookup, digits)
        except OutsideSystemError as error:
            raise ServiceUnavailableError("the phone number lookup did not answer") from error


_RANK: dict[str, int] = {"scheduled": 0, "queued": 1, "sent": 2, "delivered": 3}


def _moves_forward(current: Status, state: DeliveryState) -> bool:
    """A delivery report moves a message only forward: queued, sent, delivered; failed
    from any step before delivered. Delivered, failed and a message that never went stay."""
    if current in ("delivered", "failed", "cancelled", "blocked", "received"):
        return False
    if state == "failed":
        return True
    return _RANK.get(state, 0) > _RANK.get(current, -1)


def _source(out: Outgoing) -> Source:
    if out.module == "intake":
        return "intake"
    return "person" if out.sent_by is not None else "messaging"


def _keyword_note(word: Keyword | None, changed: int, answered: bool) -> str:
    said = "; answered in your words" if answered else ""
    if word == "stop":
        return f"STOP: text consent turned off for {changed} contact(s){said}"
    if word == "start":
        return f"START: text consent turned on for {changed} contact(s){said}"
    if word == "help":
        return f"HELP{said}" if answered else "HELP: the text provider answers it"
    return ""
