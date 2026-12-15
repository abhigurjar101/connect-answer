"""Saving the Settings tab keeps the settings saved on their own screens. All data is
invented."""

import pytest
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.intake.api.dependencies import (
    ClientIntake,
    get_client_intake,
    get_paid_intake,
)
from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.domain.inbox import InboxQueue
from connect.modules.intake.tests.fakes import TENANT, USER, World
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings

# The caller holds every permission: these tests are about the routes, not the catalog.
pytestmark = pytest.mark.usefixtures("every_permission")


BASE = f"/api/v1/tenants/{TENANT}/intake"


def _client() -> tuple[TestClient, World]:
    world = World()
    app = create_app(Settings(env="local", anthropic_api_key=""))
    principal = Principal(
        user_id=USER, email="member@example.test", kind="client", tenant_ids=frozenset({TENANT})
    )
    client = ClientIntake(
        tenant_id=TENANT,
        actor=Actor(USER, administrator=True),
        desk=IntakeDesk(world.store, world.engine, files=world.files, now=lambda: world.clock),
        paid=True,
        pages=PageTools(world.store, world.engine, world.outside),
        messages=world.messages,
    )
    app.dependency_overrides[get_principal] = lambda: principal
    app.dependency_overrides[get_client_intake] = lambda: client
    app.dependency_overrides[get_paid_intake] = lambda: client
    return TestClient(app), world


def test_saving_the_settings_tab_keeps_queues_copy_days_and_filing() -> None:
    http, world = _client()
    queues = (InboxQueue("records_request", "Chart requests", USER),)
    filing = (("prescription", "Orders/Rx"),)
    world.set_settings(inbox_queues=queues, copy_days=30, filing=filing)

    shown = http.get(BASE)
    assert shown.status_code == 200, shown.text
    form = shown.json()["settings"]
    saved = http.put(f"{BASE}/settings", json=form)
    assert saved.status_code == 200, saved.text

    kept = world.store.agents[TENANT].settings
    assert kept.inbox_queues == queues
    assert kept.copy_days == 30
    assert kept.filing == filing


def test_a_save_without_the_compliance_due_days_keeps_the_saved_value() -> None:
    http, world = _client()
    world.set_settings(compliance_due_days=21)

    form = http.get(BASE).json()["settings"]
    assert form["compliance_due_days"] == 21  # shown on the form as saved
    del form["compliance_due_days"]  # an older screen that does not send it
    assert http.put(f"{BASE}/settings", json=form).status_code == 200
    assert world.store.agents[TENANT].settings.compliance_due_days == 21

    form["compliance_due_days"] = 10  # a screen that sends it changes it
    assert http.put(f"{BASE}/settings", json=form).status_code == 200
    assert world.store.agents[TENANT].settings.compliance_due_days == 10
