"""The send gate with contact permission: every message it lets through keeps why, a send
that asks for a consent purpose, an AI voice or a recording needs contact permission, and
what was asked is asked again when the message is sent again. All data is invented."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from uuid import UUID

from connect.modules.messaging.application.service import MessagingService
from connect.modules.messaging.domain.messages import SENDING, GateAnswer, Outgoing, Reach
from connect.modules.messaging.tests.fakes import FakeProvider, FixedReach, MemoryMessagingStore

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("44444444-4444-4444-8444-444444444441")
NOW = datetime(2026, 11, 23, 15, 0, tzinfo=UTC)
PHONE = "5550100142"


@dataclass
class Asked:
    purpose: str
    channel: str
    consent_purpose: str
    ai_voice: bool
    recorded: bool


class FakePermission:
    def __init__(self, answer: GateAnswer) -> None:
        self.answer = answer
        self.asked: list[Asked] = []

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
        self.asked.append(Asked(purpose, channel, consent_purpose, ai_voice, recorded))
        return self.answer


def service(
    store: MemoryMessagingStore,
    provider: FakeProvider,
    permission: FakePermission | None = None,
    reach: Reach | None = None,
) -> MessagingService:
    return MessagingService(
        store,
        FixedReach(
            {PERSON: reach or Reach(found=True, text=True, email=True, call=True, phone=PHONE)}
        ),
        provider=provider,
        delivery=provider,
        now=lambda: NOW,
        permission=permission,
    )


def out(**changes: object) -> Outgoing:
    base = Outgoing(
        tenant_id=TENANT,
        channel="text",
        contact_id=PERSON,
        address=PHONE,
        body="Your order is ready. Reply STOP to stop.",
        purpose="care",
        module="testing",
        idempotency_key="k1",
    )
    return replace(base, **changes)  # pyright: ignore[reportArgumentType]


async def test_without_contact_permission_a_send_keeps_the_channel_consent_as_why() -> None:
    store, provider = MemoryMessagingStore(), FakeProvider()
    sent = await service(store, provider).send(out())
    assert sent.status in SENDING
    assert sent.allowed_why == "the contact's consent to text on the contact record"
    stored = store.rows[sent.id]
    assert stored.allowed_why == sent.allowed_why
    asked = await service(store, provider).send(out(purpose="transactional", idempotency_key="k2"))
    assert "asked for this message" in asked.allowed_why


async def test_a_refused_send_keeps_no_why() -> None:
    store, provider = MemoryMessagingStore(), FakeProvider()
    blocked = await service(store, provider, reach=Reach(found=True)).send(out())
    assert blocked.status == "blocked" and blocked.allowed_why == ""
    assert blocked.problem == "there is no consent on file to text the contact"
    assert provider.taken == []


async def test_what_needs_contact_permission_does_not_go_without_it() -> None:
    store, provider = MemoryMessagingStore(), FakeProvider()
    gate = service(store, provider)
    for changes in (
        {"consent_purpose": "acquisition", "purpose": "marketing"},
        {"channel": "voice", "ai_voice": True},
        {"channel": "voice", "recorded": True},
    ):
        blocked = await gate.send(out(idempotency_key=str(changes), **changes))
        assert blocked.status == "blocked"
        assert blocked.problem == "contact permission is not set up here"
    assert provider.taken == []


async def test_contact_permission_decides_and_its_reason_is_kept() -> None:
    store, provider = MemoryMessagingStore(), FakeProvider()
    permission = FakePermission(GateAnswer(refusal="", why="consent to text for acquisition"))
    sent = await service(store, provider, permission).send(
        out(purpose="marketing", consent_purpose="acquisition")
    )
    assert sent.status in SENDING and sent.allowed_why == "consent to text for acquisition"
    assert permission.asked[-1].consent_purpose == "acquisition"
    assert store.rows[sent.id].consent_purpose == "acquisition"
    permission.answer = GateAnswer(refusal="the contact withdrew consent to text")
    blocked = await service(store, provider, permission).send(out(idempotency_key="k2"))
    assert blocked.status == "blocked"
    assert blocked.problem == "the contact withdrew consent to text"
    assert blocked.allowed_why == ""


async def test_a_call_asks_for_its_ai_voice_and_recording() -> None:
    store, provider = MemoryMessagingStore(), FakeProvider()
    permission = FakePermission(GateAnswer(refusal="", why="consent to call (phone)"))
    call = await service(store, provider, permission).send(
        out(channel="voice", ai_voice=True, recorded=True)
    )
    # Calls are not placed yet; the reason is kept all the same.
    assert call.status == "not_connected" and call.allowed_why == "consent to call (phone)"
    assert (permission.asked[-1].ai_voice, permission.asked[-1].recorded) == (True, True)


async def test_sending_again_asks_the_same_of_contact_permission() -> None:
    store, provider = MemoryMessagingStore(), FakeProvider()
    permission = FakePermission(GateAnswer(refusal="no consent for acquisition"))
    gate = service(store, provider, permission)
    blocked = await gate.send(out(purpose="marketing", consent_purpose="acquisition"))
    assert blocked.status == "blocked"
    permission.answer = GateAnswer(refusal="", why="outbound to people who did not ask is on")
    again = await gate.resend(TENANT, blocked.id, by=USER)
    assert again.status in SENDING
    assert permission.asked[-1].consent_purpose == "acquisition"
    assert again.allowed_why == "outbound to people who did not ask is on"
