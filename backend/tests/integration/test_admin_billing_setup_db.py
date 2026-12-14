# pyright: reportPrivateUsage=false
"""The old Billing Setup's remaining fields against PostgreSQL (t_0086): a payer's details
and its change trail, the eligibility payer settings, a fee schedule's comments and a line's
details, the organization's own Medicare ZIP codes winning the rural answer, a posting
code's setup kept over a reload, and the HCPCS and ICD-10 code tables keeping codes added by
hand when a file is loaded. All names and amounts are invented."""

from datetime import UTC, date, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_outreach_send_db import TENANT, _tenants

from connect.composition.billing.wiring import fee_service, pricing_service
from connect.modules.billing.application.medicare_zips import MedicareZipService, ZipSearch
from connect.modules.billing.domain.extras import CodeSetup
from connect.modules.billing.domain.medicare_zips import MedicareZip
from connect.modules.billing.domain.pricing import FeeLine
from connect.modules.billing.infrastructure.medicare_zips_repository import SqlMedicareZipStore
from connect.modules.coverage.application.eligibility_payers import EligibilityPayerSettings
from connect.modules.coverage.application.payers import PayerService
from connect.modules.coverage.domain.eligibility_payers import EligibilityPayerSetting
from connect.modules.coverage.domain.payers import Payer
from connect.modules.coverage.infrastructure.eligibility_payers_repository import (
    SqlEligibilityPayerStore,
)
from connect.modules.coverage.infrastructure.repository import SqlPayerStore
from connect.modules.reference.application.code_tables import CodeSearch, CodeTables
from connect.modules.reference.domain.code_tables import HcpcsEntry, IcdEntry
from connect.modules.reference.domain.hcpcs import HcpcsCode
from connect.modules.reference.domain.icd import IcdCode
from connect.modules.reference.infrastructure.code_tables_repository import SqlCodeTableStore
from connect.modules.reference.infrastructure.hcpcs_repository import SqlHcpcsStore
from connect.modules.reference.infrastructure.icd_repository import SqlIcdStore
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
RATES = "HCPCS,Mod,Mod2,KY (NR),KY (R)\nE0601,,,900,950\n"


@pytest.mark.isolation
async def test_billing_setup_fields_are_kept(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        payers = PayerService(SqlPayerStore(session))
        await payers.add(TENANT, Payer("EXH", "Example Health", details={"tax_type": "EIN"}))
        await payers.change(
            TENANT,
            "EXH",
            Payer("EXH", "Example Health", details={"tax_type": "EIN", "edi_835": True}),
        )
        await payers.change(TENANT, "EXH", Payer("EXH", "Example Health Plan"), keep_details=True)

        settings = EligibilityPayerSettings(SqlEligibilityPayerStore(session))
        await settings.add(TENANT, OWNER, EligibilityPayerSetting("LOCAL1", NOW, name="Local Plan"))
        await settings.save(
            TENANT, OWNER, EligibilityPayerSetting("00192", NOW, provider_search="NPI")
        )

        pricing = pricing_service(session)
        schedule = await pricing.add_schedule(
            TENANT, OWNER, name="Medicare KY", payer_id="MCR", kind="medicare", comments="Q1"
        )
        await pricing.add_version(
            TENANT,
            OWNER,
            schedule.id,
            [
                FeeLine(
                    id=uuid4(),
                    code="E0601",
                    charge_cents=90000,
                    details={"cba": "LEX", "rural_allowed_cents": 95000, "taxable": True},
                )
            ],
        )
        await pricing.change_schedule(TENANT, OWNER, schedule.id, name="Medicare KY", active=True)
        await pricing.load_medicare(
            TENANT, OWNER, starts_on=date(2026, 1, 1), part="rates", text=RATES
        )
        zips = MedicareZipService(SqlMedicareZipStore(session))
        await zips.add(
            TENANT,
            OWNER,
            MedicareZip(uuid4(), uuid4(), "KY", "40356", NOW, NOW, cba="LEX", rural=True),
        )

        fees = fee_service(session)
        await fees.save_code(
            TENANT,
            OWNER,
            "posting",
            "INSPAY",
            "Insurance payment",
            setup=CodeSetup("CO", "PAY", ("45",), True),
        )
        await fees.load_codes(TENANT, OWNER, "posting", "code,description\nINSPAY,Paid\n")

        await SqlHcpcsStore(session).replace(
            TENANT,
            [HcpcsCode("E0601", "Cpap device", pricing_indicator="36")],
            effective=date(2026, 10, 1),
            source="hcpcs-2026-10",
        )
        tables = CodeTables(SqlCodeTableStore(session))
        await tables.save_hcpcs(TENANT, OWNER, HcpcsEntry("E0601", "CPAP device", category="CR"))
        await tables.save_hcpcs(TENANT, OWNER, HcpcsEntry("A9999", "Our own supply"))
        await tables.save_icd(TENANT, OWNER, IcdEntry("Z99.89", "Our own wording", category="OT"))
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        payer = await SqlPayerStore(session).get(TENANT, "EXH")
        assert payer is not None and payer.details == {"tax_type": "EIN", "edi_835": True}
        trail = (
            await session.execute(
                text(
                    "SELECT action, fields FROM record_changes"
                    " WHERE record_type = 'coverage_payers'"
                    " AND record_id = :id ORDER BY occurred_at, action"
                ),
                {"id": f"{TENANT}:EXH"},
            )
        ).all()
        assert [row[0] for row in trail] == ["added", "changed", "changed"]
        assert "details" in trail[1][1] and trail[2][1] == ["name"]

        found = {s.payer_id: s for s in await SqlEligibilityPayerStore(session).settings(TENANT)}
        assert found["LOCAL1"].own and found["00192"].provider_search == "NPI"

        pricing = pricing_service(session)
        assert (await pricing.schedule(TENANT, schedule.id)).comments == "Q1"
        (line,) = await pricing.newest_lines(TENANT, schedule.id)
        assert line.details == {"cba": "LEX", "rural_allowed_cents": 95000, "taxable": True}
        rate = await pricing.medicare_rate(
            TENANT, code="E0601", state="KY", zip_code="40356", day=date(2026, 6, 1)
        )
        assert (rate.rural, rate.cents) == (True, 95000), "the organization's ZIP row wins"
        rows, total = await MedicareZipService(SqlMedicareZipStore(session)).search(
            TENANT, ZipSearch(state="KY")
        )
        assert total == 1 and rows[0].cba == "LEX"

        codes, _ = await fee_service(session).codes(TENANT, "posting")
        assert codes[0].description == "Paid", "a load changes the wording"
        assert codes[0].setup == CodeSetup("CO", "PAY", ("45",), True), "and never the setup"

        await SqlHcpcsStore(session).replace(
            TENANT,
            [HcpcsCode("E0601", "Cpap device v2", pricing_indicator="36")],
            effective=date(2027, 1, 1),
            source="hcpcs-2027-01",
        )
        await SqlIcdStore(session).replace(
            TENANT, [IcdCode("G47.33", "Obstructive sleep apnea")], source="icd-2027"
        )
        hcpcs, _ = await CodeTables(SqlCodeTableStore(session)).hcpcs(TENANT, CodeSearch())
        assert {(e.code, e.category, e.by_hand) for e in hcpcs} == {
            ("E0601", "CR", False),
            ("A9999", "", True),
        }
        icd, _ = await CodeTables(SqlCodeTableStore(session)).icd(TENANT, CodeSearch())
        assert {e.code for e in icd} == {"G47.33", "Z99.89"}
