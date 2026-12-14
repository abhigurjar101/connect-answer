# pyright: reportPrivateUsage=false
"""Templates, mailboxes and the integration log on PostgreSQL (t_0082, pl_0008).

The template library keeps every version and one default per use; a letter is filled from
a real contact's record and printed; a mailbox is kept with its last check and is never
another organization's; the integration log is written by the writer's queue, read by one
organization only (staff see all), and pruned by each organization's keep days. All
names are invented; no outside service is called (the mailbox probe is the local fake).
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.contacts.wiring import contact_service
from connect.composition.messaging.library import library_service
from connect.integrations.email.mailbox_probe import FakeMailboxProbe
from connect.integrations.ports import OutsideCall
from connect.modules.contacts.domain.people import Person
from connect.modules.integrations.application.call_log import CallLogService
from connect.modules.integrations.application.mailboxes import MailboxService
from connect.modules.integrations.domain.call_log import CallFilter
from connect.modules.integrations.infrastructure.call_log import CallLogWriter, SqlCallLog
from connect.modules.integrations.infrastructure.mailbox_store import SqlMailboxStore
from connect.modules.messaging.application.library import TemplateDraft
from connect.platform.persistence.databases import shared_engine
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

PERSON = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


async def test_library_versions_defaults_and_a_letter_from_a_record(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        added = await contact_service(session).add(
            TENANT,
            PERSON,
            Person(
                id=uuid4(),
                tenant_id=TENANT,
                first_name="Robin",
                last_name="Example",
                created_at=NOW,
                updated_at=NOW,
                dob="1960-01-02",
                address="12 Made Up Lane",
                city="Springfield",
                state="IL",
                zip="62702",
            ),
        )
        assert added.contact is not None
        library = library_service(session)
        letter = await library.add(
            TENANT,
            TemplateDraft(
                "letter", "letter", "Welcome", "Dear {first_name},\nBorn {date_of_birth}.", "Hi"
            ),
            by=PERSON,
        )
        changed = await library.change(
            TENANT, letter.id, name="Welcome", body="Dear {full_name}.", title="Hi", by=PERSON
        )
        assert changed.version == 2
        greeting = await library.add(
            TENANT, TemplateDraft("voice", "greeting", "Main", "Hello."), by=PERSON
        )
        other = await library.add(
            TENANT, TemplateDraft("voice", "greeting", "Second", "Hi there."), by=PERSON
        )
        await library.make_default(TENANT, greeting.id, by=PERSON)
        await library.make_default(TENANT, other.id, by=PERSON)
        await session.commit()

        assert [v.version for v in await library.versions(TENANT, letter.id)] == [2, 1]
        assert await library.voice_words(TENANT, "greeting", {}) == "Hi there."
        _template, data = await library.letter(TENANT, letter.id, added.contact.id, None, by=PERSON)
        assert data.startswith(b"%PDF") and b"Dear Robin Example." in data
        await session.commit()

    async with tenant_dbs.session(OTHER) as session:
        assert await library_service(session).list(OTHER) == []


async def test_mailboxes_keep_their_last_check(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        service = MailboxService(
            SqlMailboxStore(session), FakeMailboxProbe(), lambda _t, _a: True, now=lambda: NOW
        )
        added = await service.add(
            TENANT, purpose="fax", address="faxes@example.test", folder="Faxes", by=PERSON
        )
        await service.check(TENANT, added.id)
        await service.switch(TENANT, added.id, enabled=True, by=PERSON)
        await session.commit()
        [found] = await service.list(TENANT)
        assert (found.enabled, found.check_state, found.checked_at) == (True, "ok", NOW)
        assert found.folders == ("Inbox", "Faxes", "Referrals")
    async with tenant_dbs.session(OTHER) as session:
        assert await SqlMailboxStore(session).get(OTHER, added.id) is None


def _call(tenant: UUID | None, vendor: str, at: datetime, outcome: str = "ok") -> OutsideCall:
    return OutsideCall(
        id=uuid4(),
        called_at=at,
        vendor=vendor,
        operation="mail.read",
        outcome=outcome,  # type: ignore[arg-type]
        duration_ms=12,
        tenant_id=tenant,
        correlation_id="req-1",
        status_code=200 if outcome == "ok" else 503,
        error_kind="" if outcome == "ok" else "ServiceUnavailableError",
    )


async def test_the_log_is_written_read_by_one_organization_and_pruned(
    database_urls: DatabaseUrls, platform_engine: Engine, clean_database: None
) -> None:
    engine = shared_engine(database_urls.platform_app, null_pool=True)
    mine, theirs = uuid4(), uuid4()

    def session() -> AsyncSession:
        return AsyncSession(engine, expire_on_commit=False)

    try:
        writer = CallLogWriter(session)
        writer.record(_call(mine, "microsoft_graph", NOW))
        writer.record(_call(mine, "twilio", NOW - timedelta(days=10), "failed"))
        writer.record(_call(mine, "twilio", NOW - timedelta(days=40)))
        writer.record(_call(theirs, "vapi", NOW - timedelta(days=40)))
        assert await writer.flush() == 4 and writer.waiting == 0

        async with session() as one:
            service = CallLogService(SqlCallLog(one), now=lambda: NOW)
            page = await service.page(mine, CallFilter(), offset=0, limit=50)
            assert page.total == 3 and page.vendors == ["microsoft_graph", "twilio"]
            assert page.rows[0].vendor == "microsoft_graph"
            failed = await service.page(mine, CallFilter(outcome="failed"), offset=0, limit=50)
            assert [r.error_kind for r in failed.rows] == ["ServiceUnavailableError"]
            every = await service.every_page(None, CallFilter(vendor="vapi"), offset=0, limit=5)
            assert every.total >= 1
            await service.save_settings(theirs, 90, by=PERSON)
            await one.commit()
            assert await service.prune() >= 1
            await one.commit()
            left = await service.page(mine, CallFilter(), offset=0, limit=50)
            assert left.total == 2
            kept = await service.page(theirs, CallFilter(), offset=0, limit=50)
            assert kept.total == 1
    finally:
        await engine.dispose()
        with platform_engine.begin() as connection:
            for table in ("integration_call_log", "integration_log_settings"):
                connection.execute(
                    text(f"DELETE FROM {table} WHERE tenant_id IN (:a, :b)"),
                    {"a": mine, "b": theirs},
                )
