# pyright: reportPrivateUsage=false
"""Pricing extras against PostgreSQL: a fee line's cost, alert, claim note, default price
type and Medicare flag kept with its version; a schedule's kind; packages saved and changed;
a Medicare period's rates and rural ZIP codes loaded, replaced and looked up; the default
modifier kept with the billing options. All codes and numbers are invented."""

from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from sqlalchemy.engine import Engine
from test_outreach_send_db import TENANT, _tenants

from connect.composition.billing.wiring import pricing_service
from connect.modules.billing.domain.edi import BillingOptions
from connect.modules.billing.domain.pricing import FeeLine
from connect.modules.billing.domain.pricing_extras import PackageItem
from connect.modules.billing.infrastructure.edi_repository import SqlEdiStore
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)
OWNER = uuid4()
FEES = "HCPCS,Mod,Mod2,TX (NR),TX (R)\nA7030,,,45.00,48.00\nE0601,NU,,900,950\n"


@pytest.mark.isolation
async def test_pricing_extras_are_kept(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        await SqlEdiStore(session).save_options(
            BillingOptions(tenant_id=TENANT, updated_at=NOW, default_modifier="NU")
        )
        pricing = pricing_service(session)
        schedule = await pricing.add_schedule(
            TENANT, OWNER, name="Medicare", payer_id="MCR", kind="medicare"
        )
        await pricing.add_version(
            TENANT,
            OWNER,
            schedule.id,
            [
                FeeLine(
                    id=uuid4(),
                    code="A7030",
                    charge_cents=6000,
                    cost_cents=1500,
                    alert="Check the fitting note",
                    narrative="Replacement mask",
                    medicare_allowed=True,
                ),
                FeeLine(
                    id=uuid4(), code="E0601", charge_cents=90000, price_type="PUR", preferred=True
                ),
            ],
        )
        await pricing.save_package(
            TENANT,
            OWNER,
            package_id=None,
            name="Starter",
            items=[PackageItem("A7030", quantity=2)],
            price_cents=9000,
        )
        period, problems = await pricing.load_medicare(
            TENANT, OWNER, starts_on=date(2026, 1, 1), part="rates", text=FEES, file_name="dme.csv"
        )
        assert period.rates == 4 and problems == []
        await pricing.load_medicare(
            TENANT, OWNER, starts_on=date(2026, 1, 1), part="rural_zips", text="ZIP\n75001\n"
        )
        # Loading the rates again replaces them.
        await pricing.load_medicare(
            TENANT,
            OWNER,
            starts_on=date(2026, 1, 1),
            part="rates",
            text=FEES.replace("48.00", "49.00"),
        )
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        pricing = pricing_service(session)
        found = await pricing.schedule(TENANT, schedule.id)
        assert found.kind == "medicare"
        lines = await pricing.newest_lines(TENANT, schedule.id)
        mask = next(line for line in lines if line.code == "A7030")
        assert (mask.cost_cents, mask.alert, mask.narrative, mask.medicare_allowed) == (
            1500,
            "Check the fitting note",
            "Replacement mask",
            True,
        )
        assert next(line for line in lines if line.code == "E0601").preferred
        packages = await pricing.packages(TENANT)
        assert [p.name for p in packages] == ["Starter"] and packages[0].items[0].quantity == 2
        rural = await pricing.medicare_rate(
            TENANT, code="A7030", state="TX", zip_code="75001", day=date(2026, 6, 1)
        )
        assert (rural.cents, rural.rural) == (4900, True)
        periods = await pricing.medicare_periods(TENANT)
        assert (periods[0].rates, periods[0].rural_zips) == (4, 1)
        assert await SqlEdiStore(session).default_modifier(TENANT) == "NU"
