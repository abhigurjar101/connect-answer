"""SMTP sender used with Mailpit locally and as a fallback beside SES."""

import smtplib
from email.message import EmailMessage

from connect.integrations.ports import Attachment
from connect.platform.common.errors import IntegrationNotConfigured


class SmtpEmailSender:
    def __init__(self, *, host: str, port: int, sender: str) -> None:
        self._host = host
        self._port = port
        self._sender = sender

    def send(self, *, to: str, subject: str, body: str) -> str:
        return self._send(self._message(to, subject, body))

    def send_with_attachment(
        self, *, to: str, subject: str, body: str, attachment: Attachment
    ) -> str:
        message = self._message(to, subject, body)
        main, _, sub = attachment.content_type.partition("/")
        message.add_attachment(
            attachment.data,
            maintype=main or "application",
            subtype=sub or "octet-stream",
            filename=attachment.name,
        )
        return self._send(message)

    def _message(self, to: str, subject: str, body: str) -> EmailMessage:
        if not self._host or not self._sender:
            raise IntegrationNotConfigured("SMTP email is not configured")
        message = EmailMessage()
        message["From"] = self._sender
        message["To"] = to
        message["Subject"] = subject
        message.set_content(body)
        return message

    def _send(self, message: EmailMessage) -> str:
        with smtplib.SMTP(self._host, self._port, timeout=10) as client:
            client.send_message(message)
        return message["Message-ID"] or str(message["Subject"])
