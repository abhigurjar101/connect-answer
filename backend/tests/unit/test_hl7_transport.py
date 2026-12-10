"""HL7 version 2 transports with no network: MLLP framing and the local fake of a
partner, which answers AA, refuses (AR) or does not answer when told to. All names and
numbers are invented."""

from datetime import UTC, datetime
from uuid import UUID

import pytest

from connect.integrations.hl7.fake import FakeHl7Transport
from connect.integrations.hl7.mllp import Decoder, frame
from connect.integrations.ports import Hl7Endpoint, NoAnswer
from connect.modules.integrations.domain.hl7 import Party, read_ack
from connect.modules.integrations.domain.hl7_records import PersonOut, adt_message

AT = datetime(2026, 12, 3, 9, 30, tzinfo=UTC)


def test_mllp_frames() -> None:
    decoder = Decoder()
    data = b"noise" + frame("MSH|one") + frame("MSH|two")[:5]
    assert decoder.feed(data) == ["MSH|one"]
    assert decoder.feed(frame("MSH|two")[5:]) == ["MSH|two"]


def test_the_fake_partner_answers() -> None:
    fake = FakeHl7Transport()
    connection = UUID(int=7)
    endpoint = Hl7Endpoint(UUID(int=1), connection, "mllp", host="partner.test", port=2575)
    text = adt_message(
        Party(), event="A04", control_id="C9", at=AT, person=PersonOut("c", {"last_name": "X"})
    )
    assert read_ack(fake.send(endpoint, text)).code == "AA"
    fake.refuse_next.add(connection)
    assert read_ack(fake.send(endpoint, text)).code == "AR"
    fake.fail_next.add(connection)
    with pytest.raises(NoAnswer):
        fake.send(endpoint, text)
    assert len(fake.sent(connection)) == 2
