# pyright: reportPrivateUsage=false
"""HL7 version 2 feeds against PostgreSQL, wired to the real contacts, scheduling and work
queue and the local fake of a partner: an ADT message kept once and acknowledged, a person
added through contacts' own checks and later changed by the partner's own id; a person on
file matched by identifiers waiting for a person to confirm; a booking from SIU made and
cancelled; ORU results kept, sealed and corrected; text that is not a message and a kind
not taken refused. Out: a person added and changed queued as ADT for the connection that
asked, sent with its acknowledgement kept, refused (AR) and not answered; a typed result
queued as ORU; nothing found from another organization. All names and numbers are
invented."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_integrations_db import MemoryFiles
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.contacts.wiring import contact_service
from connect.composition.integrations.wiring import integrations_with
from connect.composition.scheduling.wiring import scheduling_service
from connect.composition.workqueue.wiring import workqueue_service
from connect.integrations.hl7.fake import FakeHl7Transport
from connect.modules.contacts.domain.people import Person
from connect.modules.integrations.application.service import ConnectionDraft, IntegrationService
from connect.modules.integrations.domain.hl7 import Ack, read_ack
from connect.modules.integrations.domain.hl7_records import Observation, ResultFacts
from connect.modules.integrations.domain.records import InboundMessage
from connect.platform.common.errors import NotFoundError, ValidationError
from connect.platform.common.time import utcnow
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")


def _adt(control: str, event: str, partner_id: str, first: str, phone: str = "") -> str:
    return (
        f"MSH|^~\\&|FIXTUREEHR|FIXTURE|CONNECT|CLIENT|20261203093000||ADT^{event}^ADT_A01|"
        f"{control}|P|2.5.1\r"
        f"EVN|{event}|20261203093000\r"
        f"PID|1||{partner_id}^^^FIXTURE^MR||Fixture^{first}||19610203||||||{phone}^PRN^PH\r"
        "PV1|1|O\r"
    )


def _siu(control: str, event: str, partner_id: str, when: datetime) -> str:
    return (
        f"MSH|^~\\&|FIXTUREEHR|FIXTURE|CONNECT|CLIENT|20261203093000||SIU^{event}^SIU_S12|"
        f"{control}|P|2.5.1\r"
        f"SCH||APPT-1|||||^Mask fitting||30|MIN|^^^{when.strftime('%Y%m%d%H%M%S')}+0000\r"
        f"PID|1||{partner_id}^^^FIXTURE^MR||Fixture^Riley||19610203\r"
        "RGS|1\r"
    )


def _oru(control: str, partner_id: str, status: str, value: str) -> str:
    return (
        f"MSH|^~\\&|FIXTURELAB|LAB|CONNECT|CLIENT|20261203093000||ORU^R01^ORU_R01|"
        f"{control}|P|2.5.1\r"
        f"PID|1||{partner_id}^^^FIXTURE^MR||Fixture^Riley||19610203\r"
        "ORC|RE|ORD-1|LAB-1\r"
        "OBR|1|ORD-1|LAB-1|SPO2^Overnight oximetry|||20261202220000" + "|" * 18 + f"{status}\r"
        f"OBX|1|NM|SPO2MIN^Lowest saturation||{value}|%|88-100|L|||{status}\r"
    )


async def _taken(
    service: IntegrationService, connection_id: UUID, raw: str
) -> tuple[Ack, InboundMessage]:
    answer = await service.accept_hl7(TENANT, connection_id, raw)
    message_id = await service.accepted_id(TENANT, connection_id, raw)
    assert message_id is not None
    return read_ack(answer), await service.process(TENANT, message_id)


@pytest.mark.isolation
async def test_hl7_messages_in_are_kept_acknowledged_and_applied(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    fake = FakeHl7Transport()
    async with tenant_dbs.session(TENANT) as session:
        service = integrations_with(session, {}, MemoryFiles(), hl7=fake)
        with pytest.raises(ValidationError, match="transport"):
            await service.add_connection(
                TENANT,
                OWNER,
                ConnectionDraft(
                    "Bad", "health_system", "in", adapter="hl7", settings={"transport": "ftp"}
                ),
            )
        connection = await service.add_connection(
            TENANT,
            OWNER,
            ConnectionDraft(
                "Fixture EHR",
                "health_system",
                "both",
                active=True,
                adapter="hl7",
                settings={"transport": "mllp", "host": "ehr.example.test", "port": 2575},
                secret_ref="fixture-ehr",
                subscriptions=["hl7.adt", "hl7.siu"],
            ),
        )
        assert service.connected(connection)

        # A04: kept once, AA, the person added through contacts' own checks.
        ack, first = await _taken(service, connection.id, _adt("M1", "A04", "P-100", "Riley"))
        assert ack.code == "AA" and ack.control_id == "M1"
        assert first.status == "applied" and first.ack_code == "AA"
        again = read_ack(
            await service.accept_hl7(TENANT, connection.id, _adt("M1", "A04", "P-100", "Riley"))
        )
        assert again.code == "AA"
        assert (await service.inbound(TENANT, q="M1"))[1] == 1
        contact_id = UUID(first.records["contact"])
        contacts = contact_service(session)
        person = await contacts.existing(TENANT, contact_id)
        assert (person.first_name, person.dob) == ("Riley", "1961-02-03")
        acks = await service.acks(TENANT, "in", first.id)
        assert [a.code for a in acks] == ["AA", "AA"]

        # A08 by the partner's own id: the phone it gives is changed, nothing is emptied.
        _ack, changed = await _taken(
            service, connection.id, _adt("M2", "A08", "P-100", "Riley", "5550100001")
        )
        assert changed.status == "applied" and changed.records["contact"] == str(contact_id)
        person = await contacts.existing(TENANT, contact_id)
        assert person.phone == "5550100001" and person.first_name == "Riley"

        # Someone on file matched by identifiers only waits for a person to confirm.
        now = utcnow()
        added = await contacts.add(
            TENANT,
            OWNER,
            Person(
                id=uuid4(),
                tenant_id=TENANT,
                first_name="Jordan",
                last_name="Sample",
                created_at=now,
                updated_at=now,
                dob="1975-07-08",
            ),
        )
        assert added.contact is not None
        text_in = (
            _adt("M3", "A04", "P-200", "Jordan")
            .replace("Fixture^", "Sample^")
            .replace("19610203", "19750708")
        )
        _ack, waiting = await _taken(service, connection.id, text_in)
        assert waiting.status == "needs_person" and "confirms" in waiting.status_reason
        assert waiting.work_item_id is not None
        item = await workqueue_service(session).get_item(TENANT, waiting.work_item_id)
        assert item is not None and item.state == "open"
        confirmed = await service.resolve(TENANT, OWNER, waiting.id, contact_id=added.contact.id)
        assert confirmed.status == "applied"
        assert confirmed.records["contact"] == str(added.contact.id)

        # SIU: a booking from the feed is a request a person books (no resource set).
        when = (utcnow() + timedelta(days=7)).replace(microsecond=0, second=0)
        _ack, booked = await _taken(service, connection.id, _siu("M4", "S12", "P-100", when))
        assert booked.status == "applied"
        appointment_id = UUID(booked.records["appointment"])
        scheduling = scheduling_service(session)
        appointment = await scheduling.appointment(TENANT, appointment_id)
        assert appointment.status == "requested" and appointment.starts_at == when
        assert appointment.contact_id == contact_id
        # Not echoed back to the connection it came from.
        out, _total = await service.outbound(TENANT, connection_id=connection.id)
        assert [m.kind for m in out if m.kind.startswith("hl7.siu")] == []
        _ack, cancelled = await _taken(service, connection.id, _siu("M5", "S15", "P-100", when))
        assert cancelled.status == "applied"
        assert (await scheduling.appointment(TENANT, appointment_id)).status == "cancelled"

        # ORU: results kept for the person; a correction replaces the earlier one.
        _ack, result_in = await _taken(service, connection.id, _oru("M6", "P-100", "F", "84"))
        assert result_in.status == "applied"
        _ack, corrected = await _taken(service, connection.id, _oru("M7", "P-100", "C", "86"))
        found, total = await service.results(TENANT, contact_id)
        assert total == 2
        newest = found[0]
        assert newest.status == "corrected" and newest.replaces_id == UUID(
            result_in.records["result"]
        )
        assert newest.facts.observations[0].value == "86"
        assert newest.facts.test_name == "Overnight oximetry"
        assert corrected.records["result"] == str(newest.id)

        # Not a message, and a kind not taken: refused, and the second is kept as rejected.
        refused = read_ack(await service.accept_hl7(TENANT, connection.id, "hello"))
        assert refused.code == "AR"
        other = _adt("M8", "A40", "P-100", "Riley")
        assert read_ack(await service.accept_hl7(TENANT, connection.id, other)).code == "AR"
        assert (await service.inbound(TENANT, q="M8"))[0][0].status == "rejected"

        with pytest.raises(NotFoundError):
            await service.result(OTHER, newest.id)
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = await session.scalar(
            text("SELECT body_sealed FROM integrations_results ORDER BY created_at LIMIT 1")
        )
        assert sealed is not None and b"oximetry" not in bytes(sealed)
        raw = await session.scalar(
            text("SELECT payload_sealed FROM integrations_inbound WHERE external_id = 'M1'")
        )
        assert raw is not None and b"Riley" not in bytes(raw)


@pytest.mark.isolation
async def test_hl7_messages_out_are_queued_sent_and_acknowledged(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    fake = FakeHl7Transport()
    async with tenant_dbs.session(TENANT) as session:
        service = integrations_with(session, {}, MemoryFiles(), hl7=fake)
        connection = await service.add_connection(
            TENANT,
            OWNER,
            ConnectionDraft(
                "Fixture Partner",
                "partner_portal",
                "out",
                active=True,
                adapter="hl7",
                settings={
                    "transport": "https",
                    "url": "https://partner.example.test/hl7",
                    "send_scope": "all",
                    "receiving_application": "PARTNER",
                },
                subscriptions=["hl7.adt", "hl7.oru"],
            ),
        )
        contacts = contact_service(session)
        now = utcnow()
        added = await contacts.add(
            TENANT,
            OWNER,
            Person(
                id=uuid4(),
                tenant_id=TENANT,
                first_name="Casey",
                last_name="Fixture",
                created_at=now,
                updated_at=now,
                dob="1980-01-02",
            ),
        )
        assert added.contact is not None
        queued, total = await service.outbound(TENANT, connection_id=connection.id)
        assert total == 1 and queued[0].kind == "hl7.adt.a04"
        assert await service.send_due(TENANT) == 1
        sent = await service.outbound_message(TENANT, queued[0].id)
        assert sent.status == "sent" and sent.ack_code == "AA"
        acks = await service.acks(TENANT, "out", sent.id)
        assert len(acks) == 1 and acks[0].control_id == sent.external_id
        text_sent = fake.sent(connection.id)[0]
        assert "ADT^A04" in text_sent and "Casey" in text_sent and "PARTNER" in text_sent

        # A change refused by the partner fails at once with its words.
        fake.refuse_next.add(connection.id)
        await contacts.change(
            TENANT, OWNER, added.contact.id, replace(added.contact, first_name="Kasey")
        )
        await service.send_due(TENANT)
        changed = next(
            m
            for m in (await service.outbound(TENANT, connection_id=connection.id))[0]
            if m.kind == "hl7.adt.a08"
        )
        assert changed.status == "failed" and changed.ack_code == "AR"
        assert "AR" in changed.status_reason

        # No answer: tried again later.
        fake.fail_next.add(connection.id)
        result = await service.add_result(
            TENANT,
            OWNER,
            added.contact.id,
            ResultFacts(
                "",
                "",
                "",
                "SPO2",
                "Oximetry",
                "final",
                datetime(2026, 12, 2, 22, 0, tzinfo=UTC),
                None,
                (Observation("MIN", "Lowest saturation", "90", units="%"),),
            ),
        )
        oru = next(
            m
            for m in (await service.outbound(TENANT, connection_id=connection.id))[0]
            if m.kind == "hl7.oru.r01"
        )
        assert oru.record_id == result.id
        await service.send_due(TENANT)
        waiting = await service.outbound_message(TENANT, oru.id)
        assert waiting.status == "queued" and waiting.attempts == 1
        assert "did not answer" in waiting.last_error

        with pytest.raises(NotFoundError):
            await service.outbound_message(OTHER, oru.id)
        await session.commit()
