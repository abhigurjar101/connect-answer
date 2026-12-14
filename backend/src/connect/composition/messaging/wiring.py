"""Messaging, and the wiring from a module's port to it.

`messaging` imports no other module. Here it is given every module's templates (Intake's,
from its domain), whether a contact may be reached (asked of `contacts` on the tenant's
session: on file, active, not merged, not do-not-contact, consent per channel), the
default branch's time zone (asked of `tenants`) and the text and email provider. The
provider is Twilio when its details are set; on a developer's machine the simulated outbox
stands in; anywhere else there is none, and a send is kept as not connected. Intake sends
its own messages again when they fail, so messaging refuses to resend them. When contacts
merges two people, the messages of the merged contact follow (see `composition/contacts/wiring.py`).

Texting: the provider's signed webhooks are checked with the Twilio auth token (on a
developer's machine, a made-up secret); delivery reports are asked for, at each
organization's own address, only where the token and a public address are set. A document
sent by text is read from `documents` (it must be the contact's) and its link is signed
with a key made from the server's secret key. Phone-number lookup is a paid add-on: only
the local fake exists. Replies to a question are passed to the module that asked, wired by
`composition/messaging/replies.py`.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.compliance.templates import TEMPLATES as COMPLIANCE_TEMPLATES
from connect.composition.contacts.templates import TEMPLATES as CONTACTS_TEMPLATES
from connect.composition.documents.wiring import document_service, object_store
from connect.composition.messaging.email import build_email_sender
from connect.composition.messaging.recipients import recipient_gate
from connect.composition.orders.templates import TEMPLATES as ORDER_TEMPLATES
from connect.composition.orders.type_templates import TEMPLATES as ORDER_TYPE_TEMPLATES
from connect.composition.portal.templates import PRO_TEMPLATES
from connect.composition.portal.templates import TEMPLATES as PORTAL_TEMPLATES
from connect.composition.resupply.templates import TEMPLATES as RESUPPLY_TEMPLATES
from connect.composition.scheduling.templates import TEMPLATES as SCHEDULING_TEMPLATES
from connect.composition.workflows.templates import TEMPLATES as WORKFLOWS_TEMPLATES
from connect.integrations.messaging.fake import FakePhoneLookup, LocalWebhooks
from connect.integrations.messaging.twilio import TwilioMessaging, TwilioWebhooks
from connect.integrations.messaging.twilio_lookup import TwilioLookup
from connect.integrations.ports import (
    DeliveryStatus,
    PatientMessaging,
    PhoneLookup,
    ProviderWebhooks,
)
from connect.modules.contacts.application.consent import ConsentService
from connect.modules.contacts.application.ports import ContactStore
from connect.modules.contacts.domain.people import ChannelConsent
from connect.modules.contacts.domain.record import channel_refusal
from connect.modules.contacts.infrastructure.consent_repository import SqlConsentStore
from connect.modules.contacts.infrastructure.repository import SqlContactStore
from connect.modules.documents.application.ports import FileStore
from connect.modules.intake.domain.templates import TEMPLATES as INTAKE_TEMPLATES
from connect.modules.intake.infrastructure.simulators import Outbox
from connect.modules.messaging.api.dependencies import MessagingRuntime
from connect.modules.messaging.application.ports import ReplyRouter, SharedDocument
from connect.modules.messaging.application.service import LinkSettings, MessagingService
from connect.modules.messaging.domain.links import SHARED_PURPOSE, SHARED_RECORD
from connect.modules.messaging.domain.messages import (
    DEFAULT_KEYWORDS,
    GateAnswer,
    Keywords,
    Reach,
    phone_digits,
)
from connect.modules.messaging.domain.templates import TemplateDef
from connect.modules.messaging.infrastructure.contact_times import SqlContactTimesStore
from connect.modules.messaging.infrastructure.repository import SqlMessagingStore
from connect.modules.messaging.infrastructure.template_versions import SqlTemplateVersionStore
from connect.modules.portal.application.links import LinkRefused, SecureLinkService
from connect.modules.portal.infrastructure.repository import SqlLinkStore
from connect.modules.tenants.infrastructure.setup_repository import SqlBranchStore
from connect.platform.common.errors import NotFoundError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.messaging.business_events import OutboxBusinessEvents
from connect.platform.messaging.outbox import SqlOutbox
from connect.platform.persistence.audit_log import SqlAuditLog

TEMPLATES: tuple[TemplateDef, ...] = (
    *INTAKE_TEMPLATES,
    *SCHEDULING_TEMPLATES,
    *RESUPPLY_TEMPLATES,
    *COMPLIANCE_TEMPLATES,
    *PORTAL_TEMPLATES,
    *WORKFLOWS_TEMPLATES,
    *PRO_TEMPLATES,
    *CONTACTS_TEMPLATES,
    *ORDER_TEMPLATES,
    *ORDER_TYPE_TEMPLATES,
)
"""Every module's templates, in the order the template list shows them."""

SELF_RETRYING = ("intake", "portal")
"""The modules that send their own failed messages again."""

Provider = tuple[PatientMessaging | None, DeliveryStatus | None]


class ContactReach:
    """Whether a contact may be reached, asked of `contacts` on its own store. A merged
    record is reported as merged, not followed: a message goes to the record it names."""

    def __init__(self, store: ContactStore, consent: ConsentService | None = None) -> None:
        self._store = store
        # Contact permission: a STOP or START is also kept as a consent event.
        self._consent = consent

    async def reach(self, tenant_id: UUID, contact_id: UUID) -> Reach:
        person = await self._store.get(tenant_id, contact_id)
        if person is None:
            return Reach(found=False)
        consent = await self._store.consent(tenant_id, person.id)
        return Reach(
            found=True,
            active=person.active,
            merged=person.merged_into is not None,
            do_not_contact=person.do_not_contact,
            text=consent.text,
            email=consent.email,
            call=consent.call,
            phone=consent.phone,
            email_address=consent.email_address,
            time_zone=person.time_zone,
            phone_on_file=person.mobile or person.phone,
            email_on_file=person.email,
        )

    async def set_text_consent(
        self, tenant_id: UUID, contact_id: UUID, agreed: bool, phone: str
    ) -> bool:
        person = await self._store.get(tenant_id, contact_id)
        if person is None:
            return False
        before = await self._store.consent(tenant_id, person.id)
        number = phone_digits(phone) if agreed else before.phone
        after = replace(before, text=agreed, phone=number or before.phone)
        changed = after != before
        if changed:
            await self._store.save_consent(tenant_id, person.id, after)
        # A STOP is always kept as a consent event, even when the text consent was already
        # off: it also ends any consent given elsewhere (a lead form). A START only when it
        # turned the text consent back on.
        if self._consent is not None and (changed or not agreed):
            await self._consent.text_reply(tenant_id, person.id, agreed=agreed, address=phone)
        return changed


class ContactPermission:
    """Messaging's `ConsentRule`: contact permission of `contacts` (the "allowed channels"
    rule, then consent events, the outbound setting and call terms), asked before every
    message, with the reason a message may go."""

    def __init__(self, consent: ConsentService) -> None:
        self._consent = consent

    async def verdict(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        *,
        purpose: str,
        channel: str,
        address: str,
        consent_purpose: str,
        ai_voice: bool,
        recorded: bool,
    ) -> GateAnswer:
        found = await self._consent.may_contact(
            tenant_id,
            contact_id,
            channel,
            consent_purpose or purpose,
            address=address,
            ai_voice=ai_voice,
            recorded=recorded,
        )
        if not found.allowed:
            return GateAnswer(refusal=found.reason)
        return GateAnswer(refusal="", why=found.reason)


def consent_service(session: AsyncSession) -> ConsentService:
    """Contact permission on a tenant's session: what any module's own port is wired to
    (`may_contact`), the acquisition module's included."""
    return ConsentService(
        SqlConsentStore(session), SqlContactStore(session), audit=SqlAuditLog(session)
    )


class ContactChannels:
    """Messaging's `ChannelRule`: contacts' one "allowed channels" rule (consent and do not
    contact, per channel), asked before every message."""

    def __init__(self, store: ContactStore) -> None:
        self._store = store

    async def refusal(
        self, tenant_id: UUID, contact_id: UUID, *, purpose: str, channel: str, address: str
    ) -> str:
        person = await self._store.get(tenant_id, contact_id)
        consent = (
            await self._store.consent(tenant_id, person.id)
            if person is not None
            else ChannelConsent()
        )
        return channel_refusal(person, consent, purpose=purpose, channel=channel, address=address)


class BranchTimeZone:
    """The time zone of the organization's default branch for billing, or of its first
    active branch that has one, asked of `tenants`."""

    def __init__(self, session: AsyncSession) -> None:
        self._branches = SqlBranchStore(session)

    async def time_zone(self, tenant_id: UUID) -> str:
        default = await self._branches.default_billing(tenant_id)
        if default is not None and default.time_zone:
            return default.time_zone
        for branch in await self._branches.list(tenant_id):
            if branch.active and branch.time_zone:
                return branch.time_zone
        return ""


def keywords_of(settings: Settings) -> Keywords:
    """The opt-out and opt-in words of this environment (`CONNECT_MESSAGING_OPT_OUT_WORDS`,
    `CONNECT_MESSAGING_OPT_IN_WORDS`), matching the Twilio account's own words."""
    return Keywords.of(stop=settings.messaging_opt_out_words, start=settings.messaging_opt_in_words)


def build_provider(settings: Settings) -> Provider:
    """The text and email provider for this environment. On a developer's machine the
    simulated outbox, unless live sends are switched on (`CONNECT_LOCAL_LIVE_SENDS`)."""
    if settings.sends_held:
        outbox = Outbox()
        return outbox, outbox
    twilio = TwilioMessaging(
        account_sid=settings.twilio_account_sid,
        auth_token=settings.twilio_auth_token,
        from_number=settings.twilio_from_number,
        messaging_service_sid=settings.twilio_messaging_service_sid,
        api_key_sid=settings.twilio_api_key_sid,
        api_key_secret=settings.twilio_api_key_secret,
        email=build_email_sender(settings),
    )
    if twilio.configured:
        return twilio, twilio
    if settings.env == "local":
        outbox = Outbox()
        return outbox, outbox
    return None, None


class MessagingDocuments:
    """A contact's document for its secure link, asked of `documents` on the tenant's
    session: it is the contact's when the contact owns it or it is linked to the contact."""

    def __init__(self, session: AsyncSession, files: FileStore) -> None:
        self._documents = document_service(session, files)

    async def describe(self, tenant_id: UUID, document_id: UUID) -> SharedDocument | None:
        found = await self._documents.get(tenant_id, document_id)
        if found is None or found.tenant_id != tenant_id:
            return None
        contacts = {found.owner_id} if found.owner_type == CONTACT_RECORD else set[UUID]()
        for link in await self._documents.links(tenant_id, found.id):
            if link.owner_type == CONTACT_RECORD:
                contacts.add(link.owner_id)
        return SharedDocument(
            id=found.id,
            title=found.title,
            content_type=found.content_type,
            active=found.active,
            contact_ids=frozenset(contacts),
        )

    async def fetch(self, tenant_id: UUID, document_id: UUID) -> tuple[bytes, str, str]:
        download = await self._documents.download(tenant_id, document_id)
        return download.data, download.version.content_type, download.document.title or "document"


CONTACT_RECORD = "contact"
"""How documents names a contact as a document's owner or link."""


@dataclass(frozen=True, slots=True)
class MessagingWiring:
    """What one process gives every messaging service: the provider, the opt-out words,
    the document links, the phone lookup and the provider's delivery-report address."""

    provider: Provider = (None, None)
    keywords: Keywords = DEFAULT_KEYWORDS
    files: FileStore | None = None
    links: LinkSettings | None = None
    lookup: PhoneLookup | None = None
    status_callback: Callable[[UUID], str] | None = None


_LINK_PURPOSE = b"connect:messaging:document-link"
_LOCAL_LINK_SEED = b"local-document-link-seed-not-for-real-use"


def link_key(settings: Settings) -> bytes:
    """The key a document's secure link is signed with, made from the server's own secret
    key for this purpose only. A developer's machine without one uses a made-up seed;
    anywhere else without one, no link is made."""
    if settings.secret_key:
        return hmac.new(settings.secret_key.encode(), _LINK_PURPOSE, hashlib.sha256).digest()
    if settings.env == "local":
        return hmac.new(_LOCAL_LINK_SEED, _LINK_PURPOSE, hashlib.sha256).digest()
    return b""


def build_webhooks(settings: Settings) -> ProviderWebhooks | None:
    """The provider's signed webhooks: checked with the Twilio auth token when it is set;
    on a developer's machine with a made-up secret; anywhere else refused."""
    if settings.twilio_auth_token:
        return TwilioWebhooks(settings.twilio_auth_token)
    if settings.env == "local":
        return LocalWebhooks()
    return None


def build_lookup(settings: Settings) -> PhoneLookup | None:
    """Phone-number lookup is a paid add-on of the text provider: Twilio Lookup when
    `CONNECT_TWILIO_LOOKUP` is on and Twilio is set up, the local fake on a developer's
    machine, else none."""
    if settings.twilio_lookup:
        real = TwilioLookup(
            account_sid=settings.twilio_account_sid,
            auth_token=settings.twilio_auth_token,
            api_key_sid=settings.twilio_api_key_sid,
            api_key_secret=settings.twilio_api_key_secret,
        )
        if real.configured:
            return real
    return FakePhoneLookup() if settings.env == "local" else None


def webhook_address(settings: Settings, tenant_id: UUID, kind: str) -> str:
    return f"{settings.api_public_url.rstrip('/')}/api/v1/messaging/provider/{tenant_id}/{kind}"


def build_wiring(settings: Settings) -> MessagingWiring:
    key = link_key(settings)
    callbacks = (
        settings.twilio_auth_token != ""
        and settings.api_public_url_usable
        and settings.env != "local"
    )
    return MessagingWiring(
        provider=build_provider(settings),
        keywords=keywords_of(settings),
        files=object_store(settings),
        links=LinkSettings(
            key=key, base_url=f"{settings.api_public_url.rstrip('/')}/api/v1/messaging/document"
        )
        if key and settings.api_public_url_usable
        else None,
        lookup=build_lookup(settings),
        status_callback=(lambda tenant_id: webhook_address(settings, tenant_id, "status"))
        if callbacks
        else None,
    )


class PortalSharedLinks:
    """Messaging's document links on the shared secure-link service of `portal`."""

    def __init__(self, session: AsyncSession) -> None:
        self._links = SecureLinkService(SqlLinkStore(session))

    async def issue(
        self, tenant_id: UUID, *, contact_id: UUID, link_id: UUID, days: int, by: UUID
    ) -> tuple[UUID, str, datetime]:
        made = await self._links.issue(
            tenant_id,
            purpose=SHARED_PURPOSE,
            contact_id=contact_id,
            record_type=SHARED_RECORD,
            record_id=link_id,
            days=days,
            single_use=False,
            by=by,
            by_module="messaging",
        )
        return made.link.id, made.token, made.link.expires_at

    async def open(self, tenant_id: UUID, token: str) -> UUID:
        try:
            found = await self._links.open(tenant_id, token, SHARED_PURPOSE)
        except LinkRefused as refused:
            raise NotFoundError(str(refused)) from refused
        if found.record_type != SHARED_RECORD:
            raise NotFoundError("this link does not open")
        return found.record_id

    async def withdraw(self, tenant_id: UUID, by: UUID, shared_link_id: UUID) -> None:
        await self._links.withdraw(tenant_id, by, shared_link_id)


def messaging_service(
    session: AsyncSession,
    provider: Provider = (None, None),
    *,
    now: Callable[[], datetime] = utcnow,
    keywords: Keywords = DEFAULT_KEYWORDS,
    wiring: MessagingWiring | None = None,
    routers: Mapping[str, ReplyRouter] | None = None,
) -> MessagingService:
    """Messaging on a tenant's session: what a module's own port is wired to. Without a
    provider it keeps and reads messages but sends none."""
    sender, delivery = provider
    store = SqlMessagingStore(session)
    files = wiring.files if wiring is not None else None
    permission = consent_service(session)
    return MessagingService(
        store,
        ContactReach(SqlContactStore(session), permission),
        provider=sender,
        delivery=delivery,
        templates=TEMPLATES,
        zones=BranchTimeZone(session),
        self_retrying=SELF_RETRYING,
        now=now,
        keywords=keywords,
        routers=routers,
        broadcasts=store,
        links=store,
        documents=MessagingDocuments(session, files) if files is not None else None,
        link_settings=wiring.links if wiring is not None else None,
        status_callback=wiring.status_callback if wiring is not None else None,
        lookup=wiring.lookup if wiring is not None else None,
        shared_links=PortalSharedLinks(session),
        contact_times=SqlContactTimesStore(session),
        channels=ContactChannels(SqlContactStore(session)),
        permission=ContactPermission(permission),
        events=OutboxBusinessEvents(SqlOutbox(session)),
        recipients=recipient_gate(session),
        versions=SqlTemplateVersionStore(session),
        audit=SqlAuditLog(session),
    )


def messaging_services(
    settings: Settings, wiring: MessagingWiring | None = None
) -> Callable[[AsyncSession], MessagingService]:
    """Messaging on a tenant's session, with this environment's provider."""
    wired = wiring or build_wiring(settings)

    def build(session: AsyncSession) -> MessagingService:
        return messaging_service(session, wired.provider, keywords=wired.keywords, wiring=wired)

    return build


def build_messaging_runtime(
    settings: Settings,
    routers: Callable[[AsyncSession, MessagingService], Mapping[str, ReplyRouter]] | None = None,
) -> MessagingRuntime:
    """Messaging's routes. `routers` gives, on a tenant's session, the modules that take a
    reply to their question (wired by `composition/messaging/replies.py`)."""
    wiring = build_wiring(settings)
    plain = messaging_services(settings, wiring)

    def with_replies(session: AsyncSession) -> MessagingService:
        if routers is None:
            return plain(session)
        return messaging_service(
            session,
            wiring.provider,
            keywords=wiring.keywords,
            wiring=wiring,
            routers=routers(session, plain(session)),
        )

    return MessagingRuntime(
        service=plain,
        with_replies=with_replies,
        webhooks=build_webhooks(settings),
        public_url=settings.api_public_url,
        link_key=wiring.links.key if wiring.links is not None else b"",
        recipients=recipient_gate,
    )
