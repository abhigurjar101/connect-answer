"""Connections → Logins: the websites a client signs in to, each switched on or off, the
client's own login for each, and a sign-in test (owner decision of 1 December 2026).

- A switch is off for a new client. While a website is off its robots never run from an
  order, a process block or a check (`BrowserAgentDesk.run` refuses, Same or Similar goes to
  a person, Bonafide gets no order) and nothing asks for its login.
- A login goes to the secret store only (Key Vault outside a developer's machine). It is
  never returned, logged, kept in the tenant database or put in the audit log: the view
  shows the username masked (`ma•••`) and whether a sign-in code is set up. The database
  keeps who changed which website's login and when; the audit log says the same.
- The sign-in test signs in with the kept login and stops: only the sign-in steps of the
  website's approved robot run (or Bonafide's own sign-in), never a task. At most once a
  minute for each website.
- Changing anything needs an owner or an admin of the client, besides the route's
  permission.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

import structlog

from connect.integrations.dme.logins import PortalLogin, SignInTry
from connect.modules.intake.application.browser_agents import AgentResult, BrowserAgentDesk
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.ports import ConnectionStore
from connect.modules.intake.domain.browser_agents import AgentVersion
from connect.modules.intake.domain.connections import (
    PERMISSION_NEEDED,
    SHORT_NAME,
    SIGN_IN_WORDS,
    SITE_LABEL,
    SITE_OFF,
    SITE_RULES,
    SITE_USE,
    SITES,
    Connections,
    SignInOutcome,
    Site,
    check_login,
    check_test_wait,
    login_changed,
    mask_username,
    settled,
    sign_in_outcome,
    site_choice,
    site_log,
    site_or_none,
    switched,
    undecided,
    with_sign_in_test,
)
from connect.modules.intake.domain.connections import (
    permission_confirmed as confirmed_on,
)
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import ConflictError, PermissionDeniedError
from connect.platform.common.time import utcnow

_log = structlog.get_logger()

ONLY_ADMIN = "Only an owner or admin can change logins."
NEEDS_ROBOT = "Needs the site's robot recorded and approved first."
NO_AGENTS = "Browser agents are not switched on for this environment."
NO_BONAFIDE = "Bonafide is not switched on for this environment."


class LoginStore(Protocol):
    """The clients' portal logins in the secret store (`SecretStorePortalLogins`)."""

    def login(self, tenant_id: UUID, portal: str) -> PortalLogin | None: ...

    def put(self, tenant_id: UUID, portal: str, login: PortalLogin) -> None: ...

    def remove(self, tenant_id: UUID, portal: str) -> None: ...


class ReadsLogins(Protocol):
    def login(self, tenant_id: UUID, portal: str) -> PortalLogin | None: ...


class AgentVersions(Protocol):
    async def agent_versions(
        self, tenant_id: UUID, agent_id: UUID | None = None
    ) -> list[AgentVersion]: ...


BonafideSignIn = Callable[[PortalLogin], SignInTry]
"""Bonafide's own sign-in, then stop (`BonafideBrowser.try_sign_in`). Blocking."""

Names = Callable[[Sequence[UUID]], Awaitable[Mapping[UUID, str]]]


def _kept(logins: ReadsLogins | None, tenant_id: UUID, site: Site) -> PortalLogin | None:
    if logins is None:
        return None
    try:
        found = logins.login(tenant_id, site)
    except ValueError:
        return None
    return found if found is not None and found.complete else None


class SiteSwitches:
    """Each website's switch for a client, settled: a switch never chosen (a client from
    before the switches) is on when the client already had the website working, a kept
    login or an approved robot for it, so nothing that worked stops. `SiteGate` for the
    browser agent desk."""

    def __init__(
        self,
        connections: ConnectionStore,
        *,
        logins: ReadsLogins | None,
        agents: AgentVersions | None,
    ) -> None:
        self._connections = connections
        self._logins = logins
        self._agents = agents

    async def had(self, tenant_id: UUID) -> dict[Site, bool]:
        versions = await self._agents.agent_versions(tenant_id) if self._agents else []
        approved = {v.system for v in versions if v.status == "approved"}
        return {
            site: site in approved or _kept(self._logins, tenant_id, site) is not None
            for site in SITES
        }

    async def current(self, tenant_id: UUID) -> Connections:
        """The connections with every switch decided, without saving."""
        found = await self._connections.connections(tenant_id)
        if not undecided(found):
            return found
        return settled(found, await self.had(tenant_id))

    async def settle(self, tenant_id: UUID) -> Connections:
        """As `current`, and a switch never chosen is kept as decided from now on."""
        found = await self._connections.connections(tenant_id)
        if not undecided(found):
            return found
        decided = settled(found, await self.had(tenant_id))
        await self._connections.save_connections(decided)
        _log.info(
            "intake.sites_settled",
            on=",".join(s for s in SITES if site_choice(decided, s)) or "-",
        )
        return decided

    async def site_on(self, tenant_id: UUID, system: str) -> bool:
        site = site_or_none(system)
        if site is None:
            return True
        return bool(site_choice(await self.current(tenant_id), site))

    async def permission_confirmed(self, tenant_id: UUID, system: str) -> bool:
        site = site_or_none(system)
        if site is None:
            return False
        log = site_log(await self.current(tenant_id), site)
        return log.permission_confirmed_at is not None


# ---- the view -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SignInTest:
    outcome: SignInOutcome
    words: str
    at: datetime | None
    by: str
    """The person's name, or empty when not known."""
    run_id: UUID | None
    pictures: int


@dataclass(frozen=True, slots=True)
class SiteRow:
    site: Site
    label: str
    use: str
    off_words: str
    on: bool
    login_kept: bool
    username_masked: str
    sign_in_code: bool
    login_changed_at: datetime | None
    login_changed_by: str
    test: SignInTest | None
    test_blocked: str
    """Why "Test sign-in" cannot run now, in words. Empty: it can."""
    rules_warning: str = ""
    """Why the website's own rules stand in the way of a robot. Switching it on then needs
    a confirmed written permission (or a contract)."""
    permission_confirmed_at: datetime | None = None
    permission_confirmed_by: str = ""


@dataclass(frozen=True, slots=True)
class LoginsView:
    sites: tuple[SiteRow, ...]
    can_change: bool


def _administrator(actor: Actor) -> None:
    if not actor.administrator:
        raise PermissionDeniedError(ONLY_ADMIN)


def agent_outcome(agent: AgentVersion, result: AgentResult) -> SignInOutcome:
    """A sign-in test through an agent's sign-in steps, as one of the five outcomes."""
    kinds = {step.key: step.kind for step in agent.sign_in}
    code_keys = [step.key for step in agent.sign_in if step.kind == "totp"]
    return sign_in_outcome(
        done=result.outcome == "done",
        failure=result.failure,
        failed_kind=kinds.get(result.failed_step, ""),
        code_done=any(f"sign_in: {key}" in result.steps_done for key in code_keys),
        problem=result.problem,
    )


def try_outcome(found: SignInTry) -> SignInOutcome:
    return sign_in_outcome(
        done=found.done,
        failure=found.failure,
        failed_kind=found.failed_kind,
        code_done=found.code_done,
        problem=found.problem,
    )


class LoginsDesk:
    """One client's websites: switches, logins and sign-in tests."""

    def __init__(
        self,
        connections: ConnectionStore,
        *,
        logins: LoginStore,
        switches: SiteSwitches,
        agents: BrowserAgentDesk | None = None,
        bonafide: BonafideSignIn | None = None,
        names: Names | None = None,
        audit: AuditLog | None = None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._connections = connections
        self._logins = logins
        self._switches = switches
        self._agents = agents
        self._bonafide = bonafide
        self._names = names
        self._audit = audit
        self._now = now

    # ---- looking ---------------------------------------------------------------------

    async def view(self, tenant_id: UUID, actor: Actor) -> LoginsView:
        current = await self._switches.current(tenant_id)
        logs = {site: site_log(current, site) for site in SITES}
        people = {
            who
            for log in logs.values()
            for who in (log.login_changed_by, log.test_by, log.permission_confirmed_by)
            if who is not None
        }
        names = await self._names(sorted(people, key=str)) if self._names and people else {}
        rows: list[SiteRow] = []
        for site in SITES:
            log = logs[site]
            login = _kept(self._logins, tenant_id, site)
            on = bool(site_choice(current, site))
            test = (
                SignInTest(
                    outcome=log.test_outcome,
                    words=SIGN_IN_WORDS[log.test_outcome],
                    at=log.test_at,
                    by=names.get(log.test_by, "") if log.test_by else "",
                    run_id=log.test_run_id,
                    pictures=log.test_pictures,
                )
                if log.test_outcome is not None
                else None
            )
            rows.append(
                SiteRow(
                    site=site,
                    label=SITE_LABEL[site],
                    use=SITE_USE[site],
                    off_words=SITE_OFF[site],
                    on=on,
                    login_kept=login is not None,
                    username_masked=mask_username(login.username) if login else "",
                    sign_in_code=bool(login and login.totp_secret),
                    login_changed_at=log.login_changed_at,
                    login_changed_by=(
                        names.get(log.login_changed_by, "") if log.login_changed_by else ""
                    ),
                    test=test,
                    test_blocked=await self._test_blocked(tenant_id, site, on, login),
                    rules_warning=SITE_RULES.get(site, ""),
                    permission_confirmed_at=log.permission_confirmed_at,
                    permission_confirmed_by=(
                        names.get(log.permission_confirmed_by, "")
                        if log.permission_confirmed_by
                        else ""
                    ),
                )
            )
        return LoginsView(tuple(rows), can_change=actor.administrator)

    async def _test_blocked(
        self, tenant_id: UUID, site: Site, on: bool, login: PortalLogin | None
    ) -> str:
        if not on:
            return f"Switch {SHORT_NAME[site]} on first."
        if login is None:
            return "Enter the login first."
        if site == "bonafide" and self._bonafide is not None:
            return ""
        if self._agents is None or not self._agents.runs_agents:
            return NO_BONAFIDE if site == "bonafide" else NO_AGENTS
        if await self._agents.sign_in_agent(tenant_id, site) is None:
            return NEEDS_ROBOT
        return ""

    # ---- changing --------------------------------------------------------------------

    async def switch(
        self,
        tenant_id: UUID,
        actor: Actor,
        site: Site,
        on: bool,
        *,
        permission_confirmed: bool = False,
    ) -> LoginsView:
        """Switch a website on or off. A website whose rules stand in the way of a robot
        (`SITE_RULES`) is switched on only when the person confirms a written permission
        (or a contract); who and when are kept in its site log and the audit log."""
        _administrator(actor)
        warned = on and bool(SITE_RULES.get(site))
        if warned and not permission_confirmed:
            raise ConflictError(PERMISSION_NEEDED)
        current = await self._switches.settle(tenant_id)
        now = self._now()
        changed = switched(current, site, on, by=actor.user_id, now=now)
        if warned:
            changed = confirmed_on(changed, site, by=actor.user_id, now=now)
        await self._connections.save_connections(changed)
        if warned:
            await self._record(
                actor, "intake.logins.switch", tenant_id, site, on=on, permission_confirmed=True
            )
        else:
            await self._record(actor, "intake.logins.switch", tenant_id, site, on=on)
        return await self.view(tenant_id, actor)

    async def put_login(
        self,
        tenant_id: UUID,
        actor: Actor,
        site: Site,
        *,
        username: str,
        password: str,
        totp_secret: str = "",
    ) -> LoginsView:
        """Keep the login in the secret store. Never returned and never logged."""
        _administrator(actor)
        name, word, key = check_login(username, password, totp_secret)
        current = await self._switches.settle(tenant_id)
        if not site_choice(current, site):
            raise ConflictError(f"Switch {SHORT_NAME[site]} on first.")
        self._logins.put(tenant_id, site, PortalLogin(name, word, key))
        await self._connections.save_connections(
            login_changed(current, site, by=actor.user_id, now=self._now())
        )
        await self._record(actor, "intake.logins.put", tenant_id, site, sign_in_code=bool(key))
        return await self.view(tenant_id, actor)

    async def remove_login(self, tenant_id: UUID, actor: Actor, site: Site) -> LoginsView:
        _administrator(actor)
        current = await self._switches.settle(tenant_id)
        self._logins.remove(tenant_id, site)
        await self._connections.save_connections(
            login_changed(current, site, by=actor.user_id, now=self._now())
        )
        await self._record(actor, "intake.logins.remove", tenant_id, site)
        return await self.view(tenant_id, actor)

    async def test_sign_in(self, tenant_id: UUID, actor: Actor, site: Site) -> LoginsView:
        """Sign in with the kept login and stop. Kept on the row with when and who."""
        _administrator(actor)
        current = await self._switches.settle(tenant_id)
        login = _kept(self._logins, tenant_id, site)
        blocked = await self._test_blocked(tenant_id, site, bool(site_choice(current, site)), login)
        if blocked or login is None:
            raise ConflictError(blocked or "Enter the login first.")
        now = self._now()
        check_test_wait(current, site, now)
        run_id: UUID | None = None
        pictures = 0
        if site == "bonafide" and self._bonafide is not None:
            outcome = try_outcome(await asyncio.to_thread(self._bonafide, login))
        else:
            assert self._agents is not None  # `_test_blocked` said why otherwise
            agent = await self._agents.sign_in_agent(tenant_id, site)
            if agent is None:
                raise ConflictError(NEEDS_ROBOT)
            run, result = await self._agents.sign_in_test(tenant_id, agent, by=actor.user_id)
            outcome = agent_outcome(agent, result)
            run_id, pictures = run.id, len(run.screenshots)
        await self._connections.save_connections(
            with_sign_in_test(
                current,
                site,
                outcome=outcome,
                by=actor.user_id,
                now=now,
                run_id=run_id,
                pictures=pictures,
            )
        )
        await self._record(actor, "intake.logins.test", tenant_id, site, outcome=outcome)
        _log.info("intake.login_test", site=site, outcome=outcome)
        return await self.view(tenant_id, actor)

    async def _record(
        self, actor: Actor, action: str, tenant_id: UUID, site: Site, **detail: str | bool
    ) -> None:
        """Who did what to which website. Never the login."""
        if self._audit is None:
            return
        await self._audit.record(
            AuditRecord(
                actor_kind="user",
                actor_id=actor.user_id,
                action=action,
                target_type="intake_portal_login",
                target_id=f"{tenant_id}:{site}",
                detail={"site": site, **detail},
            )
        )
