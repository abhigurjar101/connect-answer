"""The local fake of an outside system behind the `PartnerFeed` port: messages handed out in
order from a cursor, a message sent once per external id, a refusal, no answer when told,
and a file by its reference. All names are invented."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from connect.integrations.partners.fake import FakePartnerFeed
from connect.integrations.ports import NoAnswer, PartnerFile, PartnerMessage

AT = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)


def test_the_local_fake_hands_out_in_order_and_sends_once() -> None:
    feed = FakePartnerFeed()
    for n in range(3):
        feed.put("c", PartnerMessage("person", f"M-{n}", {"n": n}, AT))
    first = feed.receive(connection="c", after="", limit=2)
    assert [m.external_id for m in first.messages] == ["M-0", "M-1"]
    rest = feed.receive(connection="c", after=first.cursor, limit=2)
    assert [m.external_id for m in rest.messages] == ["M-2"]
    message = PartnerMessage("order.status", "S-1", {"status": "done"}, AT)
    outcome = feed.send(connection="c", message=message)
    assert outcome.accepted and feed.send(connection="c", message=message) == outcome
    assert len(feed.sent("c")) == 1
    refused = feed.send(connection="c", message=PartnerMessage("x", "S-2", {"refuse": True}, AT))
    assert not refused.accepted
    feed.fail_next.add("c")
    with pytest.raises(NoAnswer):
        feed.receive(connection="c", after="", limit=1)
    feed.put_file("c", "F", PartnerFile("a.pdf", "application/pdf", b"%PDF"))
    assert feed.file(connection="c", reference="F").data == b"%PDF"
