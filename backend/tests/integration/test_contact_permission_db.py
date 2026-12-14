# pyright: reportPrivateUsage=false
"""Contact permission against PostgreSQL (t_0090): consent events are kept with their
address sealed and are never deleted or changed but for one revocation; a STOP is kept as
a consent event and the send gate keeps why a message went; over HTTP a member records and
revokes consent and reads the answer, and only an administrator who confirms the
organization's legal review switches on outbound contact to people who did not ask, which
is written to the audit log. A fake provider sends nothing. All names are invented."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from test_outreach_send_db import TENANT, _tenants

from connect.composition.contacts.wiring import contact_service
from connect.composition.messaging.wiring import consent_service, messaging_service
from connect.hosts.api.app import create_app
from connect.modules.contacts.domain.consent_events import OUTBOUND_WORDING_VERSION, NewConsent
from connect.modules.contacts.domain.people import ChannelConsent, Person
from connect.modules.messaging.domain.messages import Outgoing
from connect.modules.messaging.tests.fakes import FakeProvider
from connect.platform.persistence.engine import dispose_engine
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

# 15:00 UTC: 10:00 in New York, outside the quiet hours.
NOW = datetime(2026, 11, 23, 15, 0, tzinfo=UTC)
OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")
PHONE = "5550100142"


def _out(contact_id: UUID, key: str, **changes: Any) -> Outgoing:
    values: dict[str, Any] = {
        "tenant_id": TENANT,
        "channel": "text",
        "contact_id": contact_id,
        "address": PHONE,
        "body": "Your order is ready. Reply STOP to stop.",
        "purpose": "care",
        "module": "testing",
        "idempotency_key": key,
    }
    values.update(changes)
    return Outgoing(**values)


@pytest.mark.isolation
async def test_events_are_kept_a_stop_is_recorded_and_a_send_keeps_why(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    provider = FakeProvider()
    async with tenant_dbs.session(TENANT) as session:
        added = await contact_service(session).add(
            TENANT, OWNER, Person(UUID(int=0), TENANT, "Testa", "Sampleton", NOW, NOW)
        )
        assert added.contact is not None
        patient = added.contact.id
        await contact_service(session).save_consent(
            TENANT, patient, ChannelConsent(text=True, phone=PHONE)
        )
        consent = consent_service(session)
        lead = await consent.record(
            TENANT,
            patient,
            NewConsent(
                channel="text",
                purpose="acquisition",
                source="meta_lead_form",
                given_at=NOW,
                wording_text="I agree to be texted about joining.",
                wording_version="lead-v1",
                address=PHONE,
                organization="Example Supply",
            ),
            by=OWNER,
        )
        messaging = messaging_service(session, (provider, provider), now=lambda: NOW)
        sent = await messaging.send(_out(patient, "k1"))
        assert sent.allowed_why == "the contact's consent to text on the contact record"
        lead_text = await messaging.send(
            _out(patient, "k2", purpose="marketing", consent_purpose="acquisition")
        )
        assert lead_text.allowed_why.startswith("consent to text for acquisition")
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        raw = (
            await session.execute(
                text(
                    "SELECT address_sealed, organization FROM contacts_consent_events"
                    " WHERE id = :id"
                ),
                {"id": lead.id},
            )
        ).one()
        assert raw.address_sealed is not None and PHONE.encode() not in bytes(raw.address_sealed)
        assert raw.organization == "Example Supply"
        [event] = await consent_service(session).events(TENANT, patient)
        assert event.address == PHONE
        messaging = messaging_service(session, (provider, provider), now=lambda: NOW)
        stored = await messaging.existing(TENANT, lead_text.id)
        assert stored.allowed_why == lead_text.allowed_why
        assert stored.consent_purpose == "acquisition"
        # A STOP turns the text consent off as before and is kept as a consent event.
        reply = await messaging.receive(TENANT, channel="text", address=PHONE, body="STOP")
        assert reply.keyword == "stop"
        events = await consent_service(session).events(TENANT, patient)
        stop = next(one for one in events if one.action == "revoked")
        assert (stop.purpose, stop.source) == ("all", "text_reply")
        assert next(one for one in events if one.id == lead.id).revoked_how == "text_reply"
        after = await messaging.send(
            _out(patient, "k3", purpose="marketing", consent_purpose="acquisition")
        )
        assert after.status == "blocked" and after.allowed_why == ""
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        with pytest.raises(DBAPIError, match="never deleted"):
            await session.execute(
                text("DELETE FROM contacts_consent_events WHERE id = :id"), {"id": lead.id}
            )
        await session.rollback()
    async with tenant_dbs.session(TENANT) as session:
        with pytest.raises(DBAPIError, match="revoked once"):
            await session.execute(
                text("UPDATE contacts_consent_events SET revoked_how = 'staff' WHERE id = :id"),
                {"id": lead.id},
            )
        await session.rollback()
    async with tenant_dbs.session(TENANT) as session:
        with pytest.raises(DBAPIError, match="not changed"):
            await session.execute(
                text("UPDATE contacts_consent_events SET wording_version = 'x' WHERE id = :id"),
                {"id": lead.id},
            )
        await session.rollback()


class Rig:
    def __init__(self, client: TestClient, tenant_dbs: TenantDatabases) -> None:
        self.client = client
        self.tenant_dbs = tenant_dbs

    def call(self, who: UUID, method: str, path: str, body: Any = None) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(who),
            "x-connect-dev-email": f"{who.hex[:12]}@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }
        return self.client.request(
            method, f"/api/v1/tenants/{TENANT}/contacts{path}", json=body, headers=headers
        )

    def audit_actions(self) -> list[str]:
        engine = create_engine(self.tenant_dbs.url(TENANT, admin=True), poolclass=pool.NullPool)
        try:
            with engine.connect() as connection:
                return list(
                    connection.execute(
                        text("SELECT action FROM audit_entry ORDER BY chain_seq")
                    ).scalars()
                )
        finally:
            engine.dispose()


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
        yield Rig(TestClient(app), tenant_dbs)
    finally:
        dispose_engine()


@pytest.mark.isolation
def test_consent_over_http_and_the_outbound_switch(rig: Rig) -> None:
    body = {"first_name": "Testa", "last_name": "Sampleton", "dob": "1950-01-02"}
    contact = rig.call(MEMBER, "POST", "", body).json()["contact"]["id"]
    recorded = rig.call(
        MEMBER,
        "POST",
        f"/{contact}/consent-events",
        {
            "channel": "email",
            "purpose": "order_updates",
            "source": "portal",
            "given_at": "2026-11-20T10:00:00Z",
            "wording_version": "portal-v2",
            "address": "testa@example.test",
        },
    )
    assert recorded.status_code == 200, recorded.text
    event = recorded.json()
    assert event["active"] and event["address"] == "testa@example.test"
    assert rig.call(MEMBER, "GET", f"/{contact}").json()["consent"]["email"] is True
    listed = rig.call(MEMBER, "GET", f"/{contact}/consent-events").json()["events"]
    assert [one["id"] for one in listed] == [event["id"]]
    answer = rig.call(
        MEMBER, "GET", f"/{contact}/contact-permission?channel=email&purpose=order_updates"
    ).json()["verdicts"]
    assert answer[0]["allowed"] and answer[0]["consent_event_id"] == event["id"]
    matrix = rig.call(MEMBER, "GET", f"/{contact}/contact-permission").json()["verdicts"]
    assert len(matrix) == 12
    revoked = rig.call(
        MEMBER, "POST", f"/{contact}/consent-events/{event['id']}/revoke", {"how": "phone"}
    )
    assert revoked.status_code == 200 and revoked.json()["revoked_how"] == "phone"
    again = rig.call(
        MEMBER, "GET", f"/{contact}/contact-permission?channel=email&purpose=order_updates"
    ).json()["verdicts"][0]
    assert not again["allowed"] and again["rule"] == "revoked"
    # Call consent recorded on the contact is kept in the history too.
    rig.call(MEMBER, "PUT", f"/{contact}/consent/call", {"call": True})
    voice = [
        one
        for one in rig.call(MEMBER, "GET", f"/{contact}/consent-events").json()["events"]
        if one["channel"] == "voice"
    ]
    assert len(voice) == 1 and voice[0]["source"] == "staff"

    setting = rig.call(MEMBER, "GET", "/outbound-setting").json()
    assert setting["unasked_outbound"] is False
    assert setting["current_wording_version"] == OUTBOUND_WORDING_VERSION
    on = {
        "unasked_outbound": True,
        "legal_review_confirmed": True,
        "wording_version": OUTBOUND_WORDING_VERSION,
    }
    assert rig.call(MEMBER, "PUT", "/outbound-setting", on).status_code == 403
    unconfirmed = rig.call(
        OWNER, "PUT", "/outbound-setting", {**on, "legal_review_confirmed": False}
    )
    assert unconfirmed.status_code == 400, unconfirmed.text
    switched = rig.call(OWNER, "PUT", "/outbound-setting", on)
    assert switched.status_code == 200, switched.text
    saved = switched.json()
    assert saved["unasked_outbound"] and saved["confirmed_by"] == str(OWNER)
    assert saved["confirmed_by_email"] == f"{OWNER.hex[:12]}@example.test"
    lead = rig.call(
        MEMBER, "GET", f"/{contact}/contact-permission?channel=text&purpose=acquisition"
    ).json()["verdicts"][0]
    assert lead["allowed"] and lead["rule"] == "unasked_outbound"
    off = rig.call(OWNER, "PUT", "/outbound-setting", {"unasked_outbound": False})
    assert off.status_code == 200 and off.json()["unasked_outbound"] is False
    actions = rig.audit_actions()
    assert actions[-2:] == ["contacts.outbound_unasked.on", "contacts.outbound_unasked.off"]
