# pyright: reportPrivateUsage=false
"""Managing documents and the fax rotation against PostgreSQL (t_0079): the upload
settings, the words index searched with full-text search, a move with its history, a zip
that only its maker opens, a crop kept as a document version, and the rotation giving a
waiting fax to the person on shift and taking it back. All names and numbers are invented."""

import io
import zipfile
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from itertools import count as counter
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_intake_db import _fax, _hire
from test_intake_identity_db import _person
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.documents.wiring import document_service
from connect.composition.intake.wiring import intake_store
from connect.composition.workqueue.rotations import INTAKE_FAX_QUEUE, IntakeFaxQueue, _Members
from connect.modules.documents.application.service import NewFile
from connect.modules.documents.domain.manage import DocumentQuery
from connect.modules.documents.tests.fakes import MemoryFileStore
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.tests.fakes import World
from connect.modules.workqueue.application.rotation import RotationService
from connect.modules.workqueue.infrastructure.rotation_repository import SqlRotationStore
from connect.platform.common.errors import NotFoundError
from connect.platform.security.catalog import INTAKE_ORDERS
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

USER = UUID("33333333-3333-4333-8333-333333333333")
SOMEONE = UUID("33333333-3333-4333-8333-333333333334")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
OTHER_PERSON = UUID("66666666-6666-4666-8666-666666666662")
# A Wednesday, 10:00 in New York.
WEDNESDAY_10 = datetime(2026, 12, 2, 15, 0, tzinfo=UTC)


async def test_settings_search_move_and_zip_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    files = MemoryFileStore()
    async with tenant_dbs.session(TENANT) as session:
        documents = document_service(session, files)
        saved = await documents.save_upload_settings(
            TENANT,
            USER,
            max_mb=5,
            content_types=["application/pdf", "text/plain"],
            max_files=3,
            notify_order_documents=False,
            bundle_hours=2,
        )
        again = await documents.save_upload_settings(
            TENANT,
            USER,
            max_mb=6,
            content_types=["text/plain"],
            max_files=3,
            notify_order_documents=False,
            bundle_hours=2,
        )
        assert (saved.max_mb, again.max_mb) == (5, 6)
        kept = await documents.upload_files(
            TENANT,
            USER,
            owner_type="contact",
            owner_id=PERSON,
            files=[
                NewFile("CN", "Chart notes", "text/plain", b"Walker ordered after the visit"),
                NewFile("CN", "Other notes", "text/plain", b"Seen for a follow up"),
            ],
        )
        await session.commit()
    notes, other = kept
    async with tenant_dbs.session(TENANT) as session:
        documents = document_service(session, files)
        settings = await documents.upload_settings(TENANT)
        assert (settings.max_mb, set(settings.content_types)) == (6, {"text/plain"})
        hits, total = await documents.search(TENANT, DocumentQuery(words="walker visit"))
        assert total == 1 and hits[0].document.id == notes.id and hits[0].pages == (1,)
        hits, total = await documents.search(TENANT, DocumentQuery(words="walker follow"))
        assert total == 0
        hits, total = await documents.search(TENANT, DocumentQuery(title="other"))
        assert [h.document.id for h in hits] == [other.id]
        moved = await documents.move(
            TENANT,
            USER,
            notes.id,
            owner_type="contact",
            owner_id=OTHER_PERSON,
            note="Filed on the wrong patient",
        )
        assert moved.owner_id == OTHER_PERSON
        [entry] = await documents.document_history(TENANT, notes.id)
        assert (entry.action, entry.from_owner_id, entry.to_owner_id) == (
            "moved",
            PERSON,
            OTHER_PERSON,
        )
        bundle = await documents.bundle(TENANT, USER, [notes.id, other.id])
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        documents = document_service(session, files)
        data = await documents.bundle_file(TENANT, USER, bundle.id)
        assert len(zipfile.ZipFile(io.BytesIO(data)).namelist()) == 2
        with pytest.raises(NotFoundError):
            await documents.bundle_file(TENANT, SOMEONE, bundle.id)
    async with tenant_dbs.session(OTHER) as session:
        documents = document_service(session, files)
        assert (await documents.search(OTHER, DocumentQuery(words="walker")))[1] == 0
        with pytest.raises(NotFoundError):
            await documents.bundle_file(OTHER, USER, bundle.id)


async def test_a_crop_is_kept_as_a_document_version(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    from connect.integrations.documents.pages import DocumentPages
    from connect.modules.intake.application.desk import Actor
    from connect.modules.intake.tests.test_page_tools import NO_NAME, PdfWords, pdf_of

    _tenants(admin_engine, tenant_dbs)
    world = World()
    pages = DocumentPages()
    world.outside = replace(
        world.outside, words=PdfWords(), pages=pages, editor=pages, second_reads_words=True
    )
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        fax = await engine.receive(
            TENANT,
            data=pdf_of(NO_NAME),
            content_type="application/pdf",
            source="upload",
            sender="t",
        )
        tools = PageTools(intake_store(session), engine, world.outside, now=lambda: world.clock)
        await tools.crop(
            TENANT, Actor(USER, administrator=True), fax.id, page=1, box=(0.0, 0.0, 0.5, 0.5)
        )
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        versions = await document_service(session, MemoryFileStore()).history(TENANT, fax.id)
        assert [(v.number, v.action) for v in versions] == [(1, "received"), (2, "crop")]


async def test_the_rotation_gives_a_waiting_fax_and_takes_it_back(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    worker = await _person(tenant_dbs, "member", {INTAKE_ORDERS: 2})
    stranger = UUID("99999999-9999-4999-8999-999999999999")
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        case = await _fax(engine, TENANT)
        await session.commit()

    ticks = counter()

    def rotation(session: object) -> RotationService:
        assert hasattr(session, "execute")
        return RotationService(
            SqlRotationStore(session),  # pyright: ignore[reportArgumentType]
            _Members(session),  # pyright: ignore[reportArgumentType]
            {INTAKE_FAX_QUEUE: IntakeFaxQueue(session)},  # pyright: ignore[reportArgumentType]
            # A second later at each call, so the log keeps its order.
            now=lambda: WEDNESDAY_10 + timedelta(seconds=next(ticks)),
        )

    async with tenant_dbs.session(TENANT) as session:
        service = rotation(session)
        from connect.platform.common.errors import ValidationError

        with pytest.raises(ValidationError):
            await service.save_shift(
                TENANT,
                USER,
                INTAKE_FAX_QUEUE,
                user_id=stranger,
                days=[1, 2, 3, 4, 5],
                starts=time(8),
                ends=time(17),
                active=True,
            )
        first = await service.save_shift(
            TENANT,
            USER,
            INTAKE_FAX_QUEUE,
            user_id=worker,
            days=[1, 2, 3, 4, 5],
            starts=time(8),
            ends=time(16),
            active=True,
        )
        second = await service.save_shift(
            TENANT,
            USER,
            INTAKE_FAX_QUEUE,
            user_id=worker,
            days=[1, 2, 3, 4, 5],
            starts=time(8),
            ends=time(17),
            active=True,
        )
        assert first.id == second.id
        started = await service.start(
            TENANT, USER, INTAKE_FAX_QUEUE, time_zone="America/New_York", give_waiting=True
        )
        assert started.given == 1
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        fax = await intake_store(session).get_fax(TENANT, case.fax_id)
        assert fax is not None and fax.assigned_to == worker
        stopped = await rotation(session).stop(TENANT, USER, INTAKE_FAX_QUEUE, take_back=True)
        assert stopped.taken_back == 1
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        fax = await intake_store(session).get_fax(TENANT, case.fax_id)
        assert fax is not None and fax.assigned_to is None
        actions = [e.action for e in await rotation(session).log(TENANT, INTAKE_FAX_QUEUE)]
        assert actions == [
            "stopped",
            "released",
            "assigned",
            "started",
            "shift_saved",
            "shift_saved",
        ]
        count = (await session.execute(text("SELECT count(*) FROM workqueue_shifts"))).scalar_one()
        assert count == 1
