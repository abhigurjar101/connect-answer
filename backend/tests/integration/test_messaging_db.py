# pyright: reportPrivateUsage=false
"""Messaging against PostgreSQL: t_0027 renames Intake's templates and messages, names each
message's case and patient, drops the key to Intake's cases and gives every message its
first attempt; rows written before the move open unchanged (Intake kept no words or
address, so none are sealed); a message sent now keeps its address and words sealed, bound
to "messaging_messages"; the consent gate asks contacts; a STOP reply turns off the text
consent in contacts; Intake reads its messages through its store; and over HTTP a member
sees the templates and messages but only an owner changes them. A fake provider sends
nothing. All names are invented."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.contacts.wiring import contact_service
from connect.composition.intake.wiring import intake_store
from connect.composition.messaging.wiring import messaging_service
from connect.hosts.api.app import create_app
from connect.modules.contacts.domain.people import ChannelConsent, Person
from connect.modules.messaging.domain.messages import Outgoing
from connect.modules.messaging.tests.fakes import FakeProvider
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

# 15:00 UTC: 10:00 in New York, outside the quiet hours.
NOW = datetime(2026, 11, 23, 15, 0, tzinfo=UTC)
OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")
FAX = UUID("55555555-5555-4555-8555-555555555551")
CASE = UUID("66666666-6666-4666-8666-666666666661")
PATIENT = UUID("66666666-6666-4666-8666-666666666662")
TEXT = UUID("77777777-7777-4777-8777-777777777771")
DOCTOR = UUID("77777777-7777-4777-8777-777777777772")
PHONE = "5550100142"

_NAMES = (
    # PostgreSQL 18 records NOT NULL as named constraints (contype n) that keep their old names.
    "SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:table) AND contype <> 'n'"
    " UNION SELECT indexname FROM pg_indexes WHERE tablename = :bare"
)


@pytest.mark.migration
def test_t_0027_renames_the_templates_and_messages(database_urls: DatabaseUrls) -> None:
    name = f"{database_urls.prefix}_msg_t0027"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade("tenant", url, "t_0026")
        engine = create_engine(url, poolclass=pool.NullPool)
        values = {
            "tenant": TENANT,
            "fax": FAX,
            "case": CASE,
            "patient": PATIENT,
            "text": TEXT,
            "doctor": DOCTOR,
        }
        with engine.begin() as connection:
            for statement in (
                "INSERT INTO intake_faxes (id, tenant_id, source, received_at, state, document_id)"
                " VALUES (:fax, :tenant, 'upload', now(), 'sorted', :fax)",
                "INSERT INTO intake_cases (id, tenant_id, fax_id, number, part, kind, documents,"
                " stage, state, marks, missing, created_at, updated_at, patient_id) VALUES"
                " (:case, :tenant, :fax, 'IN-000001', 1, 'new_order', '[]', 'patient',"
                " 'needs_person', '[]', '[]', now(), now(), :patient)",
                "INSERT INTO intake_templates (tenant_id, kind, channel, body, version,"
                " updated_at) VALUES (:tenant, 'order_received', 'text',"
                " '{client_name}: got it. Reply STOP', 2, now())",
                "INSERT INTO intake_messages (id, tenant_id, case_id, audience, channel, kind,"
                " status, created_at, sent_at, provider_id, key) VALUES (:text, :tenant, :case,"
                " 'patient', 'text', 'order_received', 'delivered', now(), now(), 'SIM-MSG-1',"
                " 'order_received:text')",
                "INSERT INTO intake_messages (id, tenant_id, case_id, audience, channel, kind,"
                " status, created_at, send_at) VALUES (:doctor, :tenant, :case, 'doctor', 'fax',"
                " 'doctor_request', 'scheduled', now(), now())",
            ):
                connection.execute(text(statement), values)
        migrations.upgrade("tenant", url, "t_0027")
        with engine.connect() as connection:
            for old in ("intake_templates", "intake_messages"):
                assert connection.execute(text(f"SELECT to_regclass('{old}')")).scalar() is None
            template = connection.execute(
                text(
                    "SELECT owner, key, channel, version, source, legacy_id"
                    " FROM messaging_templates"
                )
            ).one()
            assert tuple(template) == ("intake", "order_received", "text", 2, "person", None)
            rows = {
                row.id: row
                for row in connection.execute(
                    text(
                        "SELECT id, record_type, record_id, contact_id, template_key, purpose,"
                        " module, direction, source, provider_ref, not_before, address_sealed,"
                        " body_sealed FROM messaging_messages"
                    )
                )
            }
            sent, faxed = rows[TEXT], rows[DOCTOR]
            assert (sent.record_type, sent.record_id, sent.contact_id) == (
                "intake_case",
                CASE,
                PATIENT,
            )
            assert (sent.template_key, sent.purpose, sent.module, sent.direction) == (
                "order_received",
                "care",
                "intake",
                "out",
            )
            assert sent.source == "intake" and sent.provider_ref == "SIM-MSG-1"
            assert sent.address_sealed is None and sent.body_sealed is None
            assert faxed.purpose == "transactional" and faxed.contact_id is None
            assert faxed.not_before is not None
            attempts = dict(
                connection.execute(text("SELECT message_id, status FROM messaging_attempts")).all()
            )
            assert attempts == {TEXT: "delivered", DOCTOR: "scheduled"}
            for table, expected in (
                (
                    "messaging_templates",
                    {"messaging_templates_pkey", "messaging_templates_channel"},
                ),
                (
                    "messaging_messages",
                    {
                        "messaging_messages_pkey",
                        "messaging_messages_status",
                        "messaging_messages_record_idx",
                        "messaging_messages_due_idx",
                        "messaging_messages_provider_idx",
                        "messaging_messages_template_idx",
                        "messaging_messages_contact_idx",
                        "messaging_messages_address_idx",
                    },
                ),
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
                    "SELECT conname FROM pg_constraint WHERE contype = 'f'"
                    " AND conrelid = 'messaging_messages'::regclass"
                )
            ).all()
            assert keys == []
        engine.dispose()
    finally:
        drop_database(database_urls.server, name)


async def _patient(session: Any, *, do_not_contact: bool = False) -> UUID:
    person = Person(
        id=uuid4(),
        tenant_id=TENANT,
        first_name="Testa",
        last_name="Sampleton",
        created_at=NOW,
        updated_at=NOW,
        do_not_contact=do_not_contact,
    )
    contacts = contact_service(session)
    await contacts.record(person)
    await contacts.save_consent(TENANT, person.id, ChannelConsent(text=True, phone=PHONE))
    return person.id


def _out(contact_id: UUID, key: str, **changes: Any) -> Outgoing:
    base = Outgoing(
        tenant_id=TENANT,
        channel="text",
        contact_id=contact_id,
        address=PHONE,
        body="Fixture: your order is ready. Reply STOP to stop.",
        purpose="care",
        module="",
        idempotency_key=key,
        record_type="intake_case",
        record_id=CASE,
        template_key="order_received",
    )
    return replace(base, **changes)


@pytest.mark.isolation
async def test_messages_are_sealed_gated_and_answered_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    provider = FakeProvider()
    async with tenant_dbs.session(TENANT) as session:
        patient = await _patient(session)
        refused = await _patient(session, do_not_contact=True)
        messaging = messaging_service(session, (provider, provider), now=lambda: NOW)
        sent = await messaging.send(_out(patient, "k1", module="intake", keep_words=False))
        assert sent.status == "queued" and provider.taken[0].to == PHONE
        kept = await messaging.send(_out(patient, "k2"))
        blocked = await messaging.send(_out(refused, "k3", purpose="transactional"))
        assert blocked.status == "blocked" and "do not contact" in blocked.problem
        assert len(provider.taken) == 2
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        raw = (
            await session.execute(
                text("SELECT address_sealed, body_sealed FROM messaging_messages WHERE id = :id"),
                {"id": kept.id},
            )
        ).one()
        assert PHONE.encode() not in bytes(raw.address_sealed)
        assert b"Fixture" not in bytes(raw.body_sealed)
        cipher = await field_cipher(session)
        assert cipher.open(bytes(raw.body_sealed), place("messaging_messages", "body", kept.id))
        bare = (
            await session.execute(
                text("SELECT body_sealed FROM messaging_messages WHERE id = :id"), {"id": sent.id}
            )
        ).scalar_one()
        assert bare is None
        # A row as Intake wrote it before the move: no words, no address.
        await session.execute(
            text(
                "INSERT INTO messaging_messages (id, tenant_id, direction, record_type, record_id,"
                " audience, channel, purpose, module, template_key, status, created_at, source)"
                " VALUES (:id, :tenant, 'out', 'intake_case', :case, 'patient', 'email', 'care',"
                " 'intake', 'follow_up', 'sent', :now, 'intake')"
            ),
            {"id": TEXT, "tenant": TENANT, "case": CASE, "now": NOW},
        )
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        messaging = messaging_service(session, (provider, provider), now=lambda: NOW)
        again = await messaging.existing(TENANT, kept.id)
        assert again.body == kept.body and again.address == PHONE
        old = await messaging.existing(TENANT, TEXT)
        assert (old.body, old.address, old.status) == ("", "", "sent")
        # Intake reads its own messages on the case through its store.
        timeline = await intake_store(session).messages(TENANT, CASE)
        assert {m.id for m in timeline} == {sent.id, TEXT}
        # A STOP from the patient's number turns off the text consent in contacts.
        reply = await messaging.receive(
            TENANT, channel="text", address="(555) 010-0142", body="Stop"
        )
        # Both contacts were messaged at that number: both stop.
        assert reply.keyword == "stop" and set(reply.changed) == {patient, refused}
        assert reply.message.contact_id in (patient, refused)
        consent = await contact_service(session).consent(TENANT, patient)
        assert not consent.text
        after = await messaging.send(_out(patient, "k4"))
        assert after.status == "blocked"
        await session.commit()
    async with tenant_dbs.session(OTHER) as session:
        assert await messaging_service(session).get(OTHER, kept.id) is None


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
            method, f"/api/v1/tenants/{TENANT}/messaging{path}", json=body, headers=headers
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
def test_a_member_sees_and_an_owner_changes_the_wording_and_quiet_hours(rig: Rig) -> None:
    listed = rig.call(MEMBER, "GET", "/templates?owner=intake")
    assert listed.status_code == 200, listed.text
    assert any(t["key"] == "order_received" for t in listed.json()["templates"])
    path = "/templates/intake/order_received/text"
    wording = {"body": "{client_name}: we have your order. Reply STOP to stop."}
    assert rig.call(MEMBER, "PUT", path, wording).status_code == 403
    saved = rig.call(OWNER, "PUT", path, wording)
    assert saved.status_code == 200, saved.text
    assert saved.json()["version"] == 1
    assert rig.call(OWNER, "POST", f"{path}/reset").json()["version"] == 2
    hours = {"quiet_start": "20:00", "quiet_end": "09:00"}
    assert rig.call(MEMBER, "PUT", "/settings", hours).status_code == 403
    assert rig.call(OWNER, "PUT", "/settings", hours).json()["quiet_start"] == "20:00"
    assert rig.call(MEMBER, "GET", "/settings").json()["quiet_end"] == "09:00"
    assert rig.call(MEMBER, "GET", f"/messages?contact_id={uuid4()}").json()["total"] == 0
    assert rig.call(MEMBER, "GET", f"/messages/{uuid4()}").status_code == 404
