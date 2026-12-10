"""Intake's connections and an order's stock over HTTP.

- `/tenants/{id}/intake/connections`: the fax route (Microsoft 365 mailbox, eFax, Faxage)
  and Parachute. Looking needs Intake's settings read permission; saving needs its write
  permission and the organization to pay for the employee.
- `/tenants/{id}/intake/connections/logins`: the websites a client signs in to (Parachute,
  Bonafide, myCGS, Noridian): each switched on or off, the client's own login for each
  (kept in the secret store, never returned), and a sign-in test. Looking needs Intake's
  settings read permission; changing needs its write permission, payment, and an owner or
  an admin of the client.
- `/tenants/{id}/intake/cases/{case_id}/stock`: what is held for the order's lines.
  Looking needs inventory's own read permission (`inventory.see`); "Hold stock now" needs
  inventory's change permission (`inventory.change`) and payment. Stock is inventory's.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.intake.api.dependencies import (
    ClientIntake,
    IntakeRuntime,
    get_client_intake,
    get_intake_runtime,
    get_paid_intake,
    intake_store,
)
from connect.modules.intake.api.permissions import CHANGE_SETTINGS, SEE_SETTINGS
from connect.modules.intake.application.browser_agents import (
    AgentRunner,
    BrowserAgentDesk,
    RunFiles,
)
from connect.modules.intake.application.connections import ConnectionsDesk, ConnectionsView
from connect.modules.intake.application.logins import (
    BonafideSignIn,
    LoginsDesk,
    LoginStore,
    LoginsView,
    Names,
    SiteSwitches,
)
from connect.modules.intake.application.parachute import NO_AGENT, PURPOSE, SYSTEM
from connect.modules.intake.application.stock import StockDesk, StockView
from connect.modules.intake.domain.connections import (
    FAX_ROUTE_LABEL,
    FAX_ROUTES,
    fax_route_of,
    site_of,
)
from connect.modules.intake.infrastructure.browser_agent_repository import SqlBrowserAgents
from connect.modules.intake.infrastructure.connections_repository import SqlConnections
from connect.platform.auth.dependencies import get_request_settings
from connect.platform.auth.permissions import needs
from connect.platform.common.errors import ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import INVENTORY_CHANGE, INVENTORY_SEE, Level

router = APIRouter(prefix="/tenants/{tenant_id}/intake", tags=["intake-connections"])

SEE_STOCK = needs(INVENTORY_SEE, Level.READ)
CHANGE_STOCK = needs(INVENTORY_CHANGE, Level.WRITE)


@dataclass(frozen=True, slots=True)
class ConnectionsRuntime:
    """What the host gives these routes: whether a client's vendor account is kept (never
    the account), whether vendor routes are switched on, and what Parachute still needs."""

    accounts: Callable[[UUID, str], bool]
    vendors_enabled: bool
    parachute_missing: Callable[[UUID], Sequence[str]]
    logins: LoginStore | None = None
    """The clients' portal logins in the secret store. None: logins cannot be kept here."""
    runner: AgentRunner | None = None
    """The browser worker, for the sign-in test. None: browser agents are off here."""
    files: RunFiles | None = None
    bonafide: BonafideSignIn | None = None
    """Bonafide's own sign-in. None: Bonafide is not switched on for this environment."""
    names: Callable[[AsyncSession], Names] | None = None


def _runtime(request: Request) -> ConnectionsRuntime:
    found = getattr(request.app.state, "intake_connections", None)
    if not isinstance(found, ConnectionsRuntime):
        raise ServiceUnavailableError("Intake's connections are not set up here")
    return found


@dataclass(frozen=True, slots=True)
class Desks:
    client: ClientIntake
    connections: ConnectionsDesk
    stock: StockDesk
    session: AsyncSession


async def get_desks(
    client: Annotated[ClientIntake, Depends(get_client_intake)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[ConnectionsRuntime, Depends(_runtime)],
    intake: Annotated[IntakeRuntime, Depends(get_intake_runtime)],
) -> AsyncIterator[Desks]:
    async with get_databases(settings).tenant(client.tenant_id) as session:
        try:
            store = intake_store(session, intake)
            yield Desks(
                client,
                ConnectionsDesk(
                    SqlConnections(session),
                    store,
                    accounts=lambda tenant, route: runtime.accounts(tenant, route),
                    vendors_enabled=runtime.vendors_enabled,
                    parachute_missing=runtime.parachute_missing,
                    audit=SqlAuditLog(session),
                ),
                StockDesk(
                    store,
                    intake.stock(session) if intake.stock is not None else None,
                    intake.catalogue(session) if intake.catalogue is not None else None,
                ),
                session,
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Desk = Annotated[Desks, Depends(get_desks)]


async def _agent_missing(desks: Desks) -> list[str]:
    agents = BrowserAgentDesk(SqlBrowserAgents(desks.session), logins=None, runner=None, files=None)
    found = await agents.runnable_for(desks.client.tenant_id, PURPOSE, SYSTEM)
    return [] if found is not None else [NO_AGENT]


# ---- connections ---------------------------------------------------------------------------


class FaxRouteModel(BaseModel):
    key: str
    label: str
    account_kept: bool
    """For a vendor: whether its account is kept in the secret store. Never the account."""


class ConnectionsResponse(BaseModel):
    fax_route: str
    fax_routes: list[FaxRouteModel]
    fax_started_at: datetime | None = None
    vendors_enabled: bool
    """False: vendor routes are switched off for this environment."""
    fax_gateway: str
    """The fax service ending in Settings; it must be empty to choose a vendor."""
    parachute_on: bool
    parachute_missing: list[str]
    last_pull_at: datetime | None = None
    last_pull_taken: int = 0
    last_pull_waiting: int = 0
    last_problem: str = ""

    @classmethod
    def of(cls, view: ConnectionsView) -> ConnectionsResponse:
        c = view.connections
        return cls(
            fax_route=c.fax_route,
            fax_routes=[
                FaxRouteModel(key=r, label=FAX_ROUTE_LABEL[r], account_kept=view.accounts[r])
                for r in FAX_ROUTES
            ],
            fax_started_at=c.fax_started_at,
            vendors_enabled=view.vendors_enabled,
            fax_gateway=view.fax_gateway,
            parachute_on=c.parachute_on,
            parachute_missing=list(view.parachute_missing),
            last_pull_at=c.last_pull_at,
            last_pull_taken=c.last_pull_taken,
            last_pull_waiting=c.last_pull_waiting,
            last_problem=c.last_problem,
        )


class ConnectionsBody(BaseModel):
    fax_route: str = Field(max_length=20)
    parachute_on: bool | None = None
    """Parachute's switch, as on Connections → Logins. Left out: kept as it is."""


@router.get("/connections", **SEE_SETTINGS)
async def get_intake_connections(desks: Desk) -> ConnectionsResponse:
    """The fax route and Parachute, and what each still needs."""
    view = await desks.connections.view(
        desks.client.tenant_id, agent_missing=await _agent_missing(desks)
    )
    return ConnectionsResponse.of(view)


@router.put("/connections", **CHANGE_SETTINGS)
async def save_intake_connections(
    body: ConnectionsBody,
    desks: Desk,
    _paid: Annotated[ClientIntake, Depends(get_paid_intake)],
) -> ConnectionsResponse:
    view = await desks.connections.save(
        desks.client.tenant_id,
        by=desks.client.actor.user_id,
        fax_route=fax_route_of(body.fax_route),
        parachute_on=body.parachute_on,
        agent_missing=await _agent_missing(desks),
    )
    return ConnectionsResponse.of(view)


# ---- logins: the websites a client signs in to -------------------------------------------


@dataclass(frozen=True, slots=True)
class LoginsDesks:
    client: ClientIntake
    logins: LoginsDesk


async def get_logins_desk(
    client: Annotated[ClientIntake, Depends(get_client_intake)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[ConnectionsRuntime, Depends(_runtime)],
) -> AsyncIterator[LoginsDesks]:
    if runtime.logins is None:
        raise ServiceUnavailableError("Logins cannot be kept here")
    async with get_databases(settings).tenant(client.tenant_id) as session:
        try:
            connections = SqlConnections(session)
            agents = SqlBrowserAgents(session)
            switches = SiteSwitches(connections, logins=runtime.logins, agents=agents)
            yield LoginsDesks(
                client,
                LoginsDesk(
                    connections,
                    logins=runtime.logins,
                    switches=switches,
                    agents=BrowserAgentDesk(
                        agents,
                        logins=runtime.logins,
                        runner=runtime.runner,
                        files=runtime.files,
                        sites=switches,
                    ),
                    bonafide=runtime.bonafide,
                    names=runtime.names(session) if runtime.names is not None else None,
                    audit=SqlAuditLog(session),
                ),
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Logins = Annotated[LoginsDesks, Depends(get_logins_desk)]


class SignInTestModel(BaseModel):
    outcome: str
    words: str
    at: datetime | None = None
    by: str = ""
    run_id: UUID | None = None
    """The browser agent run, whose pictures are under the browser agents' runs."""
    pictures: int = 0


class SiteLoginModel(BaseModel):
    key: str
    label: str
    use: str
    """What Intake uses the website for, in one sentence."""
    off_words: str
    """What switching it off means."""
    on: bool
    login_kept: bool
    username_masked: str
    """The first two characters of the username, then dots. Never the password."""
    sign_in_code: bool
    """Whether an authenticator setup key is kept. Never the key."""
    login_changed_at: datetime | None = None
    login_changed_by: str = ""
    last_test: SignInTestModel | None = None
    test_blocked: str = ""
    """Why "Test sign-in" cannot run now. Empty: it can."""
    rules_warning: str = ""
    """Why the website's own rules stand in the way of a robot, in plain words. Empty:
    none known. Switching it on then needs `permission_confirmed`."""
    permission_confirmed_at: datetime | None = None
    permission_confirmed_by: str = ""
    """Who last confirmed a written permission (or a contract) on switching it on."""


class LoginsResponse(BaseModel):
    sites: list[SiteLoginModel]
    can_change: bool
    """False: only an owner or an admin can change logins."""

    @classmethod
    def of(cls, view: LoginsView) -> LoginsResponse:
        return cls(
            sites=[
                SiteLoginModel(
                    key=row.site,
                    label=row.label,
                    use=row.use,
                    off_words=row.off_words,
                    on=row.on,
                    login_kept=row.login_kept,
                    username_masked=row.username_masked,
                    sign_in_code=row.sign_in_code,
                    login_changed_at=row.login_changed_at,
                    login_changed_by=row.login_changed_by,
                    last_test=(
                        SignInTestModel(
                            outcome=row.test.outcome,
                            words=row.test.words,
                            at=row.test.at,
                            by=row.test.by,
                            run_id=row.test.run_id,
                            pictures=row.test.pictures,
                        )
                        if row.test is not None
                        else None
                    ),
                    test_blocked=row.test_blocked,
                    rules_warning=row.rules_warning,
                    permission_confirmed_at=row.permission_confirmed_at,
                    permission_confirmed_by=row.permission_confirmed_by,
                )
                for row in view.sites
            ],
            can_change=view.can_change,
        )


class SiteSwitchBody(BaseModel):
    on: bool
    permission_confirmed: bool = False
    """The person confirmed "I have written permission (or a contract) that allows this."
    Needed to switch on a website with a rules warning."""


class LoginBody(BaseModel):
    """Checked by `domain/connections.py` (`check_login`), not here: a refused value is
    never echoed back in a validation error."""

    username: str
    password: str = Field(repr=False)
    totp_secret: str = Field(default="", repr=False)
    """The authenticator setup key the website shows; empty when it asks for no code."""


@router.get("/connections/logins", **SEE_SETTINGS)
async def get_intake_logins(desks: Logins) -> LoginsResponse:
    """Each website, switched on or off, whether its login is kept (the username masked,
    never the password), and its last sign-in test."""
    client = desks.client
    return LoginsResponse.of(await desks.logins.view(client.tenant_id, client.actor))


@router.put("/connections/logins/{site}/switch", **CHANGE_SETTINGS)
async def switch_intake_site(
    site: str,
    body: SiteSwitchBody,
    desks: Logins,
    _paid: Annotated[ClientIntake, Depends(get_paid_intake)],
) -> LoginsResponse:
    """Switch a website on or off. Only an owner or an admin. A website with a rules
    warning is switched on only with `permission_confirmed`."""
    client = desks.client
    view = await desks.logins.switch(
        client.tenant_id,
        client.actor,
        site_of(site),
        body.on,
        permission_confirmed=body.permission_confirmed,
    )
    return LoginsResponse.of(view)


@router.put("/connections/logins/{site}", **CHANGE_SETTINGS)
async def put_intake_login(
    site: str,
    body: LoginBody,
    desks: Logins,
    _paid: Annotated[ClientIntake, Depends(get_paid_intake)],
) -> LoginsResponse:
    """Keep the website's login in the secret store. Only an owner or an admin. The
    answer never holds the password or the key."""
    client = desks.client
    view = await desks.logins.put_login(
        client.tenant_id,
        client.actor,
        site_of(site),
        username=body.username,
        password=body.password,
        totp_secret=body.totp_secret,
    )
    return LoginsResponse.of(view)


@router.delete("/connections/logins/{site}", **CHANGE_SETTINGS)
async def remove_intake_login(
    site: str,
    desks: Logins,
    _paid: Annotated[ClientIntake, Depends(get_paid_intake)],
) -> LoginsResponse:
    """Forget the website's login. Only an owner or an admin."""
    client = desks.client
    view = await desks.logins.remove_login(client.tenant_id, client.actor, site_of(site))
    return LoginsResponse.of(view)


@router.post("/connections/logins/{site}/test", **CHANGE_SETTINGS)
async def test_intake_login(
    site: str,
    desks: Logins,
    _paid: Annotated[ClientIntake, Depends(get_paid_intake)],
) -> LoginsResponse:
    """Sign in to the website with the kept login and stop; nothing on the website
    changes. Only an owner or an admin, once a minute for each website."""
    client = desks.client
    view = await desks.logins.test_sign_in(client.tenant_id, client.actor, site_of(site))
    return LoginsResponse.of(view)


# ---- an order's stock ----------------------------------------------------------------------


class HeldStockModel(BaseModel):
    item: str
    quantity: int
    status: str
    location: str
    lot: str
    serial: str


class StockLineModel(BaseModel):
    hcpcs: str
    units: int
    state: str
    state_label: str
    item: str
    held: list[HeldStockModel]


class StockResponse(BaseModel):
    connected: bool
    status: str
    waiting: bool
    lines: list[StockLineModel]

    @classmethod
    def of(cls, view: StockView) -> StockResponse:
        return cls(
            connected=view.connected,
            status=view.status,
            waiting=view.waiting,
            lines=[
                StockLineModel(
                    hcpcs=line.hcpcs,
                    units=line.units,
                    state=line.state,
                    state_label=line.state_label,
                    item=line.item,
                    held=[
                        HeldStockModel(
                            item=h.item,
                            quantity=h.quantity,
                            status=h.status,
                            location=h.location,
                            lot=h.lot,
                            serial=h.serial,
                        )
                        for h in line.held
                    ],
                )
                for line in view.lines
            ],
        )


@router.get("/cases/{case_id}/stock", **SEE_STOCK)
async def get_intake_case_stock(case_id: UUID, desks: Desk) -> StockResponse:
    """What is held for each order line, through its catalogue item."""
    return StockResponse.of(await desks.stock.view(desks.client.tenant_id, case_id))


@router.post("/cases/{case_id}/stock/hold", **CHANGE_STOCK)
async def hold_intake_case_stock(
    case_id: UUID,
    desks: Desk,
    _paid: Annotated[ClientIntake, Depends(get_paid_intake)],
) -> StockResponse:
    """Hold what is not held yet, now."""
    return StockResponse.of(await desks.stock.hold_now(desks.client.tenant_id, case_id))
