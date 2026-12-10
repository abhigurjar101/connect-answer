"""Connections → Logins: each website switched on or off per client, the client's own login
in the secret store (never returned, logged or kept in the database), what "off" does to
the robots, and the sign-in test that signs in and stops. In memory; synthetic data only;
no website is reached."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from connect.integrations.dme.logins import PortalLogin, SecretStorePortalLogins, SignInTry
from connect.integrations.ports import NotConnected
from connect.modules.intake.application.browser_agents import AgentResult, BrowserAgentDesk
from connect.modules.intake.application.browser_sns import BrowserSameOrSimilar
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.logins import (
    NEEDS_ROBOT,
    NO_AGENTS,
    NO_BONAFIDE,
    ONLY_ADMIN,
    LoginsDesk,
    SiteSwitches,
)
from connect.modules.intake.application.process_agents import DeskProcessAgents
from connect.modules.intake.domain.browser_agents import TEMPLATE_BY_KEY, AgentVersion, step_json
from connect.modules.intake.domain.connections import (
    SIGN_IN_WORDS,
    Connections,
    SignInOutcome,
    Site,
    check_login,
    clean_totp_secret,
    mask_username,
    settled,
    sign_in_outcome,
    site_on,
)
from connect.modules.intake.domain.process import agent_gate
from connect.modules.intake.infrastructure.simulators import SimulatedSameOrSimilar
from connect.modules.intake.tests.browser_agent_fakes import (
    MemoryAgents,
    MemoryFiles,
    StubRunner,
    desks_of,
)
from connect.modules.intake.tests.fakes import TENANT, USER
from connect.platform.audit import AuditRecord
from connect.platform.common.errors import ConflictError, PermissionDeniedError, ValidationError
from connect.platform.secrets.store import MemorySecretStore

NOW = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
PASSWORD = "Fixture-Pass-9921"
KEY = "JBSWY3DPEHPK3PXPJBSWY3DP"
OWNER = Actor(USER, administrator=True)
MEMBER = Actor(UUID("00000000-0000-0000-0000-0000000000b7"), administrator=False)


@dataclass
class MemoryConnections:
    rows: dict[UUID, Connections] = field(default_factory=dict[UUID, Connections])

    async def connections(self, tenant_id: UUID) -> Connections:
        return self.rows.get(tenant_id, Connections(tenant_id=tenant_id))

    async def save_connections(self, connections: Connections) -> None:
        self.rows[connections.tenant_id] = connections


@dataclass
class MemoryAudit:
    records: list[AuditRecord] = field(default_factory=list[AuditRecord])

    async def record(self, entry: AuditRecord) -> None:
        self.records.append(entry)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def recorded_body(template: str = "mycgs_same_or_similar") -> dict[str, Any]:
    draft = TEMPLATE_BY_KEY[template].draft
    return {
        "name": draft.name,
        "system": draft.system,
        "purpose": draft.purpose,
        "allowed_hosts": ["127.0.0.1"],
        "start_url": "http://127.0.0.1:9/",
        "page_map": dict(draft.page_map),
        "sign_in": [step_json(s) for s in draft.sign_in],
        "steps": [step_json(s) for s in draft.steps],
        "row_steps": [step_json(s) for s in draft.row_steps],
        "inputs": list(draft.inputs),
        "description": "Recorded on the fake.",
        "placeholder": False,
    }


@dataclass
class World:
    secrets: MemorySecretStore
    logins: SecretStorePortalLogins
    connections: MemoryConnections
    agents: MemoryAgents
    runner: StubRunner
    audit: MemoryAudit
    clock: Clock
    switches: SiteSwitches
    agent_desk: BrowserAgentDesk
    desk: LoginsDesk
    bonafide_tries: list[PortalLogin]


def _world(
    *,
    runner: StubRunner | None = None,
    with_runner: bool = True,
    bonafide: SignInTry | None = None,
) -> World:
    secrets = MemorySecretStore()
    logins = SecretStorePortalLogins(secrets)
    connections = MemoryConnections()
    agents = MemoryAgents()
    stub = runner or StubRunner()
    audit = MemoryAudit()
    clock = Clock()
    switches = SiteSwitches(connections, logins=logins, agents=agents)
    agent_desk = BrowserAgentDesk(
        agents,
        logins=logins,
        runner=stub if with_runner else None,
        files=MemoryFiles(),
        sites=switches,
        now=clock,
    )
    tries: list[PortalLogin] = []

    def try_bonafide(login: PortalLogin) -> SignInTry:
        tries.append(login)
        assert bonafide is not None
        return bonafide

    async def names(ids: Sequence[UUID]) -> Mapping[UUID, str]:
        return {USER: "Pat Owner"}

    desk = LoginsDesk(
        connections,
        logins=logins,
        switches=switches,
        agents=agent_desk,
        bonafide=try_bonafide if bonafide is not None else None,
        names=names,
        audit=audit,
        now=clock,
    )
    return World(
        secrets, logins, connections, agents, stub, audit, clock, switches, agent_desk, desk, tries
    )


async def _approved(world: World, template: str = "mycgs_same_or_similar") -> AgentVersion:
    desk = world.agent_desk
    made = await desk.create(TENANT, by=USER, body=recorded_body(template))
    done = await desk.approve(TENANT, made.id, by=USER, administrator=True)
    return await desk.switch(TENANT, done.agent_id, True, administrator=True)


# ---- the domain -------------------------------------------------------------------------------


def test_a_username_is_masked_and_a_login_is_checked() -> None:
    assert mask_username("  maria.lopez ") == "ma\N{BULLET}\N{BULLET}\N{BULLET}"
    assert mask_username("") == ""
    assert check_login(" worker ", PASSWORD, "jbsw y3dp-ehpk 3pxp") == (
        "worker",
        PASSWORD,
        "JBSWY3DPEHPK3PXP",
    )
    assert check_login("worker", PASSWORD) == ("worker", PASSWORD, "")
    for username, password, key, words in (
        ("", PASSWORD, "", "username"),
        ("x" * 201, PASSWORD, "", "username"),
        ("worker", "   ", "", "password"),
        ("worker", "p" * 201, "", "password"),
        ("worker", PASSWORD, "not base32 at all!", "setup key"),
        ("worker", PASSWORD, "JBSWY3DP", "setup key"),
    ):
        with pytest.raises(ValidationError, match=words):
            check_login(username, password, key)
    with pytest.raises(ValidationError) as refused:
        clean_totp_secret("1111111111111111")
    assert "1111" not in str(refused.value)


def test_a_switch_never_chosen_is_on_only_where_the_client_had_it_working() -> None:
    old = Connections(tenant_id=TENANT)
    assert site_on(old, "mycgs", had=True) and not site_on(old, "mycgs", had=False)
    decided = settled(old, {"bonafide": True, "mycgs": False, "noridian": True})
    assert (decided.bonafide_on, decided.mycgs_on, decided.noridian_on) == (True, False, True)
    assert decided.parachute_on is False  # Parachute keeps its own switch
    chosen = settled(Connections(tenant_id=TENANT, mycgs_on=False), {"mycgs": True})
    assert chosen.mycgs_on is False  # a choice once made stays


@pytest.mark.parametrize(
    ("facts", "outcome"),
    [
        ({"done": True}, "signed_in"),
        ({"failure": "failed", "failed_kind": "goto"}, "no_load"),
        ({"failure": "not_connected", "failed_kind": "wait_for"}, "wrong_login"),
        ({"failure": "not_connected", "failed_kind": "totp", "code_done": False}, "wrong_login"),
        (
            {"failure": "not_connected", "failed_kind": "wait_for", "code_done": True},
            "code_refused",
        ),
        (
            {"failure": "not_connected", "problem": "The sign-in code secret for X is not valid."},
            "code_refused",
        ),
        ({"failure": "failed", "failed_kind": "click"}, "unknown"),
    ],
)
def test_a_sign_in_test_has_five_plain_outcomes(
    facts: dict[str, Any], outcome: SignInOutcome
) -> None:
    found = sign_in_outcome(
        done=facts.get("done", False),
        failure=facts.get("failure", ""),
        failed_kind=facts.get("failed_kind", ""),
        code_done=facts.get("code_done", False),
        problem=facts.get("problem", ""),
    )
    assert found == outcome
    assert SIGN_IN_WORDS[found]


# ---- switching and logins -----------------------------------------------------------------


async def test_a_new_client_starts_with_every_website_off_and_nothing_asks_for_a_login() -> None:
    world = _world()
    view = await world.desk.view(TENANT, OWNER)
    assert [row.site for row in view.sites] == ["parachute", "bonafide", "mycgs", "noridian"]
    assert not any(row.on for row in view.sites)
    assert all(row.test_blocked.startswith("Switch ") for row in view.sites)
    assert all(row.off_words and row.use for row in view.sites)
    assert view.can_change and not (await world.desk.view(TENANT, MEMBER)).can_change


async def test_an_existing_client_keeps_on_what_it_already_had_working() -> None:
    world = _world()
    world.logins.put(TENANT, "bonafide", PortalLogin("worker", PASSWORD))
    await _approved(world, "noridian_same_or_similar")
    decided = await world.switches.settle(TENANT)
    assert (decided.bonafide_on, decided.mycgs_on, decided.noridian_on) == (True, False, True)
    assert world.connections.rows[TENANT].bonafide_on is True  # kept from now on
    world.logins.remove(TENANT, "bonafide")
    assert (await world.switches.settle(TENANT)).bonafide_on is True


async def test_an_owner_switches_enters_replaces_and_removes_a_login_kept_only_in_the_store() -> (
    None
):
    world = _world()
    await world.desk.switch(TENANT, OWNER, "mycgs", True, permission_confirmed=True)
    view = await world.desk.put_login(
        TENANT, OWNER, "mycgs", username="maria.lopez", password=PASSWORD, totp_secret=KEY
    )
    row = next(r for r in view.sites if r.site == "mycgs")
    assert row.on and row.login_kept and row.sign_in_code
    assert row.username_masked == "ma\N{BULLET}\N{BULLET}\N{BULLET}"
    assert row.login_changed_at == NOW and row.login_changed_by == "Pat Owner"
    kept = json.loads(world.secrets.values[f"tenants/{TENANT}/intake/mycgs/login"])
    assert kept == {"username": "maria.lopez", "password": PASSWORD, "totp_secret": KEY}
    # The password and the key are nowhere but the secret store.
    for shown in (repr(view), repr(world.connections.rows), repr(world.audit.records)):
        assert PASSWORD not in shown and KEY not in shown and "maria.lopez" not in shown
    assert [r.action for r in world.audit.records] == ["intake.logins.switch", "intake.logins.put"]
    assert dict(world.audit.records[-1].detail) == {"site": "mycgs", "sign_in_code": True}

    replaced = await world.desk.put_login(
        TENANT, OWNER, "mycgs", username="other", password="Another-Fixture-1"
    )
    assert not next(r for r in replaced.sites if r.site == "mycgs").sign_in_code
    removed = await world.desk.remove_login(TENANT, OWNER, "mycgs")
    assert not next(r for r in removed.sites if r.site == "mycgs").login_kept
    assert f"tenants/{TENANT}/intake/mycgs/login" not in world.secrets.values
    assert world.audit.records[-1].action == "intake.logins.remove"


async def test_a_login_for_a_website_that_is_off_is_refused() -> None:
    world = _world()
    with pytest.raises(ConflictError, match="Switch Bonafide on first"):
        await world.desk.put_login(TENANT, OWNER, "bonafide", username="w", password=PASSWORD)
    assert world.secrets.values == {}


async def test_only_an_owner_or_admin_changes_logins() -> None:
    world = _world()
    for change in (
        world.desk.switch(TENANT, MEMBER, "mycgs", True, permission_confirmed=True),
        world.desk.put_login(TENANT, MEMBER, "mycgs", username="w", password=PASSWORD),
        world.desk.remove_login(TENANT, MEMBER, "mycgs"),
        world.desk.test_sign_in(TENANT, MEMBER, "mycgs"),
    ):
        with pytest.raises(PermissionDeniedError, match=ONLY_ADMIN):
            await change
    assert world.secrets.values == {} and world.audit.records == []


# ---- what "off" does --------------------------------------------------------------------------


async def test_a_forbidding_website_runs_by_itself_only_with_confirmed_written_permission() -> None:
    world = _world()
    world.logins.put(TENANT, "mycgs", PortalLogin("worker", PASSWORD))
    agent = await _approved(world)
    agents = DeskProcessAgents(desks_of(world.agent_desk))
    # No written permission confirmed: the block waits for a person even at Automatic.
    assert not await world.switches.permission_confirmed(TENANT, "mycgs")
    standing = await agents.standing(TENANT, agent.agent_id)
    assert standing.forbidden == "myCGS's terms forbid robots without written permission"
    assert agent_gate("automatic", standing).gate == "ask"
    # The client confirms the written permission in Connections, Logins: the usual levels.
    await world.desk.switch(TENANT, OWNER, "mycgs", True, permission_confirmed=True)
    assert await world.switches.permission_confirmed(TENANT, "mycgs")
    standing = await agents.standing(TENANT, agent.agent_id)
    assert standing.forbidden == ""
    assert agent_gate("automatic", standing).gate == "run"
    assert agent_gate("suggest", standing).gate == "ask"
    # Another website's permission says nothing about this one.
    assert not await world.switches.permission_confirmed(TENANT, "noridian")
    assert not await world.switches.permission_confirmed(TENANT, "bonafide")


async def test_a_robot_for_a_website_that_is_off_never_runs_from_an_order() -> None:
    world = _world()
    world.logins.put(TENANT, "mycgs", PortalLogin("worker", PASSWORD))
    agent = await _approved(world)
    await world.desk.switch(TENANT, OWNER, "mycgs", False)
    run, _outputs, result = await world.agent_desk.run(
        agent, TENANT, base_url=agent.start_url, tasks=[{}], trigger="case_step"
    )
    assert result.failure == "not_connected"
    assert run.problem == "myCGS is switched off in Connections."
    assert world.runner.asked == []
    # A process block falls to a person with the same reason.
    block = await DeskProcessAgents(desks_of(world.agent_desk)).run(
        TENANT, agent.agent_id, case_id=TENANT, inputs={}
    )
    assert block.outcome == "failed" and "switched off" in block.problem
    # Same or Similar goes to a person, even where a stand-in could answer.
    sns = BrowserSameOrSimilar(desks_of(world.agent_desk), fallback=SimulatedSameOrSimilar())
    with pytest.raises(NotConnected, match="myCGS is switched off in Connections"):
        await sns.lookup_for(
            tenant_id=TENANT,
            case_id=None,
            medicare=True,
            state="OH",
            first_name="Quill",
            last_name="Testerly",
            payer_id="MCR01",
            member_id="1EG4TE5MK72",
            birth_date="1961-04-09",
            hcpcs=["E0601"],
        )
    assert world.runner.asked == []
    # A person's explicit test run in the studio still runs.
    await world.agent_desk.test_run(
        TENANT,
        agent.id,
        url=agent.start_url,
        values={name: "x" for name in agent.inputs},
        by=USER,
    )
    assert len(world.runner.asked) == 1
    # Switched back on, an order's step runs it.
    await world.desk.switch(TENANT, OWNER, "mycgs", True, permission_confirmed=True)
    await world.agent_desk.run(
        agent, TENANT, base_url=agent.start_url, tasks=[{}], trigger="case_step"
    )
    assert len(world.runner.asked) == 2


async def test_the_browser_agents_list_says_when_a_website_is_off() -> None:
    world = _world()
    await _approved(world)
    world.connections.rows[TENANT] = Connections(tenant_id=TENANT, mycgs_on=False)
    (summary,) = await world.agent_desk.list(TENANT)
    assert summary.site_on is False


# ---- the sign-in test -------------------------------------------------------------------------


async def _ready(world: World, site: Site = "mycgs") -> None:
    await world.desk.switch(TENANT, OWNER, site, True, permission_confirmed=True)
    await world.desk.put_login(
        TENANT,
        OWNER,
        site,
        username="worker",
        password=PASSWORD,
        totp_secret=KEY,
    )


def _row(view: Any, site: str) -> Any:
    return next(r for r in view.sites if r.site == site)


async def test_the_sign_in_test_is_disabled_with_a_reason() -> None:
    world = _world()
    await world.desk.switch(TENANT, OWNER, "mycgs", True, permission_confirmed=True)
    assert _row(await world.desk.view(TENANT, OWNER), "mycgs").test_blocked == (
        "Enter the login first."
    )
    await _ready(world)
    assert _row(await world.desk.view(TENANT, OWNER), "mycgs").test_blocked == NEEDS_ROBOT
    with pytest.raises(ConflictError, match="approved first"):
        await world.desk.test_sign_in(TENANT, OWNER, "mycgs")
    no_worker = _world(with_runner=False)
    await _ready(no_worker)
    assert _row(await no_worker.desk.view(TENANT, OWNER), "mycgs").test_blocked == NO_AGENTS
    await _ready(no_worker, "bonafide")
    assert _row(await no_worker.desk.view(TENANT, OWNER), "bonafide").test_blocked == NO_BONAFIDE


@pytest.mark.parametrize(
    ("result", "outcome"),
    [
        (AgentResult("done"), "signed_in"),
        (AgentResult("failed", "failed", failed_step="open sign-in"), "no_load"),
        (AgentResult("failed", "not_connected", failed_step="check signed in"), "wrong_login"),
        (
            AgentResult(
                "failed",
                "not_connected",
                failed_step="check signed in",
                steps_done=("sign_in: open sign-in", "sign_in: type sign-in code"),
            ),
            "code_refused",
        ),
        (AgentResult("failed", "failed", failed_step="sign in", problem="changed"), "unknown"),
    ],
)
async def test_the_sign_in_test_runs_only_the_sign_in_and_says_what_it_found(
    result: AgentResult, outcome: SignInOutcome
) -> None:
    world = _world(runner=StubRunner(result))
    await _approved(world)
    await _ready(world)
    view = await world.desk.test_sign_in(TENANT, OWNER, "mycgs")
    (asked,) = world.runner.asked
    agent, base, tasks = asked
    # Nothing after the sign-in: no task, no row, no inputs.
    assert tasks == [] and agent.steps == () and agent.row_steps == () and agent.sign_in
    assert base == "http://127.0.0.1:9/"
    test = _row(view, "mycgs").test
    assert (test.outcome, test.words, test.at, test.by) == (
        outcome,
        SIGN_IN_WORDS[outcome],
        NOW,
        "Pat Owner",
    )
    run = world.agents.runs[-1][0]
    assert run.trigger == "login_test" and test.run_id == run.id
    record = world.audit.records[-1]
    assert record.action == "intake.logins.test"
    assert dict(record.detail) == {"site": "mycgs", "outcome": outcome}
    assert PASSWORD not in repr(world.audit.records) and KEY not in repr(view)


async def test_the_sign_in_test_runs_once_a_minute_for_each_website() -> None:
    world = _world()
    await _approved(world)
    await _ready(world)
    await world.desk.test_sign_in(TENANT, OWNER, "mycgs")
    world.clock.now = NOW + timedelta(seconds=30)
    with pytest.raises(ConflictError, match="less than a minute ago"):
        await world.desk.test_sign_in(TENANT, OWNER, "mycgs")
    world.clock.now = NOW + timedelta(seconds=61)
    await world.desk.test_sign_in(TENANT, OWNER, "mycgs")
    assert len(world.runner.asked) == 2


async def test_bonafide_is_tested_with_its_own_sign_in() -> None:
    world = _world(bonafide=SignInTry(False, failure="not_connected", failed_kind="wait_for"))
    await _ready(world, "bonafide")
    view = await world.desk.test_sign_in(TENANT, OWNER, "bonafide")
    test = _row(view, "bonafide").test
    assert test.outcome == "wrong_login" and test.run_id is None
    assert [login.username for login in world.bonafide_tries] == ["worker"]
    assert world.runner.asked == []


async def test_each_website_warns_of_its_rules_and_switching_on_needs_a_confirm() -> None:
    from connect.modules.intake.domain.connections import PERMISSION_NEEDED, SITE_RULES
    from connect.modules.intake.infrastructure.connections_repository import logs_json, logs_of

    world = _world()
    view = await world.desk.view(TENANT, OWNER)
    warnings = {row.site: row.rules_warning for row in view.sites}
    assert warnings == SITE_RULES
    assert warnings["mycgs"].startswith("myCGS's rules forbid bots and shared logins.")
    assert "one person per login" in warnings["noridian"]
    assert "Bonafide integration" in warnings["parachute"]
    assert "WellSky contract" in warnings["bonafide"]
    with pytest.raises(ConflictError, match="written permission"):
        await world.desk.switch(TENANT, OWNER, "noridian", True)
    assert world.audit.records == []
    assert PERMISSION_NEEDED.startswith("Confirm")
    view = await world.desk.switch(TENANT, OWNER, "noridian", True, permission_confirmed=True)
    row = next(r for r in view.sites if r.site == "noridian")
    assert row.on and row.permission_confirmed_at == NOW
    assert row.permission_confirmed_by == "Pat Owner"
    assert dict(world.audit.records[-1].detail) == {
        "site": "noridian",
        "on": True,
        "permission_confirmed": True,
    }
    # Switching off needs no confirm and keeps who confirmed.
    off = await world.desk.switch(TENANT, OWNER, "noridian", False)
    assert next(r for r in off.sites if r.site == "noridian").permission_confirmed_at == NOW
    # The site log keeps the confirm, and nothing secret.
    logs = world.connections.rows[TENANT].site_logs
    assert logs_of(logs_json(logs))["noridian"].permission_confirmed_by == USER
