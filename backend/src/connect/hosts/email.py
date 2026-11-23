"""The email sender every host process uses."""

from connect.integrations.email.graph import GraphEmailSender
from connect.integrations.email.smtp import SmtpEmailSender
from connect.integrations.ports import EmailSender
from connect.platform.config.settings import Settings


def build_email_sender(settings: Settings) -> EmailSender:
    """Microsoft 365 when its app is configured, otherwise plain SMTP (Mailpit locally)."""
    graph = GraphEmailSender(
        tenant_id=settings.graph_tenant_id,
        client_id=settings.graph_client_id,
        client_secret=settings.graph_client_secret,
        sender=settings.email_from,
    )
    if graph.configured:
        return graph
    return SmtpEmailSender(
        host=settings.smtp_host,
        port=settings.smtp_port,
        sender=settings.email_from,
    )
