"""Contact permission: recording and revoking consent events, the organization's switch for
outbound contact to people who did not ask, and the public answer `may_contact`.

`ConsentService.may_contact(tenant_id, contact_id, channel, purpose)` is the one call any
module makes (the `acquisition` module through a port its host wires): it answers whether
the person may be contacted on that channel for that purpose, and why, in one line. It reads
the record as stored: a merged record is refused, not followed, as the send gate does.

Recording a consent for care coordination, order updates or marketing also turns on the
contact's consent to that channel (with the number or address it was given for); revoking
every purpose on a channel turns it off. A consent for acquisition does neither: agreeing to
hear about becoming a customer is not agreeing to care or marketing messages.

Who may do it is decided before the call, by the route's permission. Switching the outbound
setting is written to the organization's audit log.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.contacts.application.ports import ContactStore
from connect.modules.contacts.domain.consent_events import (
    CONSENT_CHANNELS,
    CONSENT_PURPOSES,
    ConsentEvent,
    ContactVerdict,
    NewConsent,
    OutboundSetting,
    clean_consent,
    consent_verdict,
    revoke,
    switch_outbound,
)
from connect.modules.contacts.domain.people import ChannelConsent, phone_digits
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import NotFoundError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow


class ConsentStore(Protocol):
    async def events(self, tenant_id: UUID, contact_id: UUID) -> list[ConsentEvent]:
        """Every consent event of the contact, newest first (by when it was given)."""
        ...

    async def get_event(self, tenant_id: UUID, event_id: UUID) -> ConsentEvent | None: ...

    async def add_event(self, event: ConsentEvent) -> None:
        """Seals the address."""
        ...

    async def save_revocation(self, event: ConsentEvent) -> None:
        """Writes when, how and by whom the event was revoked; nothing else changes."""
        ...

    async def repoint(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        """Every event of contact `from_id` now names `to_id`."""
        ...

    async def outbound(self, tenant_id: UUID) -> OutboundSetting | None: ...

    async def save_outbound(self, tenant_id: UUID, setting: OutboundSetting) -> None: ...


_SETS_CHANNEL = ("care_coordination", "order_updates", "marketing")


def _consent_with(
    before: ChannelConsent, channel: str, agreed: bool, address: str
) -> ChannelConsent:
    if channel == "text":
        return replace(before, text=agreed, phone=address if agreed and address else before.phone)
    if channel == "email":
        return replace(
            before,
            email=agreed,
            email_address=address if agreed and address else before.email_address,
        )
    if agreed:
        return replace(before, call=True, phone=before.phone or address)
    return replace(
        before, call=False, call_written=False, call_written_source="", call_wording_version=""
    )


class ConsentService:
    def __init__(
        self,
        store: ConsentStore,
        contacts: ContactStore,
        *,
        audit: AuditLog | None = None,
        now: Callable[[], datetime] = utcnow,
        make_id: Callable[[], UUID] = new_id,
    ) -> None:
        self._store = store
        self._contacts = contacts
        self._audit = audit
        self._now = now
        self._new_id = make_id

    async def _existing(self, tenant_id: UUID, contact_id: UUID) -> UUID:
        person = await self._contacts.get(tenant_id, contact_id)
        if person is None:
            raise NotFoundError("that contact is not in your records")
        return person.id

    # ---- consent events ---------------------------------------------------------------

    async def events(self, tenant_id: UUID, contact_id: UUID) -> list[ConsentEvent]:
        return await self._store.events(tenant_id, await self._existing(tenant_id, contact_id))

    async def record(
        self, tenant_id: UUID, contact_id: UUID, new: NewConsent, *, by: UUID | None
    ) -> ConsentEvent:
        """Record that the person agreed, or withdrew. See the module's note for how the
        channel consent on the contact follows."""
        person_id = await self._existing(tenant_id, contact_id)
        event = clean_consent(
            new,
            tenant_id=tenant_id,
            contact_id=person_id,
            event_id=self._new_id(),
            by=by,
            now=self._now(),
        )
        await self._store.add_event(event)
        if event.action == "given" and event.purpose in _SETS_CHANNEL:
            await self._follow_channel(tenant_id, person_id, event.channel, True, event.address)
        elif event.action == "revoked" and event.purpose == "all":
            await self._revoke_active(tenant_id, person_id, event.channel, "staff", by)
            await self._follow_channel(tenant_id, person_id, event.channel, False, "")
        return event

    async def revoke(
        self, tenant_id: UUID, contact_id: UUID, event_id: UUID, *, how: str, by: UUID | None
    ) -> ConsentEvent:
        """Withdraw one consent that was given. It stays on file, with when and how."""
        person_id = await self._existing(tenant_id, contact_id)
        event = await self._store.get_event(tenant_id, event_id)
        if event is None or event.contact_id != person_id:
            raise NotFoundError("that consent is not on file for this contact")
        revoked = revoke(event, how=how, by=by, at=self._now())
        await self._store.save_revocation(revoked)
        return revoked

    async def _follow_channel(
        self, tenant_id: UUID, contact_id: UUID, channel: str, agreed: bool, address: str
    ) -> None:
        before = await self._contacts.consent(tenant_id, contact_id)
        after = _consent_with(before, channel, agreed, address)
        if after != before:
            await self._contacts.save_consent(tenant_id, contact_id, after)

    async def _revoke_active(
        self, tenant_id: UUID, contact_id: UUID, channel: str, how: str, by: UUID | None
    ) -> int:
        count = 0
        for event in await self._store.events(tenant_id, contact_id):
            if event.channel == channel and event.active:
                await self._store.save_revocation(revoke(event, how=how, by=by, at=self._now()))
                count += 1
        return count

    async def text_reply(
        self, tenant_id: UUID, contact_id: UUID, *, agreed: bool, address: str
    ) -> ConsentEvent | None:
        """A STOP or START texted back, after messaging changed the text consent: a STOP
        revokes every text consent in force and is kept as a revocation of every purpose; a
        START is kept as consent to care texts at that number. Nothing for a contact not on
        file."""
        person = await self._contacts.get(tenant_id, contact_id)
        if person is None:
            return None
        now = self._now()
        number = phone_digits(address)
        if not agreed:
            await self._revoke_active(tenant_id, person.id, "text", "text_reply", None)
        event = clean_consent(
            NewConsent(
                channel="text",
                purpose="care_coordination" if agreed else "all",
                action="given" if agreed else "revoked",
                source="text_reply",
                given_at=now,
                address=number if len(number) == 10 else "",
                note="replied START" if agreed else "replied STOP",
                module="messaging",
            ),
            tenant_id=tenant_id,
            contact_id=person.id,
            event_id=self._new_id(),
            by=None,
            now=now,
        )
        await self._store.add_event(event)
        return event

    async def call_consent_recorded(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        *,
        call: bool,
        written: bool,
        source: str,
        wording_version: str,
        by: UUID,
    ) -> ConsentEvent:
        """The consent to calls a person recorded on the contact (`record_call_consent`),
        also kept as a consent event. The channel consent was already saved."""
        person_id = await self._existing(tenant_id, contact_id)
        now = self._now()
        if not call:
            await self._revoke_active(tenant_id, person_id, "voice", "staff", by)
        event = clean_consent(
            NewConsent(
                channel="voice",
                purpose="care_coordination" if call else "all",
                action="given" if call else "revoked",
                source={"signed_form": "paper", "patient_link": "portal", "paper": "paper"}.get(
                    source, "staff"
                )
                if call and written
                else "staff",
                given_at=now,
                wording_version=wording_version if call and written else "",
                note="written permission on file" if call and written else "",
                module="contacts",
            ),
            tenant_id=tenant_id,
            contact_id=person_id,
            event_id=self._new_id(),
            by=by,
            now=now,
        )
        await self._store.add_event(event)
        return event

    # ---- the answer -------------------------------------------------------------------

    async def may_contact(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        channel: str,
        purpose: str,
        *,
        address: str = "",
        ai_voice: bool = False,
        recorded: bool = False,
    ) -> ContactVerdict:
        """May we contact this person on this channel (text, email, voice) for this purpose
        (care_coordination, order_updates, marketing, acquisition, or a message purpose:
        transactional, care), and why. For a call, say whether it uses an AI voice and
        whether it is recorded: each needs the person's agreement."""
        person = await self._contacts.get(tenant_id, contact_id)
        consent = (
            await self._contacts.consent(tenant_id, person.id)
            if person is not None
            else ChannelConsent()
        )
        events = await self._store.events(tenant_id, person.id) if person is not None else []
        setting = await self.outbound(tenant_id)
        return consent_verdict(
            person,
            consent,
            events,
            setting,
            channel=channel,
            purpose=purpose,
            address=address,
            ai_voice=ai_voice,
            recorded=recorded,
        )

    async def permissions(self, tenant_id: UUID, contact_id: UUID) -> list[ContactVerdict]:
        """The answer for every channel and purpose, for the contact's page."""
        person_id = await self._existing(tenant_id, contact_id)
        person = await self._contacts.get(tenant_id, person_id)
        consent = await self._contacts.consent(tenant_id, person_id)
        events = await self._store.events(tenant_id, person_id)
        setting = await self.outbound(tenant_id)
        return [
            consent_verdict(person, consent, events, setting, channel=channel, purpose=purpose)
            for channel in CONSENT_CHANNELS
            for purpose in CONSENT_PURPOSES
        ]

    # ---- the organization's switch ----------------------------------------------------

    async def outbound(self, tenant_id: UUID) -> OutboundSetting:
        return await self._store.outbound(tenant_id) or OutboundSetting()

    async def switch_outbound(
        self,
        tenant_id: UUID,
        *,
        on: bool,
        confirmed: bool,
        wording_version: str,
        by: UUID,
        email: str,
    ) -> OutboundSetting:
        """An administrator switches outbound contact to people who did not ask on (after
        confirming the organization's own legal review) or off. Audited."""
        before = await self.outbound(tenant_id)
        after = switch_outbound(
            before,
            on=on,
            confirmed=confirmed,
            wording_version=wording_version,
            by=by,
            email=email,
            at=self._now(),
        )
        await self._store.save_outbound(tenant_id, after)
        if self._audit is not None:
            await self._audit.record(
                AuditRecord(
                    actor_kind="user",
                    actor_id=by,
                    action="contacts.outbound_unasked." + ("on" if on else "off"),
                    target_type="contacts_outbound",
                    target_id=str(tenant_id),
                    detail={
                        "before": before.unasked_outbound,
                        "after": after.unasked_outbound,
                        "legal_review_confirmed": confirmed if on else None,
                        "wording_version": after.wording_version if on else None,
                    },
                )
            )
        return after


class ConsentEventsFollow:
    """When two contacts are merged, the consent events of the merged one follow, so a
    withdrawal is never lost."""

    def __init__(self, store: ConsentStore) -> None:
        self._store = store

    async def contact_merged(self, tenant_id: UUID, kept_id: UUID, merged_id: UUID) -> None:
        await self._store.repoint(tenant_id, merged_id, kept_id)
