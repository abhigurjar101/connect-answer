"""The recipient check before patient data leaves, as one service every channel asks.

Messaging asks it before a text or an email, documents before emailing a file, Intake
before faxing a doctor, the portal before sharing an order with a place. The answer is
"go" (verified, or the organization's switch is off) or "wait": then the send does not go,
a "Needs you" item is raised for a person, and the send is kept as held where the channel
keeps its sends. A person confirms the recipient (kept, so the next send to it goes) and
sends again.

The switch is off for every organization. Switching it on needs the preview first ("these
N sends of the last 30 days would now wait for a person") and is written to the audit log.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.messaging.application.ports import MessagingStore, Reach
from connect.modules.messaging.domain.recipients import (
    CHANNEL_LABEL,
    MAX_PREVIEW,
    PREVIEW_DAYS,
    WAIT_KIND,
    RecipientChannel,
    RecipientFacts,
    RecipientPreview,
    RecipientSwitch,
    SentRecipient,
    Verdict,
    VerifiedBy,
    check_channel,
    check_switch_on,
    decide,
    masked,
    preview,
    preview_since,
    recipient_address,
    unique_addresses,
    verified_by,
)
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import ValidationError
from connect.platform.common.time import utcnow


class ContactReach(Protocol):
    """The addresses a contact has on file: all the gate reads of `contacts`."""

    async def reach(self, tenant_id: UUID, contact_id: UUID) -> Reach: ...


class RecipientStore(Protocol):
    async def recipient_switch(self, tenant_id: UUID) -> RecipientSwitch | None: ...

    async def save_recipient_switch(self, switch: RecipientSwitch) -> None: ...

    async def recipient_confirmed(self, tenant_id: UUID, channel: str, address: str) -> bool:
        """Whether a person confirmed this address for this channel."""
        ...

    async def confirm_recipient(
        self, tenant_id: UUID, channel: str, address: str, *, by: UUID, at: datetime, note: str
    ) -> None:
        """Keep a person's confirmation. The address is kept only as its keyed fingerprint."""
        ...


class RecipientDirectory(Protocol):
    async def holds(self, tenant_id: UUID, channel: str, address: str) -> bool:
        """Whether the directory holds this fax number or email (an active entry), or, for
        the portal, whether the place was added or confirmed by a person."""
        ...


class RecipientWaits(Protocol):
    async def raise_wait(
        self,
        tenant_id: UUID,
        *,
        module: str,
        record_type: str,
        record_id: UUID,
        summary: str,
        details: dict[str, str],
    ) -> None:
        """A "Needs you" item for a person: a send waits for its recipient to be confirmed."""
        ...


class RecentSends(Protocol):
    async def recent(self, tenant_id: UUID, since: datetime, limit: int) -> list[SentRecipient]:
        """Sends out since the time, of one channel source, newest first."""
        ...


@dataclass(frozen=True, slots=True)
class SendFacts:
    """One send a channel is about to make."""

    channel: str
    address: str
    module: str
    record_type: str
    record_id: UUID
    contact_id: UUID | None = None
    carries_phi: bool = True
    on_file: tuple[str, ...] = ()
    """Addresses the caller already knows are the contact's own (else asked of contacts)."""


class RecipientGate:
    def __init__(
        self,
        store: RecipientStore,
        *,
        directory: RecipientDirectory | None = None,
        consent: ContactReach | None = None,
        waits: RecipientWaits | None = None,
        sources: Sequence[RecentSends] = (),
        audit: AuditLog | None = None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._directory = directory
        self._consent = consent
        self._waits = waits
        self._sources = tuple(sources)
        self._audit = audit
        self._now = now

    # ---- the switch ----------------------------------------------------------------------

    async def switch(self, tenant_id: UUID) -> RecipientSwitch:
        return await self._store.recipient_switch(tenant_id) or RecipientSwitch(tenant_id)

    async def is_on(self, tenant_id: UUID) -> bool:
        return (await self.switch(tenant_id)).on

    async def set_switch(
        self, tenant_id: UUID, by: UUID, *, on: bool, previewed: int | None
    ) -> RecipientSwitch:
        """Switch the check on (after the preview) or off. A change is audited."""
        check_switch_on(on, previewed)
        before = await self.switch(tenant_id)
        saved = RecipientSwitch(tenant_id=tenant_id, on=on, updated_at=self._now(), updated_by=by)
        await self._store.save_recipient_switch(saved)
        if before.on != on and self._audit is not None:
            await self._audit.record(
                AuditRecord(
                    actor_kind="user",
                    actor_id=by,
                    action="messaging.recipient_check.switched",
                    target_type="recipient_check",
                    target_id=str(tenant_id),
                    detail={"on": on, "previewed": previewed},
                )
            )
        return saved

    # ---- one recipient -------------------------------------------------------------------

    async def _facts(
        self,
        tenant_id: UUID,
        channel: RecipientChannel,
        address: str,
        contact_id: UUID | None,
        on_file: Sequence[str],
    ) -> RecipientFacts:
        known = list(on_file)
        if contact_id is not None and self._consent is not None and channel in ("email", "text"):
            reach = await self._consent.reach(tenant_id, contact_id)
            if reach.found:
                if channel == "email":
                    known += [reach.email_address, reach.email_on_file]
                else:
                    known += [reach.phone, reach.phone_on_file]
        in_directory = (
            self._directory is not None
            and channel in ("email", "fax", "portal")
            and await self._directory.holds(tenant_id, channel, address)
        )
        facts = RecipientFacts(
            channel=channel,
            address=address,
            on_file=unique_addresses(known),
            in_directory=in_directory,
        )
        if verified_by(facts):
            return facts
        confirmed = await self._store.recipient_confirmed(
            tenant_id, channel, recipient_address(channel, address)
        )
        return RecipientFacts(
            channel=channel,
            address=address,
            on_file=facts.on_file,
            in_directory=False,
            confirmed=confirmed,
        )

    async def confirmed(self, tenant_id: UUID, channel: str, address: str) -> bool:
        """Whether a person of the organization confirmed this recipient."""
        checked = check_channel(channel)
        return await self._store.recipient_confirmed(
            tenant_id, checked, recipient_address(checked, address)
        )

    async def verified(
        self, tenant_id: UUID, channel: str, address: str, *, contact_id: UUID | None = None
    ) -> VerifiedBy:
        return verified_by(
            await self._facts(tenant_id, check_channel(channel), address, contact_id, ())
        )

    async def check(self, tenant_id: UUID, send: SendFacts) -> Verdict:
        """Whether this send goes now. Waiting raises a "Needs you" item; the caller keeps the
        send as held and does not send it."""
        channel = check_channel(send.channel)
        on = await self.is_on(tenant_id)
        if not on:
            # Off: exactly as today. Nothing more is asked.
            return Verdict(channel, "", False, "recipient check is off: sent as before")
        facts = await self._facts(tenant_id, channel, send.address, send.contact_id, send.on_file)
        verdict = decide(True, send.carries_phi, facts)
        if verdict.waits and self._waits is not None:
            await self._waits.raise_wait(
                tenant_id,
                module=send.module,
                record_type=send.record_type,
                record_id=send.record_id,
                summary=(
                    f"{CHANNEL_LABEL[channel]} waits: confirm the recipient "
                    f"{masked(channel, send.address)} before patient data goes"
                ),
                details={
                    "kind": WAIT_KIND,
                    "channel": channel,
                    "module": send.module,
                    "recipient": masked(channel, send.address),
                },
            )
        return verdict

    async def confirm(
        self, tenant_id: UUID, by: UUID, *, channel: str, address: str, note: str = ""
    ) -> VerifiedBy:
        """A person confirms a recipient: the next send to it goes."""
        checked = check_channel(channel)
        plain = recipient_address(checked, address)
        if not plain:
            raise ValidationError("give the number or address to confirm")
        await self._store.confirm_recipient(
            tenant_id, checked, plain, by=by, at=self._now(), note=" ".join(note.split())[:500]
        )
        if self._audit is not None:
            await self._audit.record(
                AuditRecord(
                    actor_kind="user",
                    actor_id=by,
                    action="messaging.recipient.confirmed",
                    target_type="recipient",
                    target_id=checked,
                    detail={"recipient": masked(checked, address)},
                )
            )
        return "confirmed"

    # ---- the preview ---------------------------------------------------------------------

    async def preview(self, tenant_id: UUID, *, days: int = PREVIEW_DAYS) -> RecipientPreview:
        """The sends of the last `days` days (and those still waiting to go) whose recipient
        is not verified: what would now wait for a person. Changes nothing."""
        since = preview_since(self._now(), days)
        seen: list[SentRecipient] = []
        for source in self._sources:
            seen.extend(await source.recent(tenant_id, since, MAX_PREVIEW))
        seen = sorted(seen, key=lambda s: s.at, reverse=True)[:MAX_PREVIEW]
        looked: list[tuple[SentRecipient, VerifiedBy]] = []
        for sent in seen:
            facts = await self._facts(tenant_id, sent.channel, sent.address, sent.contact_id, ())
            looked.append((sent, verified_by(facts)))
        return preview(since, looked)


_SEEN_STATUSES = frozenset(
    {"scheduled", "queued", "sent", "delivered", "failed", "not_connected", "held"}
)


class MessagesSent:
    """Messaging's own sends for the preview: texts, emails and faxes out since the time,
    sent or still waiting to go. A message kept without its address (Intake's, from before
    messaging kept addresses) cannot be judged and is left out."""

    def __init__(self, store: MessagingStore) -> None:
        self._store = store

    async def recent(self, tenant_id: UUID, since: datetime, limit: int) -> list[SentRecipient]:
        found: list[SentRecipient] = []
        offset = 0
        while len(found) < limit:
            page, _total = await self._store.messages(tenant_id, limit=100, offset=offset)
            if not page:
                break
            for message in page:
                if message.created_at < since:
                    return found
                if (
                    message.direction != "out"
                    or message.channel not in ("text", "email", "fax")
                    or message.status not in _SEEN_STATUSES
                    or not message.address
                ):
                    continue
                found.append(
                    SentRecipient(
                        ref=str(message.id),
                        channel=check_channel(message.channel),
                        module=message.module or "messaging",
                        at=message.created_at,
                        status=message.status,
                        address=message.address,
                        contact_id=message.contact_id,
                        record_type=message.record_type,
                        record_id=message.record_id,
                    )
                )
            offset += len(page)
        return found[:limit]
