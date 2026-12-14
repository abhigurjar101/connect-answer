# pyright: reportPrivateUsage=false
"""The order desk against PostgreSQL: t_0079 makes its tables and the order's new columns;
edit locks are taken, refused and taken over; every save of an order writes its field
changes; buckets, calls, custom values, the chosen delivery address (sealed) and the
settings are kept; a person's change waits while someone else holds the order; completing
an order that is not delivered notes that no claim was started; and cancelling notes it.
All names and codes are invented."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine
from test_outreach_send_db import TENANT, _tenants

from connect.composition.contacts.wiring import contact_service
from connect.composition.orders.desk import (
    ContactAddressOptions,
    OrderDraftFacts,
    WorkqueueOrderNotes,
    edit_locks,
)
from connect.composition.orders.wiring import order_service
from connect.modules.contacts.domain.people import Person
from connect.modules.orders.application.desk import OrderDeskService
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.modules.orders.domain.desk import BulkFields, clean_filter
from connect.modules.orders.infrastructure.desk import AuditedOrderStore, SqlDeskStore
from connect.platform.common.errors import ConflictError
from connect.platform.persistence import migrations
from testsupport import (
    DatabaseUrls,
    TenantDatabases,
    drop_database,
    recreate_database,
    with_database,
)

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)
OWNER = UUID("33333333-3333-4333-8333-333333333333")
OTHER = UUID("33333333-3333-4333-8333-333333333334")

_TABLES = (
    "platform_edit_locks",
    "orders_buckets",
    "orders_field_changes",
    "orders_calls",
    "orders_confirmations",
    "orders_note_rules",
    "orders_custom_fields",
    "orders_custom_values",
    "orders_delivery_choice",
    "orders_desk_settings",
)


@pytest.mark.migration
def test_t_0079_makes_the_order_desk_tables(database_urls: DatabaseUrls) -> None:
    name = f"{database_urls.prefix}_desk_t0077d"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade("tenant", url, "t_0079")
        engine = create_engine(url, poolclass=pool.NullPool)
        with engine.connect() as connection:
            found = set(
                connection.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                ).scalars()
            )
            assert set(_TABLES) <= found
            columns = set(
                connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns"
                        " WHERE table_schema = 'public' AND table_name = 'orders_orders'"
                    )
                ).scalars()
            )
            assert {
                "owner_id",
                "warehouse_id",
                "deleted_at",
                "deleted_by",
                "delete_reason",
            } <= columns
            secured = connection.execute(
                text(
                    "SELECT count(*) FROM pg_class WHERE relrowsecurity AND relname = ANY(:names)"
                ),
                {"names": list(_TABLES)},
            ).scalar_one()
            assert secured == 0
        engine.dispose()
    finally:
        drop_database(database_urls.server, name)


async def _contact(session: Any) -> UUID:
    person = Person(
        id=uuid4(),
        tenant_id=TENANT,
        first_name="Testa",
        last_name="Sampleton",
        created_at=NOW,
        updated_at=NOW,
        address="1 Fixture Lane",
        city="Testville",
        state="ZZ",
        zip="00000",
    )
    await contact_service(session).record(person)
    return person.id


class _Members:
    """The test tenant's people: the two invented users."""

    async def is_member(self, tenant_id: UUID, user_id: UUID) -> bool:
        return user_id in (OWNER, OTHER)


def _desk(session: Any) -> OrderDeskService:
    return OrderDeskService(
        SqlDeskStore(session),
        order_service(session),
        AuditedOrderStore(session),
        notes=WorkqueueOrderNotes(session),
        addresses=ContactAddressOptions(session),
        drafts=OrderDraftFacts(session),
        members=_Members(),
    )


@pytest.mark.isolation
async def test_locks_audit_desk_store_and_status_notes_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        contact = await _contact(session)
        orders = order_service(session)
        desk = _desk(session)
        order = await orders.add(
            TENANT, OWNER, OrderDraft(contact_id=contact, order_type="CP"), [ItemDraft("E0601")]
        )

        # Edit locks: the first person holds it; the other is refused until they take over.
        locks = edit_locks(session)
        assert (await locks.try_lock(TENANT, "order", order.id, OWNER)).mine
        assert not (await locks.try_lock(TENANT, "order", order.id, OTHER)).mine
        with pytest.raises(ConflictError):
            await desk.set_owner(TENANT, OTHER, order.id, OWNER)
        taken = await locks.take_over(TENANT, "order", order.id, OTHER)
        assert taken.lock is not None and taken.lock.taken_from == OWNER
        with pytest.raises(ConflictError):
            await orders.change(
                TENANT, OWNER, order.id, OrderDraft(contact_id=contact, order_type="CP")
            )
        await locks.release(TENANT, "order", order.id, OTHER)

        # Each save writes its field changes.
        await desk.set_owner(TENANT, OWNER, order.id, OWNER)
        changes, total = await desk.changes(TENANT, order.id)
        assert total >= 1
        assert any(c.field == "owner_id" and c.after == str(OWNER) for c in changes)

        # Buckets, bulk fields, calls, custom values, the delivery address, settings.
        bucket = await desk.save_bucket(
            TENANT, OWNER, name="Mine", filters=clean_filter(owner_id=OWNER)
        )
        assert [(b.bucket.id, b.count) for b in await desk.buckets(TENANT)] == [(bucket.id, 1)]
        results = await desk.bulk_fields(
            TENANT,
            OWNER,
            [order.id],
            BulkFields(needed_date="2026-12-20", set_fields=frozenset({"needed_date"})),
        )
        assert [r.done for r in results] == [True]
        await desk.start_call(TENANT, OWNER, order.id)
        stopped = await desk.stop_call(TENANT, OWNER, order.id, "left a message")
        assert stopped.seconds is not None
        await desk.save_custom_field(TENANT, OWNER, key="po_number", label="PO", kind="text")
        saved = await desk.save_custom_values(TENANT, OWNER, order.id, {"po_number": "PO-7"})
        assert saved.values == {"po_number": "PO-7"}
        chosen = await desk.choose_delivery_address(TENANT, OWNER, order.id, "main")
        assert chosen.chosen is not None and chosen.chosen.address.startswith("1 Fixture Lane")
        settings = await desk.save_settings(
            TENANT, OWNER, start_claim_on_completion=True, price_new_lines=False, system_notes=True
        )
        assert not (await desk.settings(TENANT)).price_new_lines and settings.system_notes

        # Completing an order that is not delivered: billing starts nothing, the note says so.
        await orders.move(TENANT, order.id, "done", by=OWNER, run_checks=False)
        notes = await desk.notes(TENANT, order.id)
        assert any("No claim was started" in n.text for n in notes.closed)

        # A draft with no lines is deleted softly, with its notes.
        empty = await orders.add(TENANT, OWNER, OrderDraft(contact_id=contact, order_type="MI"))
        deleted = await desk.delete(TENANT, OWNER, empty.id, "made by mistake")
        assert deleted.deleted_at is not None and deleted.status == "cancelled"
        texts = [n.text for n in (await desk.notes(TENANT, empty.id)).closed]
        assert "Order cancelled (was open)." in texts
        assert "Order deleted as a draft: made by mistake" in texts
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = (
            await session.execute(
                text("SELECT address_sealed FROM orders_delivery_choice WHERE order_id = :id"),
                {"id": order.id},
            )
        ).scalar_one()
        assert b"Fixture" not in bytes(sealed)
