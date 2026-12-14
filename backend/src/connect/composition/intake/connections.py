"""What the hosts give Intake for its connections: the fax route a client chose (Microsoft
365 mailbox, eFax or Faxage) both ways, and the Parachute order feed.

Fax route (`intake_connections.fax_route`, per client, mailbox by default):
- `mailbox`: as before (the mailbox for received faxes; outgoing faxes by email to the
  client's fax service, or the simulated outbox on a developer's machine).
- `efax` / `faxage`: with the platform switch `intake_fax_vendors_enabled` on and the
  client's account in the secret store (`integrations/fax/credentials.py`), the vendor's
  adapter, used both for received faxes and for sending. Without an account: on a
  developer's machine the local simulator; elsewhere a sender that says "not connected", so
  a send becomes a "Needs you" item, and no fax is read.
- On a developer's machine with sends held, outgoing faxes never reach a vendor.

Parachute (`intake_connections.parachute_on`, off by default): the client's approved
"Parachute fax pull" browser agent, where browser agents are switched on; on a developer's
machine with them off, an empty local feed.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Mapping, Sequence
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.documents.wiring import object_store
from connect.composition.intake.browser import build_agent_runner, portal_logins, site_switches
from connect.integrations.dme.bonafide import BonafideBrowser
from connect.integrations.dme.logins import SecretStoreLogins
from connect.integrations.fax.credentials import SecretStoreFaxAccounts
from connect.integrations.fax.efax import EfaxFax
from connect.integrations.fax.faxage import FaxageFax
from connect.integrations.fax.simulator import SimulatedFaxVendor
from connect.integrations.ports import Attachment, FaxInbox, FaxSender, NotConnected
from connect.modules.identity.infrastructure.people import SqlPeopleDirectory
from connect.modules.intake.api.connection_routes import ConnectionsRuntime
from connect.modules.intake.application.browser_agents import BrowserAgentDesk
from connect.modules.intake.application.logins import BonafideSignIn, Names
from connect.modules.intake.application.parachute import BrowserParachuteFeed
from connect.modules.intake.application.ports import IncomingOrder, OrderBatch, OrderFeed
from connect.modules.intake.domain.connections import FAX_ROUTE_LABEL, Connections, FaxRoute
from connect.modules.intake.infrastructure.browser_agent_repository import SqlBrowserAgents
from connect.modules.intake.infrastructure.connections_repository import SqlConnections
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import build_secret_store, get_databases


class NoFaxAccount:
    """A sender for a client whose chosen vendor has no account here: every send is "not
    connected", which the engine turns into a "Needs you" item."""

    def __init__(self, route: FaxRoute) -> None:
        self._route: FaxRoute = route

    def send(
        self,
        *,
        to_number: str,
        subject: str,
        body: str,
        idempotency_key: str,
        attachment: Attachment | None = None,
    ) -> str:
        raise NotConnected(
            f"{FAX_ROUTE_LABEL[self._route]} is chosen for faxes, but no "
            f"{FAX_ROUTE_LABEL[self._route]} account is kept for this client yet."
        )


class FaxVendors:
    """Builds a client's fax vendor adapter from its route and its account."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._accounts: SecretStoreFaxAccounts | None = None

    def _store(self) -> SecretStoreFaxAccounts:
        if self._accounts is None:
            self._accounts = SecretStoreFaxAccounts(build_secret_store(self._settings))
        return self._accounts

    @property
    def enabled(self) -> bool:
        return self._settings.intake_fax_vendors_enabled or self._settings.env == "local"

    def has_account(self, tenant_id: UUID, route: FaxRoute) -> bool:
        if route == "mailbox":
            return False
        return self._store().has(tenant_id, route)

    def adapter(
        self, tenant_id: UUID, route: FaxRoute
    ) -> EfaxFax | FaxageFax | SimulatedFaxVendor | None:
        """The vendor adapter, the local simulator, or None (no account, not local)."""
        if route == "mailbox" or not self.enabled:
            return None
        local = self._settings.env == "local"
        if self._settings.intake_fax_vendors_enabled:
            if route == "efax":
                account = self._store().efax(tenant_id)
                if account is not None and account.complete and self._settings.intake_efax_base_url:
                    return EfaxFax(base_url=self._settings.intake_efax_base_url, account=account)
            else:
                found = self._store().faxage(tenant_id)
                if found is not None and found.complete:
                    return FaxageFax(account=found, base_url=self._settings.intake_faxage_base_url)
        return SimulatedFaxVendor(route) if local else None

    def sender(self, tenant_id: UUID, connections: Connections) -> FaxSender | None:
        """The outgoing fax for a client on a vendor route; None on the mailbox route (the
        environment's own outgoing fax stays)."""
        if not connections.vendor:
            return None
        if self._settings.env == "local" and self._settings.sends_held:
            return SimulatedFaxVendor(connections.fax_route)
        return self.adapter(tenant_id, connections.fax_route) or NoFaxAccount(connections.fax_route)

    def inbox(self, tenant_id: UUID, connections: Connections) -> FaxInbox | None:
        if not connections.vendor:
            return None
        return self.adapter(tenant_id, connections.fax_route)


async def fax_sender_for(
    settings: Settings, session: AsyncSession, tenant_id: UUID
) -> FaxSender | None:
    """The client's outgoing fax when it chose a vendor route, else None."""
    found = await SqlConnections(session).connections(tenant_id)
    return FaxVendors(settings).sender(tenant_id, found)


class LocalOrderFeed:
    """An empty Parachute feed for a developer's machine; a test may put orders in."""

    def __init__(self) -> None:
        self.orders: list[IncomingOrder] = []

    async def pull(self, tenant_id: UUID, *, after: str, limit: int) -> OrderBatch:
        return OrderBatch(tuple(self.orders[:limit]), after)


def build_order_feed(settings: Settings) -> OrderFeed | None:
    if not settings.intake_browser_agents_enabled:
        return LocalOrderFeed() if settings.env == "local" else None
    logins = portal_logins(settings)
    runner = build_agent_runner(settings)
    files = object_store(settings)

    @asynccontextmanager
    async def desks(tenant_id: UUID) -> AsyncGenerator[BrowserAgentDesk]:
        async with get_databases(settings).tenant(tenant_id) as session:
            try:
                yield BrowserAgentDesk(
                    SqlBrowserAgents(session),
                    logins=logins,
                    runner=runner,
                    files=files,
                    sites=site_switches(session, logins),
                )
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    return BrowserParachuteFeed(desks)


def parachute_ready(settings: Settings, tenant_id: UUID) -> Sequence[str]:
    """What is missing before Parachute can be pulled for a client, in words."""
    missing: list[str] = []
    if not settings.intake_browser_agents_enabled and settings.env != "local":
        missing.append("Browser agents are not switched on for this environment.")
    login = portal_logins(settings).login(tenant_id, "parachute")
    if login is None or not login.complete:
        missing.append("No Parachute login is kept for this client. Enter it under Logins.")
    return missing


async def order_system_on(settings: Settings, session: AsyncSession, tenant_id: UUID) -> bool:
    """Whether the client's Bonafide switch is on. Off: the engine has no order system for
    this client, so the order is entered by a person, as when none is connected."""
    return await site_switches(session, portal_logins(settings)).site_on(tenant_id, "bonafide")


def bonafide_sign_in(settings: Settings) -> BonafideSignIn | None:
    """Bonafide's own sign-in for the sign-in test, where Bonafide is switched on for this
    environment. It signs in and stops."""
    if not (settings.intake_bonafide_enabled and settings.intake_bonafide_base_url.strip()):
        return None
    store = SecretStoreLogins(build_secret_store(settings), "bonafide")
    browser = BonafideBrowser(
        base_url=settings.intake_bonafide_base_url.strip(),
        logins=store,
        step_timeout_s=settings.intake_bonafide_step_timeout_seconds,
        total_timeout_s=settings.intake_bonafide_total_timeout_seconds,
        headless=settings.intake_bonafide_headless,
    )
    return browser.try_sign_in


def people_names(session: AsyncSession) -> Names:
    """Each person's name (or email) by id, from the organization's own database."""

    async def names(user_ids: Sequence[UUID]) -> Mapping[UUID, str]:
        found = await SqlPeopleDirectory(session).describe(list(user_ids))
        return {key: (person.full_name or person.email) for key, person in found.items()}

    return names


def connections_runtime(settings: Settings) -> ConnectionsRuntime:
    vendors = FaxVendors(settings)

    def accounts(tenant_id: UUID, route: str) -> bool:
        return route in ("efax", "faxage") and vendors.has_account(
            tenant_id, "efax" if route == "efax" else "faxage"
        )

    return ConnectionsRuntime(
        accounts=accounts,
        vendors_enabled=settings.intake_fax_vendors_enabled,
        parachute_missing=lambda tenant_id: parachute_ready(settings, tenant_id),
        logins=portal_logins(settings),
        runner=build_agent_runner(settings),
        files=object_store(settings),
        bonafide=bonafide_sign_in(settings),
        names=people_names,
    )
