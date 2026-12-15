"""The board's saved views over HTTP, kept in memory: list, save, rename, share, delete,
bringing browser views in, and the permission each route asks for. All data is invented."""

from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.intake.api.dependencies import ClientIntake, get_client_intake
from connect.modules.intake.application.board_views import BoardViews
from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.tests.fakes import NOW, TENANT, USER, World
from connect.modules.intake.tests.test_board_views import MemoryViews
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings

# The caller holds every permission: these tests are about the routes, not the catalog.
pytestmark = pytest.mark.usefixtures("every_permission")


BASE = f"/api/v1/tenants/{TENANT}/intake/board/views"
OTHER = UUID("55555555-5555-4555-8555-555555555555")


def _client(store: MemoryViews, me: UUID = USER) -> TestClient:
    world = World()
    app = create_app(Settings(env="local", anthropic_api_key=""))
    principal = Principal(
        user_id=me, email="member@example.test", kind="client", tenant_ids=frozenset({TENANT})
    )
    client = ClientIntake(
        tenant_id=TENANT,
        actor=Actor(me, administrator=False),
        desk=IntakeDesk(world.store, world.engine, files=world.files, now=lambda: world.clock),
        paid=True,
        pages=PageTools(world.store, world.engine, world.outside),
        messages=world.messages,
        views=BoardViews(store, now=lambda: NOW),
    )
    app.dependency_overrides[get_principal] = lambda: principal
    app.dependency_overrides[get_client_intake] = lambda: client
    return TestClient(app)


def test_save_list_rename_share_and_delete_a_view() -> None:
    store = MemoryViews()
    http = _client(store)
    made = http.post(
        BASE,
        json={
            "name": " New orders mine ",
            "filters": {"patient": "new", "status": ["qualification"], "q": "Testa"},
        },
    )
    assert made.status_code == 200, made.text
    view = made.json()
    assert view["name"] == "New orders mine" and view["mine"] is True and view["shared"] is False
    assert view["filters"] == {"patient": "new", "status": ["qualification"]}

    listed = http.get(BASE).json()
    assert [v["name"] for v in listed["views"]] == ["New orders mine"]
    assert listed["max_views"] == 30 and listed["max_name"] == 60

    shared = http.patch(f"{BASE}/{view['id']}", json={"shared": True, "name": "Team new"})
    assert shared.status_code == 200, shared.text
    assert (shared.json()["shared"], shared.json()["name"]) == (True, "Team new")

    assert http.post(BASE, json={"name": "team NEW"}).status_code == 400
    assert http.post(BASE, json={"name": "Bad", "filters": {"nope": "x"}}).status_code == 400

    gone = http.delete(f"{BASE}/{view['id']}")
    assert gone.status_code == 200, gone.text
    assert gone.json()["views"] == []


def test_others_see_a_shared_view_but_cannot_change_it() -> None:
    store = MemoryViews()
    owner = _client(store, OTHER)
    shared = owner.post(BASE, json={"name": "Team view", "shared": True}).json()
    private = owner.post(BASE, json={"name": "Private"}).json()

    me = _client(store)
    seen = me.get(BASE).json()["views"]
    assert [(v["name"], v["mine"]) for v in seen] == [("Team view", False)]
    assert me.patch(f"{BASE}/{shared['id']}", json={"name": "Mine now"}).status_code == 403
    assert me.delete(f"{BASE}/{shared['id']}").status_code == 403
    assert me.delete(f"{BASE}/{private['id']}").status_code == 404
    assert len(store.kept) == 2


def test_browser_views_are_brought_in() -> None:
    store = MemoryViews()
    http = _client(store)
    http.post(BASE, json={"name": "Kept"})
    done = http.post(
        f"{BASE}/import",
        json={
            "views": [
                {"name": "Kept", "filters": {}},
                {"name": "From the browser", "filters": {"assignee": "me", "tag": ["urgent"]}},
            ]
        },
    )
    assert done.status_code == 200, done.text
    assert [(v["name"], v["filters"]) for v in done.json()["views"]] == [
        ("From the browser", {"assignee": "me", "tag": ["urgent"]}),
        ("Kept", {}),
    ]
    assert {view.name for view in store.kept.values()} == {"Kept", "From the browser"}


def test_each_view_route_asks_for_the_intake_orders_permission() -> None:
    app = create_app(Settings(env="local", anthropic_api_key=""))
    paths = app.openapi()["paths"]
    prefix = "/api/v1/tenants/{tenant_id}/intake/board/views"
    wanted = {
        ("get", ""),
        ("post", ""),
        ("patch", "/{view_id}"),
        ("delete", "/{view_id}"),
        ("post", "/import"),
    }
    for method, path in wanted:
        declared = paths[prefix + path][method]["x-required-permission"]
        assert declared == {"code": "intake.orders", "level": "read"}, (method, path)
