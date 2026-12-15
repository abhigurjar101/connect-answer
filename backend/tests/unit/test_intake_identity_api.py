"""Full patient identity on the work list and the board (W6, decided 30 November 2026),
over HTTP with the intake desk in memory: the full name and date of birth only for a
person allowed to see them, initials for everyone else and on the live view, and one audit
entry per list shown in full, with no patient value in it. Since 1 December 2026 (P29) the
permission `intake.patient_identity` alone decides who is allowed. All data is invented."""

import asyncio
import json
from dataclasses import replace
from typing import cast
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from connect.hosts.api.app import create_app
from connect.modules.intake.api import dependencies
from connect.modules.intake.api.dependencies import (
    ClientIntake,
    GrantedIdentity,
    get_client_intake,
    get_paid_intake,
)
from connect.modules.intake.application.board import OrderBoard
from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.identity import (
    REPEAT_SECONDS,
    SHOWN_ACTION,
    IdentityGrants,
    ListIdentity,
    PatientIdentity,
    forget_written,
    patients_counted,
    us_date,
)
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.platform.audit import AuditRecord
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings
from connect.platform.security.catalog import (
    INTAKE_ORDERS,
    INTAKE_PATIENT_IDENTITY,
    ROLE_DEFAULTS,
    Level,
)

# The caller holds every permission: these tests are about the routes, not the catalog.
pytestmark = pytest.mark.usefixtures("every_permission")

BASE = f"/api/v1/tenants/{TENANT}/intake"
FIRST_PAGE = CPAP_FAX.split("\f")[0]
OTHER = UUID("55555555-5555-4555-8555-555555555555")
PATIENT_WORDS = ("Testa", "Sampleton", "Rowan", "Exampleton", "1957", "1960")


class Grants:
    def __init__(self, allowed: bool) -> None:
        self.allowed_to = allowed
        self.asked: list[UUID] = []

    async def allowed(self, user_id: UUID) -> bool:
        self.asked.append(user_id)
        return self.allowed_to


class Audit:
    def __init__(self) -> None:
        self.entries: list[AuditRecord] = []

    async def record(self, entry: AuditRecord) -> None:
        self.entries.append(entry)


@pytest.fixture(autouse=True)
def _fresh_audit_memory() -> None:
    forget_written()


def _client(
    allowed: bool | None, grants: IdentityGrants | None = None
) -> tuple[TestClient, World, Audit]:
    """`allowed` None: no identity check wired at all, as in older hosts. `grants`, when
    given, is the gate used instead of a fixed answer."""
    world = World()
    audit = Audit()
    app = create_app(Settings(env="local", anthropic_api_key=""))
    principal = Principal(
        user_id=USER, email="member@example.test", kind="client", tenant_ids=frozenset({TENANT})
    )
    client = ClientIntake(
        tenant_id=TENANT,
        actor=Actor(USER, administrator=False),
        desk=IntakeDesk(world.store, world.engine, files=world.files, now=lambda: world.clock),
        paid=True,
        pages=PageTools(world.store, world.engine, world.outside),
        messages=world.messages,
        board=OrderBoard(world.store, world.engine, now=lambda: world.clock),
        identity=(
            ListIdentity(grants, audit, TENANT)
            if grants is not None
            else None
            if allowed is None
            else ListIdentity(Grants(allowed), audit, TENANT)
        ),
    )
    app.dependency_overrides[get_principal] = lambda: principal
    app.dependency_overrides[get_client_intake] = lambda: client
    app.dependency_overrides[get_paid_intake] = lambda: client
    return TestClient(app), world, audit


def _two(world: World) -> tuple[UUID, UUID]:
    testa = asyncio.run(world.one(FIRST_PAGE))
    rowan = asyncio.run(
        world.one(
            FIRST_PAGE.replace("Testa Sampleton", "Rowan Exampleton").replace(
                "03/04/1957", "05/06/1960"
            )
        )
    )
    asyncio.run(world.store.save_case(replace(world.case(rowan), assigned_to=OTHER)))
    return testa.id, rowan.id


def _cards(body: dict[str, object]) -> dict[str, dict[str, object]]:
    columns = body["columns"]
    assert isinstance(columns, list)
    return {
        card["id"]: card
        for column in columns  # pyright: ignore[reportUnknownVariableType]
        for card in column["cases"]  # pyright: ignore[reportUnknownVariableType]
    }


def _no_patient_words(entry: AuditRecord) -> None:
    written = json.dumps([entry.action, entry.target_type, entry.target_id, dict(entry.detail)])
    for word in PATIENT_WORDS:
        assert word not in written, word


def test_the_work_list_shows_full_identity_to_a_person_allowed_and_audits_it_once() -> None:
    http, world, audit = _client(allowed=True)
    testa, rowan = _two(world)

    day = world.clock.date().isoformat()
    answer = http.get(f"{BASE}/work", params={"received_from": day})
    assert answer.status_code == 200, answer.text
    rows = {row["card"]["id"]: row for row in answer.json()["rows"]}
    assert rows[str(testa)]["patient_name"] == "Testa Sampleton"
    assert rows[str(testa)]["patient_dob"] == "03/04/1957"
    assert rows[str(rowan)]["patient_name"] == "Rowan Exampleton"
    assert rows[str(rowan)]["patient_dob"] == "05/06/1960"
    assert rows[str(testa)]["card"]["patient"] == "T.S."  # initials stay on the card

    [entry] = audit.entries  # one entry for the list, not one per patient
    assert entry.action == SHOWN_ACTION == "intake.list.identity_shown"
    assert entry.actor_kind == "user" and entry.actor_id == USER
    assert entry.target_type == "intake_list" and entry.target_id == "work list"
    assert entry.detail == {
        "tenant": str(TENANT),
        "list": "work list",
        "patients": 2,
        "filters": "received_from",
    }
    _no_patient_words(entry)

    http.get(f"{BASE}/work")
    assert len(audit.entries) == 2  # one more request, one more entry


def test_the_work_list_and_board_keep_initials_for_a_person_not_allowed() -> None:
    for allowed in (False, None):
        http, world, audit = _client(allowed=allowed)
        _two(world)
        work = http.get(f"{BASE}/work")
        assert work.status_code == 200, work.text  # not refused: initials only
        for row in work.json()["rows"]:
            assert row["patient_name"] == "" and row["patient_dob"] == ""
            assert row["card"]["patient"] in ("T.S.", "R.E.")
        board = http.get(f"{BASE}/board")
        assert board.status_code == 200, board.text
        for card in _cards(board.json()).values():
            assert card["patient_name"] == "" and card["patient_dob"] == ""
        for text in (work.text, board.text):
            assert "Sampleton" not in text and "03/04/1957" not in text
        assert audit.entries == []


def test_the_board_shows_full_identity_and_the_search_stays_out_of_the_audit() -> None:
    http, world, audit = _client(allowed=True)
    testa, rowan = _two(world)

    board = http.get(f"{BASE}/board")
    assert board.status_code == 200, board.text
    cards = _cards(board.json())
    assert cards[str(testa)]["patient_name"] == "Testa Sampleton"
    assert cards[str(testa)]["patient_dob"] == "03/04/1957"
    assert cards[str(testa)]["patient"] == "T.S."
    [first] = audit.entries
    assert first.target_id == "board" and first.detail["patients"] == 2
    assert first.detail["filters"] == ""

    # The search still works on the server by name and by date of birth.
    by_name = http.get(f"{BASE}/board", params={"q": "Exampleton", "assignee": "anyone"})
    assert set(_cards(by_name.json())) == {str(rowan)}
    by_dob = http.get(f"{BASE}/board", params={"q": "03/04/1957"})
    assert set(_cards(by_dob.json())) == {str(testa)}
    assert len(audit.entries) == 3
    assert audit.entries[1].detail["filters"] == "assignee,search"
    assert audit.entries[1].detail["patients"] == 1
    for entry in audit.entries:
        _no_patient_words(entry)

    # A list with no patient shown in full writes nothing.
    nothing = http.get(f"{BASE}/board", params={"q": "Nobody Atall"})
    assert _cards(nothing.json()) == {}
    assert len(audit.entries) == 3


def test_the_live_view_stays_initials_for_a_person_allowed() -> None:
    http, world, audit = _client(allowed=True)
    _two(world)
    live = http.get(f"{BASE}/live")
    assert live.status_code == 200, live.text
    assert "Sampleton" not in live.text and "Exampleton" not in live.text
    assert "03/04/1957" not in live.text
    assert audit.entries == []


def test_dates_and_counts() -> None:
    assert us_date("1957-03-04") == "03/04/1957"
    assert us_date("3/4/1957") == "03/04/1957"
    assert us_date("not a date") == "not a date"
    assert us_date("") == ""
    same = PatientIdentity("Testa Sampleton", "03/04/1957")
    assert patients_counted([same, same, PatientIdentity("", ""), PatientIdentity("A B", "")]) == 2


def test_the_work_list_and_board_declare_both_permissions() -> None:
    app = create_app(Settings(env="local", anthropic_api_key=""))
    paths = app.openapi()["paths"]
    prefix = "/api/v1/tenants/{tenant_id}/intake"
    for path in ("/work", "/board"):
        assert paths[prefix + path]["get"]["x-required-permission"] == [
            {"code": "intake.orders", "level": "read"},
            {"code": "intake.patient_identity", "level": "read"},
        ], path
    # The live view keeps intake.orders alone, and never carries full names.
    assert paths[prefix + "/live"]["get"]["x-required-permission"] == {
        "code": "intake.orders",
        "level": "read",
    }


def test_an_open_list_that_refreshes_is_not_written_again_until_it_changes() -> None:
    """A work list refreshes every few seconds: the same view is written once per
    `REPEAT_SECONDS`, and any change in what it shows is written at once."""
    audit = Audit()
    now = [0.0]
    identity = ListIdentity(Grants(True), audit, TENANT, clock=lambda: now[0])

    async def show(patients: int, filters: tuple[str, ...] = ()) -> None:
        await identity.shown(USER, "work list", patients, filters)

    asyncio.run(show(2))
    now[0] = 5.0
    asyncio.run(show(2))  # the same view five seconds later
    assert len(audit.entries) == 1
    asyncio.run(show(3))  # a new patient appeared
    asyncio.run(show(3, ("payer",)))  # a filter was used
    assert len(audit.entries) == 3
    now[0] += REPEAT_SECONDS
    asyncio.run(show(3, ("payer",)))  # the same view after the window
    assert len(audit.entries) == 4
    # Another person, or another list, is written on its own.
    asyncio.run(ListIdentity(Grants(True), audit, TENANT).shown(OTHER, "work list", 3, ()))
    asyncio.run(identity.shown(USER, "board", 3, ("payer",)))
    assert len(audit.entries) == 6


def _gate(monkeypatch: pytest.MonkeyPatch, levels: dict[str, Level]) -> GrantedIdentity:
    """The real gate, with the person's effective level per code standing in for the
    organization's database (the grant rules themselves: test_intake_identity_db)."""

    async def granted(_session: object, user_id: UUID, code: str) -> Level:
        assert user_id == USER
        return levels.get(code, Level.DENY)

    monkeypatch.setattr(dependencies, "granted_level", granted)
    return GrantedIdentity(cast(AsyncSession, None))


@pytest.mark.parametrize(
    ("levels", "shown"),
    [
        # Decided 1 December 2026 (P29): intake.patient_identity alone decides.
        ({INTAKE_ORDERS: Level.WRITE}, False),  # working orders alone: initials
        ({INTAKE_ORDERS: Level.READ, INTAKE_PATIENT_IDENTITY: Level.READ}, True),
        ({INTAKE_ORDERS: Level.WRITE, INTAKE_PATIENT_IDENTITY: Level.DENY}, False),
        ({INTAKE_ORDERS: Level.WRITE, INTAKE_PATIENT_IDENTITY: Level.WRITE}, True),
    ],
)
def test_only_the_patient_identity_permission_shows_names(
    monkeypatch: pytest.MonkeyPatch, levels: dict[str, Level], shown: bool
) -> None:
    http, world, audit = _client(None, _gate(monkeypatch, levels))
    _two(world)
    work = http.get(f"{BASE}/work")
    board = http.get(f"{BASE}/board")
    assert work.status_code == 200 and board.status_code == 200
    names = {row["patient_name"] for row in work.json()["rows"]}
    names |= {card["patient_name"] for card in _cards(board.json()).values()}
    if shown:
        assert names == {"Testa Sampleton", "Rowan Exampleton"}
        assert [entry.target_id for entry in audit.entries] == ["work list", "board"]
    else:
        assert names == {""}
        for text in (work.text, board.text):
            assert "Sampleton" not in text and "03/04/1957" not in text
        assert audit.entries == []


def test_the_built_in_roles_keep_names_by_default() -> None:
    """Unchanged by P29: owner and admin write, member read, and every built-in role that
    works orders has the identity permission, so nobody loses names on upgrade."""
    assert ROLE_DEFAULTS["owner"][INTAKE_PATIENT_IDENTITY] == Level.WRITE
    assert ROLE_DEFAULTS["admin"][INTAKE_PATIENT_IDENTITY] == Level.WRITE
    assert ROLE_DEFAULTS["member"][INTAKE_PATIENT_IDENTITY] == Level.READ
    for role, grants in ROLE_DEFAULTS.items():
        if grants[INTAKE_ORDERS] >= Level.WRITE:
            assert grants[INTAKE_PATIENT_IDENTITY] >= Level.READ, role
