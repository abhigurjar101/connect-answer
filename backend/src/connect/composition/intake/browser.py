"""What the hosts give Intake's browser agents: the clients' portal logins (secret store),
the browser worker, the file store for screenshots, the model for proposals, and the Same
or Similar check that runs a client's approved agent.

Same or Similar (`build_same_similar`):
- With browser agents switched on (`intake_browser_agents_enabled`): the browser adapter.
  For each order it uses the client's approved, switched-on Same or Similar agent and the
  client's stored login for the Medicare contractor of the patient's state; with neither,
  the simulator on a developer's machine, else a "Needs you" item.
- Switched off: the simulator on a developer's machine, else nothing (as before).

Every desk built here carries the client's website switches (Connections → Logins): a
robot for a website the client switched off never runs from an order or a process block,
and Same or Similar for that contractor goes to a person.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.ai.wiring import azure_model
from connect.composition.documents.wiring import object_store
from connect.integrations.dme.logins import PortalLogin, SecretStorePortalLogins
from connect.integrations.ports import SameOrSimilarCheck
from connect.modules.intake.api.browser_agent_routes import BrowserAgentsRuntime
from connect.modules.intake.application.browser_agents import BrowserAgentDesk
from connect.modules.intake.application.browser_sns import BrowserSameOrSimilar
from connect.modules.intake.application.logins import ReadsLogins, SiteSwitches
from connect.modules.intake.application.process_agents import DeskProcessAgents
from connect.modules.intake.infrastructure.browser_agent_repository import SqlBrowserAgents
from connect.modules.intake.infrastructure.browser_agent_runner import BrowserAgentRunner
from connect.modules.intake.infrastructure.connections_repository import SqlConnections
from connect.modules.intake.infrastructure.simulators import SimulatedSameOrSimilar
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import build_secret_store, get_databases


def build_agent_runner(settings: Settings) -> BrowserAgentRunner | None:
    """The browser worker, where agents may run: with browser agents switched on, or on a
    developer's machine (for the studio's test run against a local page)."""
    if not (settings.intake_browser_agents_enabled or settings.env == "local"):
        return None
    return BrowserAgentRunner(
        step_timeout_s=settings.intake_browser_agents_step_timeout_seconds,
        total_timeout_s=settings.intake_browser_agents_total_timeout_seconds,
        headless=settings.intake_browser_agents_headless,
    )


class LazyPortalLogins:
    """The clients' portal logins, from the secret store opened on first use (so a host
    starts even where the store is reached only later)."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._logins: SecretStorePortalLogins | None = None

    def _store(self) -> SecretStorePortalLogins:
        if self._logins is None:
            self._logins = SecretStorePortalLogins(build_secret_store(self._settings))
        return self._logins

    def login(self, tenant_id: UUID, portal: str) -> PortalLogin | None:
        return self._store().login(tenant_id, portal)

    def put(self, tenant_id: UUID, portal: str, login: PortalLogin) -> None:
        self._store().put(tenant_id, portal, login)

    def remove(self, tenant_id: UUID, portal: str) -> None:
        self._store().remove(tenant_id, portal)


def portal_logins(settings: Settings) -> LazyPortalLogins:
    return LazyPortalLogins(settings)


def site_switches(session: AsyncSession, logins: ReadsLogins | None) -> SiteSwitches:
    """The client's website switches (Connections → Logins) on its session: a robot for a
    website switched off never runs from an order."""
    return SiteSwitches(SqlConnections(session), logins=logins, agents=SqlBrowserAgents(session))


def browser_agents_runtime(settings: Settings) -> BrowserAgentsRuntime:
    return BrowserAgentsRuntime(
        logins=portal_logins(settings),
        runner=build_agent_runner(settings),
        files=object_store(settings),
        # Agent definitions hold no patient data; the model stays inside our own Azure.
        model=azure_model(settings, employee="intake", feature="browser_agents"),
    )


def build_same_similar(settings: Settings) -> SameOrSimilarCheck | None:
    local = settings.env == "local"
    fallback: SameOrSimilarCheck | None = SimulatedSameOrSimilar() if local else None
    if not settings.intake_browser_agents_enabled:
        return fallback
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

    return BrowserSameOrSimilar(desks, fallback=fallback)


def build_process_agents(settings: Settings) -> DeskProcessAgents | None:
    """A process block's browser agent: the client's approved, switched-on version with
    its own login. Switched off: None, so a block waits for a person to do it by hand."""
    if not settings.intake_browser_agents_enabled:
        return None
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

    return DeskProcessAgents(desks)
