"""A person messages a contact from their record, with documents as secure links, and the
shared allowed-channels rule of contacts decides before any message goes. All data is
invented."""

from __future__ import annotations

from uuid import UUID

import pytest

from connect.modules.messaging.domain.links import read_link
from connect.modules.messaging.domain.messages import Outgoing
from connect.modules.messaging.tests.test_texting import (
    DOCUMENT,
    KEY,
    NEIGHBOUR,
    NO_PHONE,
    PERSON,
    PHONE,
    TENANT,
    USER,
    Rig,
)
from connect.platform.common.errors import ValidationError


class Rule:
    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.asked: list[tuple[UUID, str, str]] = []

    async def refusal(
        self, tenant_id: UUID, contact_id: UUID, *, purpose: str, channel: str, address: str
    ) -> str:
        self.asked.append((contact_id, purpose, channel))
        return self.answer


async def test_a_text_from_the_record_carries_a_link_per_document() -> None:
    rig = Rig()
    message, links = await rig.service.send_to_contact(
        TENANT,
        by=USER,
        contact_id=PERSON,
        channel="text",
        body="Here is your paperwork.",
        purpose="care",
        document_ids=[DOCUMENT, DOCUMENT],
    )
    assert message.status == "queued" and message.record_type == "contact"
    assert len(links) == 1 and links[0].message_id == message.id
    text = rig.sent_bodies()[-1]
    assert text.startswith("Here is your paperwork.") and "Delivery ticket" not in text
    token = text.split("https://example.test/d/")[1].split()[0]
    claim = read_link(KEY, token)
    assert claim is not None and claim.link_id == links[0].id


async def test_a_message_from_the_record_is_checked_first() -> None:
    rig = Rig()
    with pytest.raises(ValidationError, match="not the contact's"):
        await rig.service.send_to_contact(
            TENANT,
            by=USER,
            contact_id=NEIGHBOUR,
            channel="text",
            body="Hello",
            purpose="care",
            document_ids=[DOCUMENT],
        )
    with pytest.raises(ValidationError, match="no number"):
        await rig.service.send_to_contact(
            TENANT, by=USER, contact_id=NO_PHONE, channel="text", body="Hi", purpose="care"
        )
    with pytest.raises(ValidationError, match="not by a call"):
        await rig.service.send_to_contact(
            TENANT,
            by=USER,
            contact_id=PERSON,
            channel="voice",
            body="Call me",
            purpose="care",
            document_ids=[DOCUMENT],
        )
    call, _links = await rig.service.send_to_contact(
        TENANT, by=USER, contact_id=PERSON, channel="voice", body="Please call", purpose="care"
    )
    assert call.status in ("blocked", "not_connected")


async def test_the_shared_rule_decides_when_wired() -> None:
    rig = Rig()
    rule = Rule("the contact asked not to be reached by text")
    rig.service._channels = rule  # pyright: ignore[reportPrivateUsage]
    sent = await rig.service.send(
        Outgoing(
            tenant_id=TENANT,
            channel="text",
            contact_id=PERSON,
            address=PHONE,
            body="Reply STOP to stop.",
            purpose="transactional",
            module="testing",
            idempotency_key="rule-1",
        )
    )
    assert sent.status == "blocked" and "asked not to be reached" in sent.problem
    assert rule.asked == [(PERSON, "transactional", "text")]
