"""Amazon SES email adapter."""

from connect.platform.common.errors import IntegrationNotConfigured


class SesEmailSender:
    """SES delivery is added with the outreach module. The port is stable now."""

    def __init__(self, *, region: str, sender: str) -> None:
        self._region = region
        self._sender = sender

    def send(self, *, to: str, subject: str, body: str) -> str:
        if not self._region or not self._sender:
            raise IntegrationNotConfigured("SES email is not configured")
        raise IntegrationNotConfigured("SES delivery is not enabled in this skeleton")
