"""Vapi telephony adapter."""

from typing import Any, cast

import httpx
import structlog

from connect.integrations.calls import outside_call
from connect.integrations.ports import CallLine, CallReport, OutboundCall
from connect.platform.common.errors import IntegrationNotConfigured, ServiceUnavailableError

_log = structlog.get_logger()

VAPI_BASE_URL = "https://api.vapi.ai"
_TIMEOUT_SECONDS = 15.0


class VapiTelephony:
    def __init__(self, *, api_key: str) -> None:
        self._api_key = api_key

    def place_call(self, *, to: str, from_number: str) -> str:
        if not self._api_key:
            raise IntegrationNotConfigured("Vapi is not configured")
        raise IntegrationNotConfigured("Vapi calling is not enabled in this skeleton")


class VapiVoiceAgent:
    """Asks Vapi to ring a visitor and run a saved assistant on the call.

    Errors name the failure, never the number or the provider's response body.
    """

    def __init__(
        self,
        *,
        api_key: str,
        assistant_id: str,
        phone_number_id: str,
        client: httpx.Client | None = None,
    ) -> None:
        self._api_key = api_key
        self._assistant_id = assistant_id
        self._phone_number_id = phone_number_id
        self._client = client

    @property
    def configured(self) -> bool:
        return bool(self._api_key and self._assistant_id and self._phone_number_id)

    def place_call(self, *, to: str, first_message: str, reference: str) -> str:
        if not self.configured:
            raise IntegrationNotConfigured("The voice assistant is not configured")
        body = {
            "assistantId": self._assistant_id,
            "phoneNumberId": self._phone_number_id,
            "customer": {"number": to},
            "assistantOverrides": {"firstMessage": first_message},
        }
        headers = {"Authorization": f"Bearer {self._api_key}"}
        try:
            with outside_call("vapi", "call.start") as note:
                if self._client is not None:
                    response = self._client.post(
                        f"{VAPI_BASE_URL}/call",
                        json=body,
                        headers=headers,
                        timeout=_TIMEOUT_SECONDS,
                    )
                else:
                    with httpx.Client(timeout=_TIMEOUT_SECONDS) as client:
                        response = client.post(f"{VAPI_BASE_URL}/call", json=body, headers=headers)
                note.status_code = response.status_code
        except httpx.HTTPError as exc:
            _log.warning("vapi.call_unreachable", reference=reference, error=type(exc).__name__)
            raise ServiceUnavailableError("The voice assistant could not be reached") from exc
        if response.status_code >= 400:
            _log.warning("vapi.call_rejected", reference=reference, status=response.status_code)
            raise ServiceUnavailableError("The voice assistant could not place the call")
        call_id = response.json().get("id")
        if not isinstance(call_id, str) or not call_id:
            _log.warning("vapi.call_without_id", reference=reference)
            raise ServiceUnavailableError("The voice assistant gave no call id")
        return call_id


class VapiOutboundVoice:
    """Implements `OutboundVoice` with Vapi: Intake's calls to patients and payers.

    Proven against the existing client: `POST /call` with `assistantId`, `phoneNumberId`,
    `customer.number` and `assistantOverrides.firstMessage`, answered with an `id`.
    NOT proven: how the per-call instructions and labels are passed, and how a finished
    call is read back. Both are guesses kept in `_unproven_overrides` and `_unproven_report`
    only, to be checked against Vapi's documentation and a test call before going live.
    Errors name the failure, never the number or the provider's response body.
    """

    def __init__(
        self,
        *,
        api_key: str,
        assistant_id: str,
        phone_number_id: str,
        client: httpx.Client | None = None,
    ) -> None:
        self._api_key = api_key
        self._assistant_id = assistant_id
        self._phone_number_id = phone_number_id
        self._client = client

    @property
    def configured(self) -> bool:
        return bool(self._api_key and self._assistant_id and self._phone_number_id)

    def _send(self, method: str, path: str, body: dict[str, object] | None) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self._api_key}"}
        url = f"{VAPI_BASE_URL}{path}"
        with outside_call("vapi", "call.start" if method == "POST" else "call.read") as note:
            if self._client is not None:
                response = self._client.request(
                    method, url, json=body, headers=headers, timeout=_TIMEOUT_SECONDS
                )
            else:
                with httpx.Client(timeout=_TIMEOUT_SECONDS) as client:
                    response = client.request(method, url, json=body, headers=headers)
            note.status_code = response.status_code
            return response

    def start(self, call: OutboundCall) -> str:
        if not self.configured:
            raise IntegrationNotConfigured("The voice assistant is not configured")
        body: dict[str, object] = {
            "assistantId": self._assistant_id,
            "phoneNumberId": call.phone_number_id or self._phone_number_id,
            "customer": {"number": call.to},
        }
        body.update(_unproven_overrides(call))
        try:
            response = self._send("POST", "/call", body)
        except httpx.HTTPError as exc:
            _log.warning(
                "vapi.call_unreachable", reference=call.reference, error=type(exc).__name__
            )
            raise ServiceUnavailableError("The voice assistant could not be reached") from exc
        if response.status_code >= 400:
            _log.warning(
                "vapi.call_rejected", reference=call.reference, status=response.status_code
            )
            raise ServiceUnavailableError("The voice assistant could not place the call")
        call_id = response.json().get("id")
        if not isinstance(call_id, str) or not call_id:
            _log.warning("vapi.call_without_id", reference=call.reference)
            raise ServiceUnavailableError("The voice assistant gave no call id")
        return call_id

    def report(self, provider_call_id: str) -> CallReport:
        if not self.configured:
            raise IntegrationNotConfigured("The voice assistant is not configured")
        try:
            response = self._send("GET", f"/call/{provider_call_id}", None)
        except httpx.HTTPError as exc:
            _log.warning("vapi.report_unreachable", error=type(exc).__name__)
            raise ServiceUnavailableError("The voice assistant could not be reached") from exc
        if response.status_code >= 400:
            _log.warning("vapi.report_rejected", status=response.status_code)
            raise ServiceUnavailableError("The voice assistant could not read the call")
        raw = response.json()
        if not isinstance(raw, dict):
            raise ServiceUnavailableError("The voice assistant gave no call")
        return _unproven_report(cast(dict[str, Any], raw))


def _unproven_overrides(call: OutboundCall) -> dict[str, object]:
    """UNPROVEN. The per-call part of the request body.

    Only `assistantOverrides.firstMessage` is seen in the existing client. The instructions
    are passed as a variable named `instructions` (`assistantOverrides.variableValues`), so
    the saved assistant's prompt must use it; the labels go in `metadata`. Both field names
    are assumptions. `call.rehearsal` is never sent."""
    return {
        "assistantOverrides": {
            "firstMessage": call.first_message,
            "variableValues": {"instructions": call.instructions},
        },
        "metadata": dict(call.metadata),
    }


_NO_ANSWER_REASONS = ("did-not-answer", "busy", "voicemail", "no-answer")


def _unproven_report(raw: dict[str, Any]) -> CallReport:
    """UNPROVEN. A finished call as Vapi's `GET /call/{id}` is assumed to give it: `status`
    ("ended" when done), `endedReason`, `messages` with `role` ("bot"/"assistant" or
    "user") and `message`, and `recordingUrl`. None of these is seen in the existing client.
    Anything not understood reads as still in progress or failed, never as an answer."""
    status = raw.get("status")
    if status != "ended":
        return CallReport(progress="in_progress")
    reason = str(raw.get("endedReason") or "")
    lines: list[CallLine] = []
    messages = raw.get("messages")
    if isinstance(messages, list):
        for entry in cast(list[Any], messages):
            if not isinstance(entry, dict):
                continue
            item = cast(dict[str, Any], entry)
            role, text = item.get("role"), item.get("message")
            if not isinstance(text, str) or not text.strip():
                continue
            if role in ("bot", "assistant"):
                lines.append(CallLine("assistant", text))
            elif role == "user":
                lines.append(CallLine("callee", text))
    recording = raw.get("recordingUrl")
    if any(word in reason for word in _NO_ANSWER_REASONS) and not any(
        line.speaker == "callee" for line in lines
    ):
        return CallReport(progress="no_answer", ended_reason=reason[:100])
    if not lines:
        return CallReport(progress="failed", ended_reason=reason[:100])
    return CallReport(
        progress="ended",
        lines=tuple(lines),
        recording=recording if isinstance(recording, str) else "",
        ended_reason=reason[:100],
    )
