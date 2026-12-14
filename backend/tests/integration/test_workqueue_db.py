# pyright: reportPrivateUsage=false
"""The work queue against PostgreSQL: t_0026 renames Intake's "Needs you" items, notes and
seen marks, keeps their sealed values bound where they were written, and drops their keys
to Intake's tables; Intake keeps raising, settling and listing them through its store; and
over HTTP a member writes a note, takes a task and sees an item, an administrator gives a
task to a member, and nothing of one organization is found from another. All names are
invented."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.intake.wiring import intake_store
from connect.composition.workqueue.wiring import workqueue_service
from connect.hosts.api.app import create_app
from connect.modules.intake.domain.case import Choice, NeedsYou, Note
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.errors import ConflictError, NotFoundError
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
FAX = UUID("55555555-5555-4555-8555-555555555551")
CASE = UUID("66666666-6666-4666-8666-666666666661")
ITEM = UUID("77777777-7777-4777-8777-777777777771")
NOTE = UUID("77777777-7777-4777-8777-777777777772")

_NAMES = (
    # PostgreSQL 18 records NOT NULL as named constraints (contype n) that keep their old names.
    "SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:table) AND contype <> 'n'"
    " UNION SELECT indexname FROM pg_indexes WHERE tablename = :bare"
)


@pytest.mark.migration
def test_t_0026_renames_the_items_notes_and_seen_marks(database_urls: DatabaseUrls) -> None:
    name = f"{database_urls.prefix}_wq_t0026"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade("tenant", url, "t_0025")
        engine = create_engine(url, poolclass=pool.NullPool)
        with engine.begin() as connection:
            values = {"tenant": TENANT, "fax": FAX, "case": CASE, "item": ITEM, "note": NOTE}
            for statement in (
                "INSERT INTO intake_faxes (id, tenant_id, source, received_at, state, document_id)"
                " VALUES (:fax, :tenant, 'upload', now(), 'sorted', :fax)",
                "INSERT INTO intake_cases (id, tenant_id, fax_id, number, part, kind, documents,"
                " stage, state, marks, missing, created_at, updated_at) VALUES (:case, :tenant,"
                " :fax, 'IN-000001', 1, 'new_order', '[]', 'patient', 'needs_person', '[]', '[]',"
                " now(), now())",
                "INSERT INTO intake_items (id, tenant_id, case_id, reason, sub, stage,"
                " choices_sealed, state, created_at) VALUES (:item, :tenant, :case,"
                " 'which_order', 'order_processor', 'patient', 'x', 'open', now())",
                "INSERT INTO intake_notes (id, tenant_id, case_id, text_sealed, state,"
                " created_by, created_at) VALUES (:note, :tenant, :case, 'x', 'open', :case,"
                " now())",
                "INSERT INTO intake_inbox_seen (tenant_id, key, fax_id)"
                " VALUES (:tenant, 'mail:abc', :fax)",
            ):
                connection.execute(text(statement), values)
            for key in ("note_type", "fax_status"):
                connection.execute(
                    text(
                        "INSERT INTO reference_lists (tenant_id, owner, key, options, updated_at)"
                        " VALUES (:tenant, 'intake', :key, CAST(:options AS jsonb), now())"
                    ),
                    {"tenant": TENANT, "key": key, "options": '[["X", "X", true]]'},
                )
        migrations.upgrade("tenant", url, "t_0026")
        with engine.connect() as connection:
            for old in ("intake_items", "intake_notes", "intake_inbox_seen"):
                assert connection.execute(text(f"SELECT to_regclass('{old}')")).scalar() is None
            item = connection.execute(
                text(
                    "SELECT kind, record_type, record_id, raised_by, raised_by_module, step,"
                    " severity, source, legacy_id FROM workqueue_items"
                )
            ).one()
            assert tuple(item) == (
                "which_order",
                "intake_case",
                CASE,
                "order_processor",
                "intake",
                "patient",
                "normal",
                "intake",
                None,
            )
            note = connection.execute(
                text("SELECT record_type, record_id, pinned, source FROM workqueue_notes")
            ).one()
            assert tuple(note) == ("intake_case", CASE, False, "person")
            seen = connection.execute(
                text("SELECT key, record_type, record_id FROM workqueue_seen")
            ).one()
            assert tuple(seen) == ("mail:abc", "intake_fax", FAX)
            for table, expected in (
                ("workqueue_items", {"workqueue_items_pkey", "workqueue_items_state"}),
                ("workqueue_notes", {"workqueue_notes_pkey", "workqueue_notes_record_idx"}),
                ("workqueue_seen", {"workqueue_seen_pkey"}),
            ):
                names = set(
                    connection.execute(
                        text(_NAMES), {"table": f"public.{table}", "bare": table}
                    ).scalars()
                )
                assert expected <= names
                assert not any(n.startswith("intake_") for n in names)
            keys = connection.execute(
                text(
                    "SELECT conname FROM pg_constraint WHERE contype = 'f' AND conrelid IN"
                    " ('workqueue_items'::regclass, 'workqueue_notes'::regclass,"
                    " 'workqueue_seen'::regclass)"
                )
            ).all()
            assert keys == []
            owners = dict(connection.execute(text("SELECT key, owner FROM reference_lists")).all())
            assert owners == {"note_type": "workqueue", "fax_status": "intake"}
        engine.dispose()
    finally:
        drop_database(database_urls.server, name)


@pytest.mark.isolation
async def test_intake_raises_and_settles_its_items_and_notes_through_the_work_queue(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    case_id = uuid4()
    item = NeedsYou(
        id=uuid4(),
        tenant_id=TENANT,
        case_id=case_id,
        reason="which_order",
        sub="order_processor",
        stage="patient",
        detail="Which order is this fax for?",
        choices=(Choice("new", "Create a new order"), Choice("close", "Close")),
        created_at=NOW,
    )
    note = Note(
        id=uuid4(),
        tenant_id=TENANT,
        case_id=case_id,
        kind="GEN",
        reason="",
        severity="N",
        text="Fixture: the patient asked for mornings",
        created_by=MEMBER,
        created_at=NOW,
        needed_by="2026-12-01",
    )
    async with tenant_dbs.session(TENANT) as session:
        store = intake_store(session)
        await store.add_item(item)
        await store.add_note(note)
        await store.mark_seen(TENANT, ["mail:one", "file:two"], case_id)
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        store = intake_store(session)
        assert await store.get_item(TENANT, item.id) == item
        assert [i.id for i in await store.items(TENANT, case_id=case_id)] == [item.id]
        assert await store.notes(TENANT, case_id=case_id) == [note]
        assert await store.seen(TENANT, ["file:two"]) and not await store.seen(TENANT, ["x"])
        # The work queue sees Intake's item, but leaves settling it to Intake.
        work = workqueue_service(session)
        found, total, counts = await work.open_items(TENANT, MEMBER)
        assert total == 1 and counts.by_kind == {"which_order": 1} and found[0].item.id == item.id
        with pytest.raises(ConflictError):
            await work.close_item(TENANT, MEMBER, item.id, "Done")
        settled = replace(item, state="resolved", resolved_at=NOW, resolved_by=MEMBER)
        await store.save_item(settled)
        assert await store.items(TENANT, case_id=case_id) == []
        assert await store.items(TENANT, open_only=False, case_id=case_id) == [settled]
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = (
            await session.execute(
                text("SELECT text_sealed FROM workqueue_notes WHERE id = :id"), {"id": note.id}
            )
        ).scalar_one()
        assert b"Fixture" not in bytes(sealed)
        cipher = await field_cipher(session)
        # Still bound to where Intake first wrote it.
        assert cipher.open(bytes(sealed), place("intake_notes", "text", note.id)) == note.text
    async with tenant_dbs.session(OTHER) as session:
        with pytest.raises(NotFoundError):
            await workqueue_service(session).pin_note(OTHER, note.id, True)


async def test_an_item_asks_a_person_keeps_their_sealed_answer_and_lapses_in_the_database(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """t_0073: the actions, the role, the times and the answer are kept (the answer sealed);
    the database refuses a response the item did not ask for; a lapsed item is found once."""
    _tenants(admin_engine, tenant_dbs)
    later = datetime(2026, 12, 3, tzinfo=UTC)
    asked = WorkItem(
        id=uuid4(),
        tenant_id=TENANT,
        kind="refund_approval",
        record_type="order",
        record_id=uuid4(),
        summary="Approve a fictional refund",
        raised_by="billing_desk",
        raised_by_module="billing",
        opened_at=NOW,
        actions=("approve", "reject"),
        due_at=later,
        expires_at=later,
        on_expiry="withdraw",
    )
    lapsing = replace(
        asked,
        id=uuid4(),
        assigned_role="owner",
        expires_at=datetime(2026, 11, 29, tzinfo=UTC),
        due_at=None,
    )
    async with tenant_dbs.session(TENANT) as session:
        work = workqueue_service(session)
        await work.raise_item(asked)
        await work.raise_item(lapsing)
        stored = await work.get_item(TENANT, lapsing.id)
        assert stored is not None
        assert (stored.actions, stored.assigned_role, stored.on_expiry) == (
            ("approve", "reject"),
            "owner",
            "withdraw",
        )
        done = await work.respond_item(TENANT, OWNER, asked.id, "reject", "Fixture: wrong amount")
        assert done.item.response == "reject"
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        work = workqueue_service(session)
        again = await work.get_item(TENANT, asked.id)
        assert again is not None and again.answer == "Fixture: wrong amount"
        assert await work.expire_lapsed(TENANT) == 1
        assert await work.expire_lapsed(TENANT) == 0
        gone = await work.get_item(TENANT, lapsing.id)
        assert gone is not None and gone.state == "withdrawn"
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = (
            await session.execute(
                text("SELECT answer_sealed FROM workqueue_items WHERE id = :id"), {"id": asked.id}
            )
        ).scalar_one()
        assert b"Fixture" not in bytes(sealed)
        with pytest.raises(IntegrityError, match="workqueue_items_response"):
            await session.execute(
                text("UPDATE workqueue_items SET response = 'answer' WHERE id = :id"),
                {"id": asked.id},
            )
        await session.rollback()


class Rig:
    def __init__(self, client: TestClient) -> None:
        self.client = client

    def call(self, who: UUID, method: str, path: str, body: Any = None) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(who),
            "x-connect-dev-email": f"{who.hex[:12]}@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }
        return self.client.request(
            method, f"/api/v1/tenants/{TENANT}/workqueue{path}", json=body, headers=headers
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
def test_a_member_writes_notes_and_works_tasks_and_an_owner_gives_one(rig: Rig) -> None:
    record = str(uuid4())
    note = rig.call(
        MEMBER, "POST", "/notes", {"record_type": "order", "record_id": record, "text": "Called"}
    )
    assert note.status_code == 200, note.text
    assert "legacy_id" not in note.json()
    pinned = rig.call(MEMBER, "POST", f"/notes/{note.json()['id']}/pin")
    assert pinned.json()["pinned"] is True
    assert (
        rig.call(MEMBER, "GET", f"/notes?record_type=order&record_id={record}").json()["total"] == 1
    )
    body = {"title": "Call the doctor", "record_type": "order", "record_id": record}
    task = rig.call(OWNER, "POST", "/tasks", {**body, "assigned_to": str(MEMBER)})
    assert task.status_code == 200, task.text
    task_id = task.json()["id"]
    # A member may not give a task to someone else.
    given = rig.call(MEMBER, "POST", f"/tasks/{task_id}/assign", {"assigned_to": str(OWNER)})
    assert given.status_code == 403
    assert rig.call(MEMBER, "GET", "/tasks?view=mine").json()["total"] == 1
    assert rig.call(MEMBER, "POST", f"/tasks/{task_id}/complete").json()["status"] == "done"
    history = rig.call(MEMBER, "GET", f"/tasks/{task_id}/history").json()["events"]
    assert [e["action"] for e in history] == ["added", "done"]
    assert rig.call(MEMBER, "GET", "/items").json()["total"] == 0
    assert rig.call(MEMBER, "GET", f"/tasks/{uuid4()}/history").status_code == 404
    # A note for oneself by a date, closed by a member; given to another by the owner only.
    mine = rig.call(
        MEMBER,
        "POST",
        "/notes",
        {
            "record_type": "intake_case",
            "record_id": record,
            "text": "Ask for the chart notes",
            "assigned_to": str(MEMBER),
            "needed_by": "2026-12-03",
        },
    )
    assert mine.status_code == 200, mine.text
    refused = rig.call(
        MEMBER,
        "POST",
        "/notes",
        {"record_type": "order", "record_id": record, "text": "x", "assigned_to": str(OWNER)},
    )
    assert refused.status_code == 403
    given = rig.call(
        OWNER,
        "POST",
        "/notes",
        {"record_type": "order", "record_id": record, "text": "x", "assigned_to": str(MEMBER)},
    )
    assert given.status_code == 200, given.text
    closed = rig.call(MEMBER, "POST", f"/notes/{mine.json()['id']}/close")
    assert closed.json()["state"] == "closed" and closed.json()["closed_by"] == str(MEMBER)
