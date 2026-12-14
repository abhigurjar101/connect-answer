"""The patient portal against PostgreSQL, wired to the real contacts, messaging (the local
outbox), work queue and links: a patient signs in by code, a caregiver linked as the
responsible party of two patients sees both, nothing is found in another organization, a
staff invitation sends a one-use link through messaging, a request raises a "Needs you"
item and an approved change of details is saved to the contact, and the database keeps
only hashes and fingerprints. All people are invented."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_send_db import OTHER, TENANT, _tenants  # pyright: ignore[reportPrivateUsage]

from connect.composition.contacts.wiring import contact_service
from connect.composition.portal.wiring import build_portal_runtime
from connect.composition.workqueue.wiring import workqueue_service
from connect.integrations.captcha.fake import FAKE_PASS
from connect.modules.contacts.domain.people import ChannelConsent
from connect.modules.contacts.domain.people import Person as ContactPerson
from connect.modules.portal.domain.links import token_hash
from connect.platform.common.errors import UnauthorizedError
from connect.platform.config.settings import Settings
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 2, 15, 0, tzinfo=UTC)
CALLER = "198.51.100.4"
ADDRESS = {"address": "1 Sample St", "city": "Springfield", "state": "IL", "zip": "62701"}


async def _person(session: AsyncSession, first: str, dob: str = "", **values: Any) -> UUID:
    added = await contact_service(session).add(
        TENANT, OWNER, ContactPerson(uuid4(), TENANT, first, "Fixture", NOW, NOW, dob=dob, **values)
    )
    assert added.contact is not None
    return added.contact.id


@pytest.mark.isolation
async def test_sign_in_caregiver_invite_and_request(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    runtime = build_portal_runtime(Settings(env="local", anthropic_api_key=""))
    async with tenant_dbs.session(TENANT) as session:
        riley = await _person(session, "Riley", "1950-03-04", mobile="5550100111")
        jordan = await _person(session, "Jordan", "1952-07-08")
        casey = await _person(session, "Casey", email="casey@example.test")
        contacts = contact_service(session)
        for patient in (riley, jordan):
            await contacts.add_link(TENANT, OWNER, patient, casey, "RP")
        await contacts.save_consent(TENANT, riley, ChannelConsent(text=True, phone="5550100111"))
        staff = runtime.staff(session)
        await staff.save_settings(TENANT, OWNER, everyone=False, document_kinds=[])
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        sign_in = runtime.sign_in(session)
        # Nobody may sign in yet: the same answer, and no code goes.
        quiet = await sign_in.start(
            TENANT,
            kind="text",
            address="5550100111",
            dob="1950-03-04",
            captcha=FAKE_PASS,
            caller=CALLER,
        )
        assert quiet.local_code == ""
        staff = runtime.staff(session)
        await staff.set_access(TENANT, OWNER, riley, True)
        await staff.set_access(TENANT, OWNER, jordan, True)
        started = await sign_in.start(
            TENANT,
            kind="text",
            address="(555) 010-0111",
            dob="1950-03-04",
            captcha=FAKE_PASS,
            caller=CALLER,
        )
        assert started.local_code
        signed = await sign_in.verify(
            TENANT, started.challenge_id, code=started.local_code, caller=CALLER
        )
        assert signed.session.contact_ids == (riley,)
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        sign_in = runtime.sign_in(session)
        found = await sign_in.session(TENANT, signed.token)
        assert found.contact_id == riley
        carer = await sign_in.start(
            TENANT,
            kind="email",
            address="Casey@example.test",
            dob="1952-07-08",
            captcha=FAKE_PASS,
            caller=CALLER,
        )
        assert carer.local_code
        cared = await sign_in.verify(
            TENANT, carer.challenge_id, code=carer.local_code, caller=CALLER
        )
        assert set(cared.session.contact_ids) == {riley, jordan}
        assert cared.session.contact_id is None
        portal = runtime.patient(session)
        chosen = await sign_in.choose(TENANT, cared.token, jordan)
        asked = await portal.ask(chosen, "details", {"mobile": "5550100222", **ADDRESS})
        assert asked.work_item_id is not None
        assert await portal.orders(chosen) == []
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        staff = runtime.staff(session)
        item = await workqueue_service(session).get_item(TENANT, asked.work_item_id)
        assert item is not None and item.state == "open" and item.source == "portal"
        one = await staff.request(TENANT, asked.id)
        assert one.values == {"mobile": "5550100222", **ADDRESS}
        await staff.decide(TENANT, OWNER, asked.id, approve=True, reason="")
        changed = await contact_service(session).existing(TENANT, jordan)
        assert (changed.mobile, changed.city) == ("5550100222", "Springfield")
        item = await workqueue_service(session).get_item(TENANT, asked.work_item_id)
        assert item is not None and item.state == "resolved"

        issued = await staff.invite(TENANT, OWNER, riley, channel="text", days=3)
        view = await staff.view(TENANT, riley)
        assert view.links[0].id == issued.link.id and view.last_sign_in_at is not None
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        sign_in = runtime.sign_in(session)
        invited = await sign_in.start_from_invite(
            TENANT, token=issued.token, dob="1950-03-04", captcha=FAKE_PASS, caller=CALLER
        )
        await sign_in.verify(TENANT, invited.challenge_id, code=invited.local_code, caller=CALLER)
        await session.commit()

    # What the database keeps: hashes and fingerprints, never a phone, an email or a code.
    async with tenant_dbs.session(TENANT, admin=True) as session:
        stored = await session.scalar(
            text("SELECT token_hash FROM secure_links WHERE id = :id"), {"id": issued.link.id}
        )
        assert bytes(stored) == token_hash(issued.token)
        used = await session.scalar(
            text("SELECT used_at FROM secure_links WHERE id = :id"), {"id": issued.link.id}
        )
        assert used is not None
        dump = await session.scalar(
            text("SELECT string_agg(encode(address_lookup, 'escape'), '') FROM portal_accounts")
        )
        assert "5550100111" not in (dump or "")
        sealed = await session.scalar(
            text("SELECT values_sealed FROM portal_change_requests WHERE id = :id"),
            {"id": asked.id},
        )
        assert b"Springfield" not in bytes(sealed)
        with pytest.raises(DBAPIError):
            await session.execute(
                text(
                    "INSERT INTO secure_links (id, tenant_id, purpose, contact_id, record_type,"
                    " record_id, token_hash, created_at, expires_at) VALUES (:id, :t, 'bad',"
                    " :c, 'contact', :c, :h, now(), now() + interval '1 day')"
                ),
                {"id": uuid4(), "t": TENANT, "c": riley, "h": b"x" * 32},
            )

    # Another organization knows none of it.
    async with tenant_dbs.session(OTHER) as session:
        with pytest.raises(UnauthorizedError):
            await runtime.sign_in(session).session(OTHER, signed.token)
