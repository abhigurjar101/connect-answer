"""Open and click links: making them, checking them, and recording a visit.

Each link carries a signed token naming one real email. A click link also signs the address
it goes on to, so the link cannot be turned into a way to send people anywhere else.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import datetime
from urllib.parse import quote
from uuid import UUID

from connect.modules.outreach.application.hot import HotLeads
from connect.modules.outreach.application.ports import AgentStore, EventStore, Secrets, SendStore
from connect.modules.outreach.domain.alerts import same_link
from connect.modules.outreach.domain.tracking import Event, looks_automatic, safe_target
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

OPEN_PURPOSE = "track-open"
CLICK_PURPOSE = "track-click"
OPEN_PATH = "/api/v1/outreach/t/o"
CLICK_PATH = "/api/v1/outreach/t/c"


def _digest(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()[:32]


def open_url(secrets: Secrets, api_public_url: str, *, tenant_id: UUID, send_id: UUID) -> str:
    message = f"{tenant_id.hex}.{send_id.hex}"
    token = f"{message}.{secrets.sign(OPEN_PURPOSE, message)}"
    return f"{api_public_url.rstrip('/')}{OPEN_PATH}/{token}"


def click_url(
    secrets: Secrets, api_public_url: str, *, tenant_id: UUID, send_id: UUID, target: str
) -> str:
    message = f"{tenant_id.hex}.{send_id.hex}.{_digest(target)}"
    token = f"{message}.{secrets.sign(CLICK_PURPOSE, message)}"
    return f"{api_public_url.rstrip('/')}{CLICK_PATH}/{token}?u={quote(target, safe='')}"


def _ids(parts: list[str]) -> tuple[UUID, UUID] | None:
    try:
        return UUID(hex=parts[0]), UUID(hex=parts[1])
    except ValueError:
        return None


def parse_open(secrets: Secrets, token: str) -> tuple[UUID, UUID] | None:
    """The organization and email an open link names, or None if we did not make it."""
    parts = token.removesuffix(".gif").split(".")
    if len(parts) != 3 or not secrets.verify(OPEN_PURPOSE, ".".join(parts[:2]), parts[2]):
        return None
    return _ids(parts)


def parse_click(secrets: Secrets, token: str, target: str) -> tuple[UUID, UUID] | None:
    """As `parse_open`, and the address must be the one that was signed."""
    parts = token.split(".")
    if len(parts) != 4 or not secrets.verify(CLICK_PURPOSE, ".".join(parts[:3]), parts[3]):
        return None
    if parts[2] != _digest(target):
        return None
    return _ids(parts)


class TrackingDesk:
    def __init__(
        self,
        *,
        sends: SendStore,
        events: EventStore,
        agents: AgentStore | None = None,
        hot: HotLeads | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._sends = sends
        self._events = events
        self._agents = agents
        self._hot = hot
        self._clock = clock or utcnow

    async def record(
        self, tenant_id: UUID, send_id: UUID, *, kind: str, url: str, user_agent: str
    ) -> bool:
        """Save a visit. False when the email is not one of ours or did not go out. A visit
        to a test email is kept and marked, so the whole loop can be tried before going live."""
        send = await self._sends.get(tenant_id, send_id)
        if send is None or send.lead_id is None or send.status != "sent":
            return False
        now = self._clock()
        automatic = looks_automatic(
            user_agent=user_agent, sent_at=send.finished_at or send.created_at, now=now
        )
        await self._events.add(
            Event(
                id=new_id(),
                tenant_id=tenant_id,
                send_id=send_id,
                lead_id=send.lead_id,
                kind="click" if kind == "click" else "open",
                url=url[:500],
                likely_scanner=automatic,
                created_at=now,
                is_test=send.is_test,
            )
        )
        if kind == "click" and not automatic and not send.is_test:
            await self._booking_click(tenant_id, send.lead_id, url)
        return True

    async def _booking_click(self, tenant_id: UUID, lead_id: UUID, url: str) -> None:
        """A person who clicks the booking link is ready to talk."""
        if self._agents is None or self._hot is None:
            return
        agent = await self._agents.get(tenant_id)
        if agent is None or "booking_click" not in agent.settings.hot_on:
            return
        if same_link(url, agent.settings.booking_url):
            await self._hot.raise_hot(
                tenant_id, lead_id, reason="booking_click", said="", reply_id=None
            )


def checked_target(url: str) -> str | None:
    return safe_target(url)
