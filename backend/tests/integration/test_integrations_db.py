# pyright: reportPrivateUsage=false
"""Integrations against PostgreSQL, wired to the real contacts, orders, documents and work
queue and the local fake of an outside system: a message received once, mapped by a
versioned field map and applied (a person added, a draft order and its file); the same
partner's person found again by its own id; a near match and a message with no map sent to
a person, resolved and rejected; the payload sealed; an order's status change queued for
the connection that sent the order in, sent, and tried again when the outside system does
not answer until it fails; and nothing found from another organization. All names and
numbers are invented."""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.contacts.wiring import contact_service
from connect.composition.integrations.wiring import integrations_with
from connect.composition.orders.wiring import order_service
from connect.composition.workqueue.wiring import workqueue_service
from connect.integrations.partners.fake import FakePartnerFeed
from connect.integrations.ports import PartnerFile, PartnerMessage
from connect.modules.integrations.application.service import ConnectionDraft
from connect.modules.integrations.domain.mapping import Rule
from connect.modules.orders.application.service import OrderDraft
from connect.platform.common.errors import NotFoundError, ValidationError
from connect.platform.common.time import utcnow
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
SENT = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)

RULES = [
    Rule("patient.id", "contact.external_id"),
    Rule("patient.first", "contact.first_name"),
    Rule("patient.last", "contact.last_name"),
    Rule("patient.birth", "contact.dob"),
    Rule("order.id", "order.external_id"),
    Rule("order.lines", "order.items"),
    Rule("file", "document.reference"),
    Rule("file_kind", "document.kind", default="OT"),
]


class MemoryFiles:
    def __init__(self) -> None:
        self.kept: dict[str, bytes] = {}

    async def put(self, *, key: str, data: bytes, content_type: str) -> str:
        self.kept[key] = data
        return key

    async def get(self, *, key: str) -> bytes:
        return self.kept[key]


def _message(
    external_id: str, payload: Mapping[str, object], kind: str = "referral"
) -> PartnerMessage:
    return PartnerMessage(kind=kind, external_id=external_id, payload=payload, at=SENT)


@pytest.mark.isolation
async def test_messages_in_are_applied_through_the_owner_modules(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    feed = FakePartnerFeed()
    files = MemoryFiles()
    async with tenant_dbs.session(TENANT) as session:
        service = integrations_with(session, {"fake": feed}, files)
        with pytest.raises(ValidationError, match="secret store"):
            await service.add_connection(
                TENANT,
                OWNER,
                ConnectionDraft(
                    "Fixture Health", "health_system", "both", settings={"sftp_password": "x"}
                ),
            )
        connection = await service.add_connection(
            TENANT,
            OWNER,
            ConnectionDraft(
                "Fixture Health",
                "health_system",
                "both",
                active=True,
                settings={"folder": "inbox"},
                secret_ref="fixture-health-sftp",
                subscriptions=["order.status"],
            ),
        )
        first = await service.add_map(TENANT, OWNER, connection.id, "referral", RULES[:4])
        current = await service.add_map(TENANT, OWNER, connection.id, "referral", RULES)
        assert (first.version, current.version) == (1, 2)
        assert len(await service.map_versions(TENANT, connection.id, "referral")) == 2

        key = str(connection.id)
        feed.put_file(key, "F-1", PartnerFile("referral.pdf", "application/pdf", b"%PDF-1.4 x"))
        referral = {
            "patient": {"id": "P-100", "first": "Riley", "last": "Fixture", "birth": "1961-02-03"},
            "order": {"id": "O-1", "lines": [{"code": "e0601", "quantity": 1}]},
            "file": "F-1",
        }
        feed.put(key, _message("M-1", referral))
        feed.put(key, _message("M-1", referral))
        assert await service.receive(TENANT) == 1

        found, total = await service.inbound(TENANT, q="m-1")
        assert total == 1
        applied = found[0]
        assert applied.status == "applied" and applied.map_version == 2
        assert set(applied.records) == {"contact", "order", "document"}
        contact_id = UUID(applied.records["contact"])
        order = await order_service(session).existing(TENANT, UUID(applied.records["order"]))
        assert order.contact_id == contact_id and order.status == "open"
        assert [i.code for i in order.items] == ["E0601"]
        assert len(files.kept) == 1
        history = await service.history(TENANT, "in", applied.id)
        assert [h.to_status for h in history] == ["received", "mapped", "applied"]

        # The same partner's person again, by its own id; the same order id is not added twice.
        feed.put(key, _message("M-2", {**referral, "file": ""}))
        assert await service.receive(TENANT) == 1
        again = (await service.inbound(TENANT, q="M-2"))[0][0]
        assert again.status == "applied"
        assert again.records["contact"] == str(contact_id)
        assert again.records["order"] == applied.records["order"]

        # A near match (same last name and birth date, another first name) waits for a person.
        near = {
            "patient": {"id": "P-200", "first": "Rylee", "last": "Fixture", "birth": "1961-02-03"}
        }
        feed.put(key, _message("M-3", near))
        # A kind with no field map waits for a person too.
        feed.put(key, _message("R-1", {"value": 7}, kind="result"))
        assert await service.receive(TENANT) == 2
        waiting, total = await service.inbound(TENANT, statuses=["needs_person"], sort="kind")
        assert total == 2
        by_kind = {m.kind: m for m in waiting}
        assert "same last name" in by_kind["referral"].status_reason
        assert "no field map" in by_kind["result"].status_reason
        work = workqueue_service(session)
        item_id = by_kind["referral"].work_item_id
        assert item_id is not None
        item = await work.get_item(TENANT, item_id)
        assert item is not None and item.state == "open" and item.source == "integrations"

        resolved = await service.resolve(
            TENANT, OWNER, by_kind["referral"].id, contact_id=contact_id
        )
        assert resolved.status == "applied" and resolved.records["contact"] == str(contact_id)
        settled = await work.get_item(TENANT, item_id)
        assert settled is not None and settled.state == "resolved"

        with pytest.raises(ValidationError, match="say why"):
            await service.reject_inbound(TENANT, OWNER, by_kind["result"].id, " ")
        rejected = await service.reject_inbound(
            TENANT, OWNER, by_kind["result"].id, "not a feed we take"
        )
        assert rejected.status == "rejected"

        # Exactly the same identifiers are a match, not a second person.
        twin = {
            "patient": {"id": "P-300", "first": "riley", "last": "FIXTURE", "birth": "1961-02-03"}
        }
        feed.put(key, _message("M-4", twin))
        await service.receive(TENANT)
        matched = (await service.inbound(TENANT, q="M-4"))[0][0]
        assert matched.status == "applied" and matched.records["contact"] == str(contact_id)
        people = await contact_service(session).candidates(
            TENANT, names=["Fixture"], dob="1961-02-03"
        )
        assert len(people) == 1

        with pytest.raises(NotFoundError):
            await service.inbound_message(OTHER, applied.id)
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = await session.scalar(
            text("SELECT payload_sealed FROM integrations_inbound WHERE external_id = 'M-1'")
        )
        assert sealed is not None and b"Riley" not in bytes(sealed)


@pytest.mark.isolation
async def test_an_order_status_change_is_sent_with_tries_and_outcomes(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    feed = FakePartnerFeed()
    clock = [utcnow()]
    async with tenant_dbs.session(TENANT) as session:
        service = integrations_with(session, {"fake": feed}, MemoryFiles(), now=lambda: clock[0])
        connection = await service.add_connection(
            TENANT,
            OWNER,
            ConnectionDraft(
                "Fixture Portal",
                "partner_portal",
                "both",
                active=True,
                subscriptions=["order.status"],
            ),
        )
        await service.add_map(TENANT, OWNER, connection.id, "referral", RULES[:6])
        key = str(connection.id)
        feed.put(
            key,
            _message(
                "M-1",
                {
                    "patient": {
                        "id": "P-1",
                        "first": "Sam",
                        "last": "Sample",
                        "birth": "1970-05-06",
                    },
                    "order": {"id": "PORT-77", "lines": [{"code": "A4604", "quantity": 2}]},
                },
            ),
        )
        await service.receive(TENANT)
        message = (await service.inbound(TENANT))[0][0]
        order_id = UUID(message.records["order"])
        orders = order_service(session)
        # An order the connection did not send in is not sent to it.
        other = await orders.add(
            TENANT, OWNER, OrderDraft(contact_id=UUID(message.records["contact"]), self_pay=True)
        )
        clock[0] = utcnow() + timedelta(minutes=1)
        await orders.move(TENANT, other.id, "on_hold", by=OWNER, run_checks=False, reason="wait")
        await orders.move(TENANT, order_id, "on_hold", by=OWNER, run_checks=False, reason="wait")
        queued, total = await service.outbound(TENANT)
        assert total == 1
        assert queued[0].payload["partner_order_id"] == "PORT-77"
        assert queued[0].payload["status"] == "on_hold"
        assert await service.send_due(TENANT) == 1
        sent = await service.outbound_message(TENANT, queued[0].id)
        assert sent.status == "sent" and sent.partner_reference.startswith("FAKE-")
        assert [m.payload["status"] for m in feed.sent(key)] == ["on_hold"]

        # The outside system does not answer: tried again later, then failed, then again.
        await orders.move(TENANT, order_id, "open", by=OWNER, run_checks=False, reason="go")
        clock[0] = utcnow() + timedelta(minutes=1)
        retry = (await service.outbound(TENANT, statuses=["queued"]))[0][0]
        for attempt in range(1, 6):
            feed.fail_next.add(key)
            assert await service.send_due(TENANT) == 0
            after = await service.outbound_message(TENANT, retry.id)
            assert after.attempts == attempt
            clock[0] = clock[0] + timedelta(hours=4)
        failed = await service.outbound_message(TENANT, retry.id)
        assert failed.status == "failed" and "did not answer" in failed.status_reason
        again = await service.retry_outbound(TENANT, OWNER, retry.id)
        assert again.status == "queued" and again.attempts == 0
        assert await service.send_due(TENANT) == 1
        history = await service.history(TENANT, "out", retry.id)
        assert [h.to_status for h in history] == ["queued", "failed", "queued", "sent"]
        await session.commit()
