"""The recipient check (C0249) and patient-record retention (C0533) against PostgreSQL
(t_0108): each switch off for every organization and kept per organization, a switch flip in
the audit log, a confirmed recipient kept only as a fingerprint, the directory and the
messages the check reads, a send that waits raised as a "Needs you" item, and the retention
job's marks with a person's decision. Nothing is found from another organization. All
names, numbers and addresses are invented; nothing is sent."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_outreach_send_db import OTHER, TENANT, _tenants  # pyright: ignore[reportPrivateUsage]

from connect.composition.contacts.retention import retention_service
from connect.composition.messaging.recipients import recipient_gate
from connect.modules.directory.domain.entries import Person
from connect.modules.directory.infrastructure.repository import SqlDirectoryStore
from connect.modules.messaging.application.recipients import SendFacts
from connect.modules.messaging.domain.messages import Message
from connect.modules.messaging.infrastructure.repository import SqlMessagingStore
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

ADMIN = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
LONG_AGO = datetime(2012, 5, 1, 9, 0, tzinfo=UTC)


@pytest.mark.isolation
async def test_the_recipient_check_is_kept_per_organization_and_waits_raise_items(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    record = uuid4()
    async with tenant_dbs.session(TENANT) as session:
        await SqlDirectoryStore(session).add_person(
            Person(
                id=uuid4(),
                tenant_id=TENANT,
                first_name="Pat",
                last_name="Exampleson",
                created_at=NOW,
                updated_at=NOW,
                fax="(555) 010-0111",
                email="office@clinic.example",
            )
        )
        await SqlMessagingStore(session).add_message(
            Message(
                id=uuid4(),
                tenant_id=TENANT,
                channel="email",
                status="sent",
                created_at=datetime.now(UTC),
                address="someone@elsewhere.example",
                module="testing",
            )
        )
        gate = recipient_gate(session)
        assert not (await gate.switch(TENANT)).on, "off for every organization"
        assert await gate.verified(TENANT, "fax", "5550100111") == "directory"
        assert await gate.verified(TENANT, "email", "Office@Clinic.example") == "directory"
        assert await gate.verified(TENANT, "fax", "5550100199") == ""
        preview = await gate.preview(TENANT)
        assert preview.would_wait == 1 and preview.sends[0].recipient == "s***@elsewhere.example"
        await gate.set_switch(TENANT, ADMIN, on=True, previewed=preview.would_wait)
        verdict = await gate.check(
            TENANT,
            SendFacts(
                channel="fax",
                address="5550100199",
                module="intake",
                record_type="intake_case",
                record_id=record,
            ),
        )
        assert verdict.waits
        await gate.confirm(TENANT, ADMIN, channel="fax", address="(555) 010-0199")
        assert await gate.verified(TENANT, "fax", "5550100199") == "confirmed"
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        kept = (
            (
                await session.execute(
                    text("SELECT encode(address_hash, 'hex') FROM messaging_confirmed_recipients")
                )
            )
            .scalars()
            .all()
        )
        assert len(kept) == 1 and "5550100199" not in kept[0]
        items = (
            await session.execute(
                text(
                    "SELECT kind, record_id FROM workqueue_items"
                    " WHERE kind = 'recipient_not_verified'"
                )
            )
        ).all()
        assert [(kind, rid) for kind, rid in items] == [("recipient_not_verified", record)]
        audited = (
            (
                await session.execute(
                    text("SELECT action FROM audit_entry WHERE action LIKE 'messaging.recipient%'")
                )
            )
            .scalars()
            .all()
        )
        assert set(audited) == {
            "messaging.recipient_check.switched",
            "messaging.recipient.confirmed",
        }
    async with tenant_dbs.session(OTHER) as session:
        other = recipient_gate(session)
        assert not (await other.switch(OTHER)).on
        assert await other.verified(OTHER, "fax", "5550100199") == ""
        assert await other.verified(OTHER, "fax", "5550100111") == ""


@pytest.mark.isolation
async def test_the_retention_job_marks_old_records_only_when_on_and_deletes_nothing(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    old = uuid4()
    async with tenant_dbs.session(TENANT) as session:
        await SqlMessagingStore(session).add_message(
            Message(
                id=old,
                tenant_id=TENANT,
                channel="text",
                status="sent",
                created_at=LONG_AGO,
                module="testing",
            )
        )
        service = retention_service(session)
        policy = await service.policy(TENANT)
        assert not policy.job_on and policy.draft
        preview = await service.preview(TENANT)
        assert preview.counts["message"] == 1 and preview.records[0].record_id == old
        assert await service.run(TENANT) == 0, "off: nothing is marked"
        await service.set_switch(TENANT, ADMIN, on=True, previewed=preview.total)
        assert await service.run(TENANT) == preview.total
        assert await service.run(TENANT) == 0, "never marked twice"
        [mark] = await service.marks(TENANT, state="marked")
        archived = await service.decide(TENANT, ADMIN, mark.batch_id, action="archive")
        assert [m.state for m in archived] == ["archived"]
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        still = (
            await session.execute(
                text("SELECT count(*) FROM messaging_messages WHERE id = :id"), {"id": old}
            )
        ).scalar_one()
        assert still == 1, "the record itself is untouched"
        items = (
            await session.execute(
                text("SELECT count(*) FROM workqueue_items WHERE kind = 'retention_batch'")
            )
        ).scalar_one()
        assert items == 1
    async with tenant_dbs.session(OTHER) as session:
        other = retention_service(session)
        assert not (await other.policy(OTHER)).job_on
        assert await other.marks(OTHER) == []
