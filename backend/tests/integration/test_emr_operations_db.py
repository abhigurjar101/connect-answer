# pyright: reportPrivateUsage=false
"""The order system's optional operations (GF16) against PostgreSQL, with the fake order
system and the real work queue: switches kept per organization and off by default, a
patient added once however often it is asked (also after a lost answer), a file on a
patient without an order, an operation the system does not offer raised once as a "Needs
you" item, the history kept with who and what, and nothing seen from another organization.
All names and numbers are invented."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.integrations.emr import NEEDS_PERSON, emr_service
from connect.composition.workqueue.wiring import workqueue_service
from connect.integrations.dme.fake_emr import FakeEmr
from connect.modules.integrations.application.emr import (
    Actor,
    DocumentAsk,
    PatientAsk,
    RecordRef,
)
from connect.modules.integrations.domain.emr import FieldRule
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

PERSON = UUID("33333333-3333-4333-8333-333333333333")
INTAKE = Actor(module="intake")


def _ask(record_id: UUID) -> PatientAsk:
    return PatientAsk(
        record=RecordRef("intake_case", record_id),
        first_name="Avery",
        last_name="Fixture",
        birth_date="1961-04-02",
        member_id="MBR0001",
        values={"patient.phone": "555-010-0000"},
    )


@pytest.mark.isolation
async def test_order_system_operations_are_kept_once_per_organization(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    fake = FakeEmr(
        [
            "orders.enter",
            "orders.read",
            "patients.search",
            "patients.create",
            "documents.to_patient",
        ]
    )
    case = uuid4()

    async with tenant_dbs.session(TENANT) as session:
        service = emr_service(session, fake)
        view = await service.describe(TENANT)
        assert view.enabled == () and "documents.to_order" not in view.offered
        off = await service.ensure_patient(TENANT, _ask(case), key="case:p", actor=INTAKE)
        assert off.state == "not_enabled" and fake.calls == []
        await service.set_enabled(
            TENANT, PERSON, ["patients.search", "patients.create", "documents.to_patient"]
        )
        await service.set_field_map(
            TENANT, PERSON, [FieldRule("patient.phone", "Phone", format="digits")]
        )
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        service = emr_service(session, fake)
        view = await service.describe(TENANT)
        assert view.enabled == ("patients.search", "patients.create", "documents.to_patient")
        assert [rule.target for rule in view.field_map] == ["Phone"]
        fake.lose_next_answer()
        lost = await service.ensure_patient(TENANT, _ask(case), key="case:p", actor=INTAKE)
        assert lost.state == "failed"
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        service = emr_service(session, fake)
        done = await service.ensure_patient(TENANT, _ask(case), key="case:p", actor=INTAKE)
        again = await service.ensure_patient(TENANT, _ask(case), key="case:p2", actor=INTAKE)
        assert done.done and again.already and again.external_id == done.external_id
        uploaded = await service.upload_document(
            TENANT,
            DocumentAsk(
                record=RecordRef("intake_document", uuid4()),
                patient=RecordRef("intake_case", case),
                name="prescription.pdf",
                content_type="application/pdf",
                data=b"%PDF-1.4 invented",
                kind="prescription",
            ),
            key="case:d1",
            actor=INTAKE,
        )
        assert uploaded.done and uploaded.patient_external_id == done.external_id
        not_offered = await service.order_status(
            TENANT, RecordRef("intake_order", uuid4()), actor=INTAKE
        )
        assert not_offered.state == "not_supported" and not_offered.work_item_id is not None
        await session.commit()

    assert len(fake.patients(TENANT)) == 1
    assert dict(fake.patients(TENANT)[0].patient.fields) == {"Phone": "5550100000"}
    assert len(fake.files(TENANT)) == 1 and fake.files(TENANT)[0].order_id == ""

    async with tenant_dbs.session(TENANT) as session:
        service = emr_service(session, fake)
        history = await service.history(TENANT)
        states = sorted((r.operation, r.state) for r in history.records)
        assert ("patients.create", "failed") in states
        assert ("patients.create", "done") in states
        assert ("documents.to_patient", "done") in states
        assert ("orders.status", "not_supported") in states
        assert all(r.by_module in ("intake", "") for r in history.records)
        links = await service.links(TENANT, RecordRef("intake_case", case))
        assert [(link.kind, link.external_id) for link in links] == [("patient", done.external_id)]
        [first_off] = [r for r in history.records if r.state == "not_enabled"]
        [unsupported] = [r for r in history.records if r.state == "not_supported"]
        for record in (first_off, unsupported):
            assert record.work_item_id is not None
            item = await workqueue_service(session).get_item(TENANT, record.work_item_id)
            assert item is not None and item.kind == NEEDS_PERSON and item.state == "open"
            assert item.record_type == record.record_type and "Fixture" not in item.summary

    async with tenant_dbs.session(OTHER) as session:
        service = emr_service(session, fake)
        assert (await service.describe(OTHER)).enabled == ()
        assert (await service.history(OTHER)).total == 0
        assert await service.links(OTHER, RecordRef("intake_case", case)) == []

    with admin_engine.connect() as connection:
        # The tenant databases hold the rows, never the shared one.
        assert (
            connection.execute(
                text("SELECT to_regclass('public.integrations_emr_operations')")
            ).scalar()
            is None
        )
