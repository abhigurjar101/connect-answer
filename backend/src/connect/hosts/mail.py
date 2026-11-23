"""The mail providers Sam's mailbox can be with, built once for the API and the scheduler
so they never disagree."""

from __future__ import annotations

from connect.integrations.email.microsoft import MicrosoftMailClient
from connect.platform.config.settings import Settings


def build_microsoft_mail(settings: Settings) -> MicrosoftMailClient:
    """Our multi-tenant Entra app. Without its client id and secret, the Microsoft button
    says Microsoft is not switched on; nothing else changes."""
    return MicrosoftMailClient(
        client_id=settings.outreach_microsoft_client_id,
        client_secret=settings.outreach_microsoft_client_secret,
    )
