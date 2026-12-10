"""Intake's Vapi adapter for outbound calls: the request body uses only the fields the
existing client is known to send, never the simulator's rehearsal, and a finished call is
read into lines. The read shape is unproven against Vapi itself. Synthetic data only."""

from __future__ import annotations

import httpx

from connect.integrations.ports import OutboundCall
from connect.integrations.telephony.vapi.client import VapiOutboundVoice


def test_the_vapi_adapter_sends_the_known_shape_and_never_the_rehearsal() -> None:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if request.method == "POST":
            return httpx.Response(201, json={"id": "call-1"})
        return httpx.Response(
            200,
            json={
                "status": "ended",
                "endedReason": "customer-ended-call",
                "messages": [
                    {"role": "bot", "message": "Hello."},
                    {"role": "user", "message": "This is Dana."},
                ],
                "recordingUrl": "https://example.test/rec",
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    voice = VapiOutboundVoice(
        api_key="test-key", assistant_id="asst-test", phone_number_id="pn-test", client=client
    )
    call_id = voice.start(
        OutboundCall(
            to="+15550100111",
            first_message="Hello.",
            instructions="Be brief.",
            reference="ref-1",
            metadata={"purpose": "payer_auth_status"},
            rehearsal={"name": "Testa Sampleton"},
        )
    )
    assert call_id == "call-1"
    body = sent[0].content.decode()
    assert '"assistantId":"asst-test"' in body.replace(" ", "")
    assert '"phoneNumberId":"pn-test"' in body.replace(" ", "")
    assert "Testa" not in body and "rehearsal" not in body
    report = voice.report("call-1")
    assert report.progress == "ended"
    assert [line.speaker for line in report.lines] == ["assistant", "callee"]
    unconfigured = VapiOutboundVoice(api_key="", assistant_id="", phone_number_id="")
    assert not unconfigured.configured
