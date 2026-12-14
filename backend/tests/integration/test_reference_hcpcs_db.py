# pyright: reportPrivateUsage=false
"""CMS's HCPCS codes and Intake's automatic submission details against PostgreSQL (t_0057,
owner decision P30): the codes of a file are kept and read by code, the same file is not
written twice, a newer file drops codes it no longer holds; an authorization log line keeps
the pages of each document. Synthetic data; HCPCS codes are real, descriptions invented."""

from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_outreach_send_db import TENANT, _tenants

from connect.composition.coverage.wiring import authorization_service
from connect.composition.reference.wiring import hcpcs_reference
from connect.modules.coverage.domain.authorizations import AuthLogLine, Authorization
from connect.modules.reference.domain.hcpcs import HcpcsCode
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

NOW = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
CPAP = HcpcsCode(
    "E0601",
    "Sample airway device",
    "Sample airway device, long words",
    "36",
    added_on=date(1988, 1, 1),
    effective_on=date(2014, 1, 1),
)
OXYGEN = HcpcsCode("E1390", "Sample oxygen unit", "Sample oxygen unit, long", "33")
MASK = HcpcsCode("A7030", "Sample mask", "Sample mask, each", "32", terminated_on=date(2027, 3, 31))


async def test_hcpcs_codes_are_kept_and_replaced_by_a_newer_file(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    october, january = date(2026, 10, 1), date(2027, 1, 1)
    async with tenant_dbs.session(TENANT) as session:
        reference = hcpcs_reference(session)
        first = await reference.load(
            TENANT, [CPAP, OXYGEN, MASK], effective=october, source="oct.zip"
        )
        await session.commit()
    assert (first.kept, first.skipped) == (3, False)

    async with tenant_dbs.session(TENANT) as session:
        reference = hcpcs_reference(session)
        found = await reference.codes(TENANT, ["E0601", "a7030", "Z9999"])
        assert found["E0601"] == CPAP
        assert found["A7030"].terminated_on == date(2027, 3, 31)
        assert "Z9999" not in found
        again = await reference.load(TENANT, [CPAP], effective=october, source="oct.zip")
        assert again.skipped
        newer = await reference.load(TENANT, [CPAP, OXYGEN], effective=january, source="jan.zip")
        await session.commit()
    assert (newer.kept, newer.skipped) == (2, False)

    async with tenant_dbs.session(TENANT) as session:
        found = await hcpcs_reference(session).codes(TENANT, ["E0601", "E1390", "A7030"])
        assert sorted(found) == ["E0601", "E1390"]
        row = (
            await session.execute(
                text("SELECT file_effective, source FROM reference_hcpcs_codes LIMIT 1")
            )
        ).one()
        assert (row[0], row[1]) == (january, "jan.zip")


async def test_an_automatic_submission_keeps_the_pages_of_each_document(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    case_id, auth_id = uuid4(), uuid4()
    async with tenant_dbs.session(TENANT) as session:
        auths = authorization_service(session)
        await auths.save(
            Authorization(
                id=auth_id,
                tenant_id=TENANT,
                case_id=case_id,
                order_id=uuid4(),
                kind="first",
                payer_id="SAMPLE1",
                payer_name="Sample payer",
                channel="fax",
                status="drafted",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        await auths.add_log(
            AuthLogLine(
                id=uuid4(),
                tenant_id=TENANT,
                case_id=case_id,
                authorization_id=auth_id,
                at=NOW,
                channel="fax",
                action="fax_sent",
                result="Packet of 4 pages faxed to the payer.",
                units_requested="1 unit E0601, 13 months",
                documents=("prescription", "study"),
                document_pages=(1, 2),
            )
        )
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        [line] = await authorization_service(session).log_for_case(TENANT, case_id)
    assert line.documents == ("prescription", "study")
    assert line.document_pages == (1, 2)
    assert line.by is None
