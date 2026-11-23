"""The unsubscribe link in every email, and what happens when it is used.

The link carries a signed token naming one lead of one organization, so it cannot be
made up or changed. It never expires: a person must be able to stop emails from an old
message. Opening the link shows a page; the person confirms there. A mail app's
one-click button confirms for them.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from connect.modules.outreach.application.ports import AgentStore, LeadStore, Secrets
from connect.platform.common.time import utcnow

PURPOSE = "unsubscribe"
PATH = "/api/v1/outreach/unsubscribe"


def make_token(secrets: Secrets, *, tenant_id: UUID, lead_id: UUID) -> str:
    message = f"{tenant_id.hex}.{lead_id.hex}"
    return f"{message}.{secrets.sign(PURPOSE, message)}"


def parse_token(secrets: Secrets, token: str) -> tuple[UUID, UUID] | None:
    """The organization and lead a token names, or None if we did not make it."""
    parts = token.split(".")
    if len(parts) != 3 or not secrets.verify(PURPOSE, ".".join(parts[:2]), parts[2]):
        return None
    try:
        return UUID(hex=parts[0]), UUID(hex=parts[1])
    except ValueError:
        return None


def url_for(secrets: Secrets, api_public_url: str, *, tenant_id: UUID, lead_id: UUID) -> str:
    token = make_token(secrets, tenant_id=tenant_id, lead_id=lead_id)
    return f"{api_public_url.rstrip('/')}{PATH}/{token}"


def mask(address: str) -> str:
    """`pat@example.com` as `p**@example.com`, so the page does not show a whole address."""
    name, _, domain = address.partition("@")
    return f"{name[:1]}{'*' * max(len(name) - 1, 1)}@{domain}"


@dataclass(frozen=True, slots=True)
class Subscriber:
    masked_address: str
    business_name: str
    already_stopped: bool


class UnsubscribeDesk:
    def __init__(
        self,
        *,
        agents: AgentStore,
        leads: LeadStore,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._agents = agents
        self._leads = leads
        self._clock = clock or utcnow

    async def lookup(self, tenant_id: UUID, lead_id: UUID) -> Subscriber | None:
        lead = await self._leads.get(tenant_id, lead_id)
        if lead is None:
            return None
        agent = await self._agents.get(tenant_id)
        return Subscriber(
            masked_address=mask(lead.email),
            business_name=agent.settings.business_name if agent else "",
            already_stopped=lead.status != "active",
        )

    async def confirm(self, tenant_id: UUID, lead_id: UUID) -> bool:
        """Stop emails to this lead for good. Doing it twice changes nothing. A lead who
        was already stopped for another reason stays stopped. False for an unknown lead."""
        lead = await self._leads.get(tenant_id, lead_id)
        if lead is None:
            return False
        if lead.status == "active":
            await self._leads.set_status(tenant_id, lead_id, "unsubscribed", now=self._clock())
        return True
