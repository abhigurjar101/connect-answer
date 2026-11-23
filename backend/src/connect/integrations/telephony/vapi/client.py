"""Vapi telephony adapter."""

import httpx
import structlog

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
            if self._client is not None:
                response = self._client.post(
                    f"{VAPI_BASE_URL}/call", json=body, headers=headers, timeout=_TIMEOUT_SECONDS
                )
            else:
                with httpx.Client(timeout=_TIMEOUT_SECONDS) as client:
                    response = client.post(f"{VAPI_BASE_URL}/call", json=body, headers=headers)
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
