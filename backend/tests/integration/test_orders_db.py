# pyright: reportPrivateUsage=false
"""Orders against PostgreSQL: t_0025 renames Intake's orders, turns each item of the list
into a row, keeps Intake's own facts apart, starts the history and takes over the number
series; an order Intake makes is a shared order with its first history line, and one sealed
before the move still opens through Intake; a contact merge moves the orders; and over
HTTP a member adds an order, moves its status and reads its medical part, and an order of
another organization is not found. All names and numbers are invented."""

import json
from collections.abc import Iterator
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine
from test_intake_db import _fax, _hire
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.intake.wiring import intake_store
from connect.composition.orders.wiring import order_service
from connect.hosts.api.app import create_app
from connect.modules.intake.tests.fakes import World
from connect.platform.common.errors import NotFoundError
from connect.platform.persistence import migrations
from connect.platform.persistence.engine import dispose_engine
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place
from testsupport import (
    DatabaseUrls,
    TenantDatabases,
    drop_database,
    recreate_database,
    with_database,
)

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 11, 28, tzinfo=UTC)
OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")
ORDER = UUID("77777777-7777-4777-8777-777777777771")
PERSON = UUID("66666666-6666-4666-8666-666666666661")

_NAMES = (
    # PostgreSQL 18 records NOT NULL as named constraints (contype n) that keep their old names.
    "SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:table) AND contype <> 'n'"
    " UNION SELECT indexname FROM pg_indexes WHERE tablename = :bare"
)


@pytest.mark.migration
def test_t_0025_moves_the_orders_their_items_and_intakes_facts(
    database_urls: DatabaseUrls,
) -> None:
    name = f"{database_urls.prefix}_ord_t0025"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    items = [
        {"hcpcs": "E0601", "units": 1, "diagnoses": ["G47.33"], "notes": "", "modifiers": ["RR"]},
        {"hcpcs": "A7030", "units": 2, "diagnoses": [], "notes": "", "charge_cents": 1500},
    ]
    try:
        migrations.upgrade("tenant", url, "t_0024")
        engine = create_engine(url, poolclass=pool.NullPool)
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO intake_orders (id, tenant_id, patient_id, number, items, state,"
                    " new_setup, physician_name, payer_id, authorization_expires, details,"
                    " created_at) VALUES (:id, :tenant, :person, 'ORD-000007',"
                    " CAST(:items AS jsonb), 'open', true, 'Dr Example', 'P1', '2027-01-31',"
                    " CAST(:details AS jsonb), now())"
                ),
                {
                    "id": ORDER,
                    "tenant": TENANT,
                    "person": PERSON,
                    "items": json.dumps(items),
                    "details": json.dumps({"order_type": "CP", "date_needed": "2026-12-02"}),
                },
            )
            connection.execute(
                text(
                    "INSERT INTO intake_counters (tenant_id, prefix, value)"
                    " VALUES (:tenant, 'ORD', 7), (:tenant, 'IN', 3)"
                ),
                {"tenant": TENANT},
            )
            for key in ("order_type", "order_category"):
                connection.execute(
                    text(
                        "INSERT INTO reference_lists (tenant_id, owner, key, options, updated_at)"
                        " VALUES (:tenant, 'intake', :key, CAST(:options AS jsonb), now())"
                    ),
                    {"tenant": TENANT, "key": key, "options": '[["X", "X", true]]'},
                )
        migrations.upgrade("tenant", url, "t_0025")
        with engine.connect() as connection:
            assert connection.execute(text("SELECT to_regclass('intake_orders')")).scalar() is None
            order = connection.execute(
                text(
                    "SELECT contact_id, status, prescriber_name, order_type, needed_date, source,"
                    " legacy_id, self_pay, updated_at = created_at FROM orders_orders"
                )
            ).one()
            assert tuple(order) == (
                PERSON,
                "open",
                "Dr Example",
                "CP",
                "2026-12-02",
                "intake",
                None,
                False,
                True,
            )
            rows = connection.execute(
                text(
                    "SELECT position, code, quantity, charge_cents, modifiers, source"
                    " FROM orders_items ORDER BY position"
                )
            ).all()
            assert [tuple(r) for r in rows] == [
                (0, "E0601", 1, None, ["RR"], "intake"),
                (1, "A7030", 2, 1500, [], "intake"),
            ]
            facts = connection.execute(
                text(
                    "SELECT order_id, new_setup, payer_id, authorization_expires, expiry_alerted"
                    " FROM intake_order_facts"
                )
            ).one()
            assert tuple(facts) == (ORDER, True, "P1", "2027-01-31", False)
            columns = set(
                connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns"
                        " WHERE table_name = 'orders_orders'"
                    )
                ).scalars()
            )
            assert not {"new_setup", "payer_id", "same_similar", "patient_id", "state"} & columns
            assert not any("ssn" in c for c in columns)
            history = connection.execute(
                text("SELECT from_status, to_status, by_module FROM orders_status_history")
            ).one()
            assert tuple(history) == (None, "open", "intake")
            assert connection.execute(text("SELECT value FROM orders_counters")).scalar_one() == 7
            assert connection.execute(
                text("SELECT prefix FROM intake_counters")
            ).scalars().all() == ["IN"]
            names = set(
                connection.execute(
                    text(_NAMES), {"table": "public.orders_orders", "bare": "orders_orders"}
                ).scalars()
            )
            assert {
                "orders_orders_pkey",
                "orders_orders_number_unique",
                "orders_orders_status",
                "orders_orders_contact_idx",
                "orders_orders_recent_idx",
            } <= names
            assert not any(n.startswith("intake_") for n in names)
            keys = connection.execute(
                text(
                    "SELECT conname FROM pg_constraint WHERE contype = 'f'"
                    " AND conrelid = 'intake_cases'::regclass"
                    " AND confrelid = 'orders_orders'::regclass"
                )
            ).all()
            assert keys == []
            owners = dict(connection.execute(text("SELECT key, owner FROM reference_lists")).all())
            assert owners == {"order_type": "orders", "order_category": "intake"}
        engine.dispose()
    finally:
        drop_database(database_urls.server, name)


@pytest.mark.isolation
async def test_an_intake_order_is_a_shared_order_and_one_sealed_before_still_opens(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        case = await _fax(engine, TENANT)
        await session.commit()
    assert case.order_id is not None
    async with tenant_dbs.session(TENANT) as session:
        store = intake_store(session)
        order = await store.get_order(TENANT, case.order_id)
        assert order is not None and order.items and order.items[0].diagnoses
        shared = await order_service(session).existing(TENANT, order.id)
        assert (shared.number, shared.source, shared.contact_id) == (
            order.number,
            "intake",
            order.patient_id,
        )
        history = await order_service(session).history(TENANT, order.id)
        first = history[0]
        assert (first.from_status, first.to_status, first.by_module) == (None, "open", "intake")
        # Seal the medical part as Intake did before the move: a list in the items' order.
        cipher = await field_cipher(session)
        before = {
            "items": [{"diagnoses": list(i.diagnoses), "notes": i.notes} for i in order.items],
            "details": asdict(order.extras),
        }
        await session.execute(
            text("UPDATE orders_orders SET medical_sealed = :sealed WHERE id = :id"),
            {
                "sealed": cipher.seal(
                    json.dumps(before), place("intake_orders", "private", order.id)
                ),
                "id": order.id,
            },
        )
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        assert await intake_store(session).get_order(TENANT, order.id) == order
        # Intake's next save seals it the new way and it still reads the same.
        await intake_store(session).save_order(order)
        assert await intake_store(session).get_order(TENANT, order.id) == order
        await session.commit()
    async with tenant_dbs.session(OTHER) as session:
        with pytest.raises(NotFoundError):
            await order_service(session).existing(OTHER, order.id)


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
            method,
            f"/api/v1/tenants/{TENANT}/orders{path}",
            json=body,
            headers=self.headers(who),
        )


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
def test_a_member_adds_an_order_moves_it_and_reads_its_medical_part(rig: Rig) -> None:
    person = {"first_name": "Testa", "last_name": "Sampleton", "dob": "1950-01-02"}
    contact = rig.client.post(
        f"/api/v1/tenants/{TENANT}/contacts", json=person, headers=rig.headers(MEMBER)
    )
    assert contact.status_code == 200, contact.text
    contact_id = contact.json()["contact"]["id"]
    unknown = rig.call(MEMBER, "POST", "", {"contact_id": str(PERSON)})
    assert unknown.status_code == 400
    body = {
        "contact_id": contact_id,
        "order_type": "CP",
        "items": [{"code": "E0601"}, {"code": "A7030", "quantity": 2}],
    }
    added = rig.call(MEMBER, "POST", "", body)
    assert added.status_code == 200, added.text
    order = added.json()
    assert "legacy_id" not in order and "medical" not in order
    assert order["status"] == "open" and order["number"].startswith("ORD-")
    item = order["items"][0]["id"]
    medical = rig.call(
        MEMBER,
        "PUT",
        f"/{order['id']}/medical",
        {"lines": [{"item_id": item, "diagnoses": ["G47.33"]}], "necessity": "Fixture"},
    )
    assert medical.status_code == 200, medical.text
    assert rig.call(MEMBER, "GET", f"/{order['id']}/medical").json()["lines"][0]["diagnoses"] == [
        "G47.33"
    ]
    # The plain order never carries the diagnoses.
    assert "G47.33" not in rig.call(MEMBER, "GET", f"/{order['id']}").text
    held = rig.call(MEMBER, "POST", f"/{order['id']}/status", {"to": "on_hold"})
    assert held.status_code == 400
    held = rig.call(MEMBER, "POST", f"/{order['id']}/status", {"to": "on_hold", "reason": "Wait"})
    assert held.status_code == 200 and held.json()["order"]["status"] == "on_hold"
    history = rig.call(MEMBER, "GET", f"/{order['id']}/history").json()["moves"]
    assert [(m["from_status"], m["to_status"]) for m in history] == [
        (None, "open"),
        ("open", "on_hold"),
    ]
    checks = rig.call(MEMBER, "GET", f"/{order['id']}/checks").json()
    assert {r["key"]: r["state"] for r in checks["results"]}["items_present"] == "passed"
    found = rig.call(MEMBER, "GET", f"?status=on_hold&contact_id={contact_id}").json()
    assert found["total"] == 1
    saved = rig.call(
        OWNER,
        "PUT",
        "/check-settings/done",
        {"order_type": "CP", "checks": [{"key": "prescriber_present", "severity": "error"}]},
    )
    assert saved.status_code == 200, saved.text
    blocked = rig.call(MEMBER, "POST", f"/{order['id']}/status", {"to": "done"})
    assert blocked.status_code == 409 and "ordering doctor" in blocked.text
    assert rig.call(MEMBER, "GET", f"/{UUID(int=7)}").status_code == 404
    assert rig.call(MEMBER, "DELETE", f"/{order['id']}").status_code == 405


@pytest.mark.isolation
def test_forms_insurance_and_actions_are_kept_in_the_tenant_database(rig: Rig) -> None:
    person = {"first_name": "Testa", "last_name": "Sampleton", "dob": "1950-01-02"}
    contact = rig.client.post(
        f"/api/v1/tenants/{TENANT}/contacts", json=person, headers=rig.headers(MEMBER)
    )
    contact_id = contact.json()["contact"]["id"]
    setting = rig.call(
        OWNER, "PUT", "/type-settings", {"order_type": "CP", "approval_required": True}
    )
    assert setting.status_code == 200, setting.text
    body = {
        "contact_id": contact_id,
        "order_type": "CP",
        "items": [{"code": "E0601"}, {"code": "A7030"}],
    }
    order = rig.call(MEMBER, "POST", "", body).json()
    path = f"/{order['id']}"
    assert order["approval"] == "pending"

    printed = rig.call(MEMBER, "POST", f"{path}/forms", {"kind": "delivery_ticket"})
    assert printed.status_code == 200, printed.text
    form = printed.json()
    signed = rig.call(
        MEMBER, "POST", f"{path}/forms/{form['id']}/sign", {"name": "Testa Sampleton"}
    )
    assert signed.status_code == 200, signed.text
    assert signed.json()["status"] == "signed"
    label = rig.call(MEMBER, "POST", f"{path}/forms", {"kind": "barcode_label"})
    assert label.status_code == 200, label.text
    needs = rig.call(MEMBER, "GET", f"{path}/forms").json()["needs"]
    assert next(n for n in needs if n["kind"] == "delivery_ticket")["done"] is True

    insurance = rig.call(MEMBER, "GET", f"{path}/insurance")
    assert insurance.status_code == 200 and insurance.json()["policies"] == []

    split = rig.call(MEMBER, "POST", f"{path}/split", {"item_ids": [order["items"][1]["id"]]})
    assert split.status_code == 200, split.text
    assert split.json()["child"]["number"] == f"{order['number']}-1"
    copied = rig.call(MEMBER, "POST", f"{path}/copy", {})
    assert copied.status_code == 200 and copied.json()["made_from"] == "copy"
    made = rig.call(MEMBER, "GET", f"?from_order_id={order['id']}").json()
    assert made["total"] == 2

    assigned = rig.call(
        MEMBER, "POST", "/bulk/assign", {"order_ids": [order["id"]], "assignee_id": str(MEMBER)}
    )
    assert assigned.json()["done"] == 1
    assert rig.call(MEMBER, "GET", f"?assignee_id={MEMBER}").json()["total"] == 1
    # A member may not approve; the owner, who did not add it, may; then it completes.
    assert rig.call(MEMBER, "POST", f"{path}/approval", {"decision": "approve"}).status_code == 403
    approved = rig.call(OWNER, "POST", f"{path}/approval", {"decision": "approve"})
    assert approved.status_code == 200, approved.text
    done = rig.call(MEMBER, "POST", f"{path}/status", {"to": "done"})
    assert done.status_code == 200, done.text
    completions = rig.call(MEMBER, "GET", f"{path}/insurance").json()["completions"]
    assert len(completions) == 1 and completions[0]["lines"][0]["code"] == "E0601"
    pickup = rig.call(MEMBER, "POST", f"{path}/pickup", {"kind": "pickup"})
    assert pickup.status_code == 200, pickup.text
    assert pickup.json()["purpose"] == "pickup"
