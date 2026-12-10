"""Drill-down from a dashboard bucket, Excel and PDF files, daily trend points and the
made-up Power BI reports. No database and no vendor; every value is invented."""

from __future__ import annotations

import io
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest
from openpyxl import load_workbook

from connect.integrations.bi.powerbi import FakeBiReports, PowerBiReports
from connect.integrations.ports import NotConnected, OutsideSystemError, SmartenUser
from connect.modules.reporting.api.dependencies import ReportingClient
from connect.modules.reporting.api.routes import (
    ReportingSmartenSyncBody,
    ReportingSmartenUserModel,
    smarten_status,
    smarten_sync,
)
from connect.modules.reporting.application.ports import TrendPoint
from connect.modules.reporting.application.service import ReportingService, Viewer
from connect.modules.reporting.application.trends import ReportingTrends
from connect.modules.reporting.infrastructure.files import pdf_bytes, xlsx_bytes
from connect.modules.reporting.tests.fakes import (
    SEE_MEDICAL,
    SEE_ORDERS,
    FixedCatalog,
    MemoryReportingStore,
)
from connect.platform.common.errors import NotFoundError, ServiceUnavailableError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
ANN = Viewer(UUID("33333333-3333-4333-8333-333333333333"), frozenset({SEE_ORDERS}))
BEA = Viewer(UUID("44444444-4444-4444-8444-444444444444"), frozenset({SEE_ORDERS, SEE_MEDICAL}))
CAL = Viewer(UUID("55555555-5555-4555-8555-555555555555"), frozenset({"billing.see"}))
NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)


def _service() -> ReportingService:
    return ReportingService(MemoryReportingStore(), FixedCatalog(), now=lambda: NOW)


class MemoryTrends:
    def __init__(self) -> None:
        self.points: dict[tuple[UUID, str, date, str], int] = {}

    async def keep(self, tenant_id: UUID, points: Sequence[TrendPoint]) -> None:
        for key in [
            k for k in self.points if k[0] == tenant_id and k[2] in {p.day for p in points}
        ]:
            del self.points[key]
        for p in points:
            self.points[(tenant_id, p.report_id, p.day, p.bucket)] = p.value

    async def series(self, tenant_id: UUID, report_id: str, since: date) -> list[TrendPoint]:
        return [
            TrendPoint(r, d, b, v)
            for (t, r, d, b), v in sorted(self.points.items())
            if t == tenant_id and r == report_id and d >= since
        ]


async def test_drill_down_shows_only_the_buckets_rows() -> None:
    service = _service()
    found = await service.run(TENANT, ANN, "orders.fixture", match={"status": "open"})
    assert found.total == 2 and {r["status"] for r in found.rows} == {"open"}
    with pytest.raises(ValidationError):
        await service.run(TENANT, ANN, "orders.fixture", match={"patient": "Riley Fixture"})
    medical = await service.run(TENANT, BEA, "orders.fixture", match={"patient": "Riley Fixture"})
    assert medical.total == 1


async def test_excel_and_pdf_files_hold_the_rows_safely() -> None:
    service = _service()
    report, columns, rows = await service.table(TENANT, BEA, "orders.fixture", sort="orders")
    book = load_workbook(io.BytesIO(xlsx_bytes(report.title, columns, rows)))
    sheet = book.active
    assert sheet is not None
    values = [[c.value for c in row] for row in sheet.iter_rows()]
    assert values[0] == ["Status", "Patient", "Orders"]
    assert values[1][0] == "open" and values[1][2] == 2
    assert any(v == "'=HYPERLINK(1)" for row in values for v in row)
    pdf = pdf_bytes(report.title, columns, rows)
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    assert b"Orders fixture" in pdf and b"Riley Fixture" in pdf
    many = pdf_bytes("Long", columns, [{"status": "s", "orders": n} for n in range(200)])
    assert many.count(b"/Type /Page ") >= 4


async def test_trend_points_are_kept_daily_and_shown_by_permission() -> None:
    store = MemoryTrends()
    day = [date(2026, 12, 1)]
    trends = ReportingTrends(_service(), store, today=lambda: day[0])
    assert await trends.keep_today(TENANT) == 2
    assert await trends.keep_today(TENANT) == 2  # a second run the same day replaces
    day[0] += timedelta(days=2)
    await trends.keep_today(TENANT)
    series = await trends.series(TENANT, ANN, "orders.fixture", days=3)
    assert series.days == [date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)]
    assert series.buckets == ["done", "open"]
    assert series.values["open"] == [5, 0, 5] and series.values["done"] == [5, 0, 5]
    with pytest.raises(NotFoundError):
        await trends.series(TENANT, CAL, "orders.fixture")
    with pytest.raises(ValidationError):
        await trends.series(TENANT, ANN, "orders.fixture", days=0)
    assert (await trends.series(UUID(int=7), ANN, "orders.fixture", days=3)).buckets == []


def test_power_bi_fake_and_an_unset_account() -> None:
    fake = FakeBiReports()
    first = fake.reports()[0]
    assert fake.embed(first.report_id, viewer="me").report_id == first.report_id
    with pytest.raises(OutsideSystemError):
        fake.embed("not-there", viewer="me")
    unset = PowerBiReports(tenant_id="", client_id="", client_secret="", workspace_id="")
    assert not unset.configured
    with pytest.raises(NotConnected):
        unset.reports()


class _Smarten:
    def __init__(self) -> None:
        self.users: list[SmartenUser] = []

    def sync_users(self, users: list[SmartenUser]) -> int:
        self.users = users
        return len(users)


async def test_smarten_answers_not_set_up_until_the_owner_connects_it() -> None:
    client = ReportingClient(tenant_id=TENANT, viewer=ANN, reporting=_service())
    status = await smarten_status(client)
    assert not status.set_up and "owner's Smarten account" in status.needs_owner_account
    body = ReportingSmartenSyncBody(
        users=[ReportingSmartenUserModel(user_id="u1", username="ann", name="Ann")]
    )
    with pytest.raises(ServiceUnavailableError, match="not set up"):
        await smarten_sync(body, client)
    port = _Smarten()
    connected = ReportingClient(tenant_id=TENANT, viewer=ANN, reporting=_service(), smarten=port)
    assert (await smarten_status(connected)).set_up
    assert (await smarten_sync(body, connected)).synced == 1
    assert port.users == [SmartenUser("u1", "ann", "Ann")]
