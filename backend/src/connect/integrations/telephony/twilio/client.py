"""Twilio telephony adapter."""

from connect.platform.common.errors import IntegrationNotConfigured


class TwilioTelephony:
    def __init__(self, *, account_sid: str, auth_token: str) -> None:
        self._account_sid = account_sid
        self._auth_token = auth_token

    def place_call(self, *, to: str, from_number: str) -> str:
        if not self._account_sid or not self._auth_token:
            raise IntegrationNotConfigured("Twilio is not configured")
        raise IntegrationNotConfigured("Twilio calling is not enabled in this skeleton")
