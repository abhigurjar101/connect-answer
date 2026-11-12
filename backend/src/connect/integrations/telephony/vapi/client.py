"""Vapi telephony adapter."""

from connect.platform.common.errors import IntegrationNotConfigured


class VapiTelephony:
    def __init__(self, *, api_key: str) -> None:
        self._api_key = api_key

    def place_call(self, *, to: str, from_number: str) -> str:
        if not self._api_key:
            raise IntegrationNotConfigured("Vapi is not configured")
        raise IntegrationNotConfigured("Vapi calling is not enabled in this skeleton")
