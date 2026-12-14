# pyright: reportPrivateUsage=false
"""Workflows against PostgreSQL: t_0030 makes the workflow tables with their keys; over HTTP
an order's status moves run through the order workflow, which a member reads, freezes and
unfreezes but never moves there; an administrator adds a timed move and the timer moves an
order through orders, once; and Intake's case stages are mirrored, a failure to mirror never
stopping Intake. All names and numbers are invented."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from test_intake_db import _fax, _hire
from test_outreach_send_db import TENANT, _tenants

from connect.composition.intake.wiring import intake_store
from connect.composition.workflows.wiring import INTAKE_CASE, workflow_service
from connect.hosts.api.app import create_app
from connect.modules.intake.tests.fakes import World
from connect.modules.workflows.domain.workflows import Actor
from connect.platform.persistence import migrations
from connect.platform.persistence.engine import dispose_engine
from testsupport import (
    DatabaseUrls,
    TenantDatabases,
    drop_database,
    recreate_database,
    with_database,
)

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 11, 26, tzinfo=UTC)
OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")

_NAMES = (
    "SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:table)"
    " UNION SELECT indexname FROM pg_indexes WHERE tablename = :bare"
)


@pytest.mark.migration
def test_t_0030_makes_the_workflow_tables(database_urls: DatabaseUrls) -> None:
    name = f"{database_urls.prefix}_wf_t0030"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade("tenant", url, "t_0030")
        engine = create_engine(url, poolclass=pool.NullPool)
        with engine.connect() as connection:
            names = set(
                connection.execute(
                    text(_NAMES),
                    {"table": "public.workflows_definitions", "bare": "workflows_definitions"},
                ).scalars()
            )
            assert {
                "workflows_definitions_pkey",
                "workflows_definitions_version_unique",
                "workflows_definitions_current_idx",
                "workflows_definitions_state",
            } <= names
            instances = set(
                connection.execute(
                    text(_NAMES),
                    {"table": "public.workflows_instances", "bare": "workflows_instances"},
                ).scalars()
            )
            assert {"workflows_instances_record_unique", "workflows_instances_stage_idx"} <= (
                instances
            )
            # No key points into another module's tables.
            keys = connection.execute(
                text(
                    "SELECT confrelid::regclass::text FROM pg_constraint WHERE contype = 'f'"
                    " AND conrelid::regclass::text LIKE 'workflows_%'"
                )
            ).scalars()
            assert set(keys) == {"workflows_definitions", "workflows_instances"}
            assert (
                connection.execute(text("SELECT count(*) FROM workflows_definitions")).scalar_one()
                == 0
            )
        definition = (
            "INSERT INTO workflows_definitions (id, tenant_id, owner, record_type, name, version,"
            " state, stages, moves, origin, created_at, updated_at, approved_at, source)"
            " VALUES (gen_random_uuid(), :tenant, 'orders', 'order', 'Order status', :version,"
            " 'approved', '[]', '[]', 'system', now(), now(), now(), 'default')"
        )
        with engine.begin() as connection:
            connection.execute(text(definition), {"tenant": TENANT, "version": 1})
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(text(definition), {"tenant": TENANT, "version": 2})
        engine.dispose()
    finally:
        drop_database(database_urls.server, name)


class Rig:
    def __init__(self, client: TestClient) -> None:
        self.client = client

    def headers(self, who: UUID) -> dict[str, str]:
        return {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(who),
            "x-connect-dev-email": f"{who.hex[:12]}@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }

    def call(self, who: UUID, method: str, path: str, body: Any = None) -> Any:
        return self.client.request(
            method, f"/api/v1/tenants/{TENANT}{path}", json=body, headers=self.headers(who)
        )

    def order(self) -> dict[str, Any]:
        person = {"first_name": "Testa", "last_name": "Sampleton", "dob": "1950-01-02"}
        contact = self.call(MEMBER, "POST", "/contacts", person)
        assert contact.status_code == 200, contact.text
        body = {"contact_id": contact.json()["contact"]["id"], "items": [{"code": "E0601"}]}
        added = self.call(MEMBER, "POST", "/orders", body)
        assert added.status_code == 200, added.text
        return added.json()


@pytest.fixture
def rig(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> Iterator[Rig]:
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                " updated_at, organization_type, lifecycle_status)"
                " VALUES (:id, 'Example', 'example', false, :now, :now, 'business', 'active')"
            ),
            {"id": TENANT, "now": NOW},
        )
    tenant_dbs.provision(TENANT)
    tenant_dbs.set_role(TENANT, OWNER, "owner")
    tenant_dbs.set_role(TENANT, MEMBER, "member")
    dispose_engine()
    app = create_app(database_urls.settings(auth_dev_bypass=True))
    try:
        yield Rig(TestClient(app))
    finally:
        dispose_engine()


@pytest.mark.isolation
def test_order_moves_run_through_the_workflow_which_a_member_freezes(rig: Rig) -> None:
    order = rig.order()
    status = f"/orders/{order['id']}/status"
    held = rig.call(MEMBER, "POST", status, {"to": "on_hold", "reason": "Waiting"})
    assert held.status_code == 200, held.text
    assert set(held.json()) == {"order", "checks"}
    found = rig.call(
        MEMBER, "GET", f"/workflows/instances/by-record?record_type=order&record_id={order['id']}"
    )
    assert found.status_code == 200, found.text
    instance = found.json()
    assert (instance["stage"], instance["source"]) == ("on_hold", "owner")
    path = f"/workflows/instances/{instance['id']}"
    assert rig.call(MEMBER, "POST", f"{path}/move", {"to": "open"}).status_code == 409
    frozen = rig.call(MEMBER, "POST", f"{path}/freeze", {"reason": "Audit"})
    assert frozen.status_code == 200 and frozen.json()["frozen"] is True
    refused = rig.call(MEMBER, "POST", status, {"to": "open"})
    assert refused.status_code == 409 and "frozen" in refused.text
    assert rig.call(MEMBER, "POST", f"{path}/unfreeze", {"reason": "Clear"}).status_code == 200
    assert rig.call(MEMBER, "POST", status, {"to": "open"}).status_code == 200
    lines = rig.call(MEMBER, "GET", f"{path}/history").json()["lines"]
    assert [(line["action"], line["to_stage"]) for line in lines] == [
        ("started", "open"),
        ("moved", "on_hold"),
        ("frozen", "on_hold"),
        ("unfrozen", "on_hold"),
        ("moved", "open"),
    ]
    history = rig.call(MEMBER, "GET", f"/orders/{order['id']}/history").json()["moves"]
    assert [(m["from_status"], m["to_status"]) for m in history] == [
        (None, "open"),
        ("open", "on_hold"),
        ("on_hold", "open"),
    ]
    listed = rig.call(MEMBER, "GET", "/workflows/definitions").json()
    assert {d["record_type"] for d in listed["definitions"]} == {"order", INTAKE_CASE}
    # Members do not write workflows.
    assert (
        rig.call(MEMBER, "POST", "/workflows/definitions", {"record_type": "order"}).status_code
        == 403
    )


@pytest.mark.isolation
async def test_a_timer_moves_an_order_through_orders_once(
    rig: Rig, tenant_dbs: TenantDatabases
) -> None:
    current = rig.call(OWNER, "GET", "/workflows/definitions/current?record_type=order").json()
    moves = [
        dict(m, after_amount=1, after_unit="hours")
        if (m["from_stage"], m["to_stage"]) == ("open", "on_hold")
        else m
        for m in current["moves"]
    ]
    draft = rig.call(
        OWNER,
        "POST",
        "/workflows/definitions",
        {"record_type": "order", "stages": current["stages"], "moves": moves},
    )
    assert draft.status_code == 200, draft.text
    approved = rig.call(OWNER, "POST", f"/workflows/definitions/{draft.json()['id']}/approve", {})
    assert approved.status_code == 200, approved.text
    order = rig.order()
    async with tenant_dbs.session(TENANT) as session:
        assert (await workflow_service(session).run_timers(TENANT)).moved == 0
        await session.execute(
            text(
                "UPDATE workflows_instances SET entered_at = entered_at - interval '2 hours'"
                " WHERE record_id = :id"
            ),
            {"id": order["id"]},
        )
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        run = await workflow_service(session).run_timers(TENANT)
        assert (run.moved, run.refused) == (1, 0)
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        assert (await workflow_service(session).run_timers(TENANT)).moved == 0
    moved = rig.call(MEMBER, "GET", f"/orders/{order['id']}").json()
    assert moved["status"] == "on_hold"
    history = rig.call(MEMBER, "GET", f"/orders/{order['id']}/history").json()["moves"]
    assert (history[-1]["by_module"], history[-1]["reason"]) == (
        "workflows",
        "after 1 hour in Open",
    )
    found = rig.call(
        MEMBER, "GET", f"/workflows/instances/by-record?record_type=order&record_id={order['id']}"
    ).json()
    lines = rig.call(MEMBER, "GET", f"/workflows/instances/{found['id']}/history").json()["lines"]
    assert (lines[-1]["origin"], lines[-1]["to_stage"]) == ("timer", "on_hold")


@pytest.mark.isolation
async def test_intake_case_stages_are_mirrored_and_a_failure_never_stops_intake(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        case = await _fax(engine, TENANT)
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        service = workflow_service(session)
        instance = await service.instance_of(TENANT, INTAKE_CASE, case.id)
        assert instance.stage == case.stage
        lines = await service.moves(TENANT, instance.id)
        assert lines[0].action == "started" and lines[0].by_employee == "intake"
        assert len(lines) > 1 and all(line.origin == "employee" for line in lines)
        assert [line.to_stage for line in lines][-1] == case.stage
        await service.freeze(TENANT, Actor.person(OWNER), instance.id, reason="Hold")
        await session.commit()
    other = "review" if case.stage != "review" else "schedule"
    async with tenant_dbs.session(TENANT) as session:
        # The mirror refuses (frozen) and logs it; Intake's own save goes on.
        await intake_store(session).save_case(replace(case, stage=other))
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        saved = await intake_store(session).get_case(TENANT, case.id)
        assert saved is not None and saved.stage == other
        kept = await workflow_service(session).instance_of(TENANT, INTAKE_CASE, case.id)
        assert kept.stage == case.stage and kept.frozen
