"""The referral portal against PostgreSQL, wired as the API wires it: staff invite a
referral source at a directory facility, the source signs in with a code, registers a
patient with a file, and the registration waits for Intake. The database keeps only hashes
and fingerprints of codes, tokens and typed emails, and the registration sealed; another
organization knows none of it. All people are invented."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from test_outreach_send_db import OTHER, TENANT, _tenants  # pyright: ignore[reportPrivateUsage]

from connect.composition.directory.wiring import directory_service
from connect.composition.portal.referral import build_referral_runtime
from connect.integrations.captcha.fake import FAKE_PASS
from connect.modules.directory.domain.entries import Place
from connect.modules.intake.application.referral_portal import UploadedFile
from connect.modules.intake.domain.referral_portal import PatientEntry
from connect.modules.intake.infrastructure.referral_portal_repository import SqlReferralStore
from connect.platform.common.errors import UnauthorizedError
from connect.platform.config.settings import Settings
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)
CALLER = "198.51.100.4"
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


class Files:
    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}

    async def put(self, *, key: str, data: bytes, content_type: str) -> str:
        self.data[key] = data
        return key

    async def get(self, *, key: str) -> bytes:
        return self.data[key]


@pytest.mark.isolation
async def test_invite_sign_in_register_and_what_is_kept(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    files = Files()
    # On a developer's machine sending is held, and the code comes back to the page.
    runtime = build_referral_runtime(Settings(env="local", anthropic_api_key=""), files)
    async with tenant_dbs.session(TENANT) as session:
        place = await directory_service(session).add_place(
            TENANT,
            OWNER,
            Place(uuid4(), TENANT, "Sample General Hospital", NOW, NOW, city="Faketown"),
        )
        staff = runtime.staff(session)
        await staff.save_settings(TENANT, OWNER, enabled=True, welcome="Hello")
        user = await staff.invite(
            TENANT,
            OWNER,
            place_id=place.id,
            first_name="Jamie",
            last_name="Navigator",
            email="Nurse.Sample@Hospital.example",
        )
        assert user.email == "nurse.sample@hospital.example"
        found = await staff.facilities(TENANT, "general")
        assert [f.name for f in found] == ["Sample General Hospital"]
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        sign_in = runtime.sign_in(session)
        quiet = await sign_in.start(
            TENANT, email="stranger@example.test", captcha=FAKE_PASS, caller=CALLER
        )
        assert quiet.local_code == ""
        started = await sign_in.start(
            TENANT, email="nurse.sample@hospital.example", captcha=FAKE_PASS, caller=CALLER
        )
        assert started.local_code
        signed = await sign_in.verify(
            TENANT, started.challenge_id, code=started.local_code, caller=CALLER
        )
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        _, me = await runtime.sign_in(session).session(TENANT, signed.token)
        assert me.status == "active"
        view = await runtime.desk(session).submit(
            TENANT,
            me,
            patient=PatientEntry(
                first_name="Testa",
                last_name="Sampleton",
                dob="1957-03-04",
                needed="Oxygen at home",
            ),
            branch_id=None,
            service="Oxygen",
            files=[UploadedFile("Sampleton order.pdf", "order", "application/pdf", PDF)],
        )
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        store = SqlReferralStore(session)
        waiting = await store.waiting(TENANT, 10)
        assert [s.id for s in waiting] == [view.submission.id]
        kept = waiting[0]
        assert kept.patient.last_name == "Sampleton"
        assert kept.files[0].name == "Sampleton order.pdf"
        assert files.data[kept.files[0].storage_key] == PDF
        listed, total = await runtime.staff(session).submissions(TENANT)
        assert total == 1 and listed[0].sent_by == "Jamie Navigator"
        assert listed[0].facility == "Sample General Hospital"
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = await session.scalar(
            text("SELECT details_sealed FROM referral_submissions WHERE id = :id"),
            {"id": view.submission.id},
        )
        assert b"Sampleton" not in bytes(sealed)
        events = await session.scalar(
            text(
                "SELECT string_agg(encode(address_lookup, 'escape'), '')"
                " FROM referral_sign_in_events"
            )
        )
        assert "stranger" not in (events or "")
        token = await session.scalar(text("SELECT count(*) FROM referral_sessions"))
        assert token == 1
        with pytest.raises(DBAPIError):
            await session.execute(
                text(
                    "INSERT INTO referral_users (id, tenant_id, place_id, first_name, last_name,"
                    " email, status, created_at) VALUES (:id, :t, :p, 'A', 'B',"
                    " 'nurse.sample@hospital.example', 'invited', now())"
                ),
                {"id": uuid4(), "t": TENANT, "p": place.id},
            )

    async with tenant_dbs.session(OTHER) as session:
        with pytest.raises(UnauthorizedError):
            await runtime.sign_in(session).session(OTHER, signed.token)
