"""Twilio Lookup against a stand-in transport: no call leaves the machine. Numbers are
invented."""

from __future__ import annotations

import httpx
import pytest

from connect.integrations.messaging.twilio_lookup import TwilioLookup
from connect.integrations.ports import OutsideSystemError


def _client(status: int, body: object) -> tuple[httpx.Client, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json=body)

    return httpx.Client(transport=httpx.MockTransport(answer)), seen


def test_a_mobile_number_and_its_carrier() -> None:
    client, seen = _client(
        200,
        {
            "phone_number": "+15550100111",
            "valid": True,
            "line_type_intelligence": {"type": "mobile", "carrier_name": "Sample Wireless"},
        },
    )
    found = TwilioLookup(account_sid="AC1", auth_token="t", client=client).lookup("555-010-0111")
    assert (found.valid, found.line_type, found.carrier) == (True, "mobile", "Sample Wireless")
    assert seen[0].url.path.endswith("/v2/PhoneNumbers/+15550100111")
    assert seen[0].url.params["Fields"] == "line_type_intelligence"


def test_voip_unknown_and_refusals() -> None:
    client, _ = _client(200, {"valid": True, "line_type_intelligence": {"type": "nonFixedVoip"}})
    assert TwilioLookup(account_sid="AC1", auth_token="t", client=client).lookup(
        "5550100111"
    ).line_type == ("voip")
    client, _ = _client(404, {})
    assert (
        not TwilioLookup(account_sid="AC1", auth_token="t", client=client)
        .lookup("5550100111")
        .valid
    )
    client, _ = _client(401, {})
    with pytest.raises(OutsideSystemError):
        TwilioLookup(account_sid="AC1", auth_token="t", client=client).lookup("5550100111")
    with pytest.raises(OutsideSystemError):
        TwilioLookup(account_sid="").lookup("5550100111")
