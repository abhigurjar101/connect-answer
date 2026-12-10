"""Reporting with no database: parameters parsed by type, the owner's permission and a
medical column's, sorting and paging, CSV cells that cannot start a formula, saved views
of one's own, and dashboards whose tiles each need the viewer's permission. All values
are invented."""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from connect.modules.reporting.application.service import ReportingService, Viewer
from connect.modules.reporting.domain.reports import (
    Column,
    ReportDefinition,
    Tile,
    check_definition,
    csv_cell,
)
from connect.modules.reporting.tests.fakes import (
    SEE_MEDICAL,
    SEE_ORDERS,
    FixedCatalog,
    MemoryReportingStore,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
ANN = Viewer(UUID("33333333-3333-4333-8333-333333333333"), frozenset({SEE_ORDERS}))
BEA = Viewer(UUID("44444444-4444-4444-8444-444444444444"), frozenset({SEE_ORDERS, SEE_MEDICAL}))
CAL = Viewer(UUID("55555555-5555-4555-8555-555555555555"), frozenset({"billing.see"}))
NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)


def _service(catalog: FixedCatalog | None = None) -> ReportingService:
    return ReportingService(MemoryReportingStore(), catalog or FixedCatalog(), now=lambda: NOW)


def test_a_person_sees_only_the_reports_of_their_permissions() -> None:
    service = _service()
    assert [r.id for r in service.reports(ANN)] == ["orders.fixture"]
    assert [r.id for r in service.reports(CAL)] == ["billing.fixture"]
    with pytest.raises(NotFoundError):
        service.report(CAL, "orders.fixture")
    with pytest.raises(NotFoundError):
        service.report(ANN, "orders.missing")


async def test_parameters_are_parsed_by_type() -> None:
    catalog = FixedCatalog()
    service = _service(catalog)
    found = await service.run(
        TENANT,
        ANN,
        "orders.fixture",
        params={"start": "2026-11-01", "end": "2026-11-30", "kind": "a", "top": "3"},
    )
    assert catalog.asked[-1] == {
        "start": date(2026, 11, 1),
        "end": date(2026, 11, 30),
        "kind": "a",
        "top": 3,
    }
    assert found.total == 3
    for bad in (
        {"start": "yesterday"},
        {"kind": "c"},
        {"top": "11"},
        {"top": "two"},
        {"start": "2026-11-30", "end": "2026-11-01"},
        {"start": "2024-01-01", "end": "2026-11-01"},
        {"sql": "1=1"},
    ):
        with pytest.raises(ValidationError):
            await service.run(TENANT, ANN, "orders.fixture", params=bad)


async def test_a_medical_column_needs_its_own_permission() -> None:
    service = _service()
    plain = await service.run(TENANT, ANN, "orders.fixture")
    assert [c.name for c in plain.columns] == ["status", "orders"]
    assert all("patient" not in r for r in plain.rows)
    with pytest.raises(ValidationError, match="not a column you can see"):
        await service.run(TENANT, ANN, "orders.fixture", columns=["patient"])
    medical = await service.run(TENANT, BEA, "orders.fixture", columns=["patient", "orders"])
    assert [c.name for c in medical.columns] == ["patient", "orders"]


async def test_sort_and_paging() -> None:
    service = _service()
    found = await service.run(
        TENANT, BEA, "orders.fixture", sort="orders", descending=True, limit=2, offset=0
    )
    assert [r["orders"] for r in found.rows] == [5, 3] and found.total == 3
    by_patient = await service.run(TENANT, BEA, "orders.fixture", sort="patient")
    assert [r["patient"] for r in by_patient.rows][-1] is None
    with pytest.raises(ValidationError, match="sort"):
        await service.run(TENANT, ANN, "orders.fixture", sort="patient")


async def test_too_many_rows_are_refused() -> None:
    service = _service(FixedCatalog([{"status": "open", "orders": 1}] * 10_001))
    with pytest.raises(ValidationError, match="narrow it"):
        await service.run(TENANT, ANN, "orders.fixture")


async def test_the_export_is_csv_with_safe_cells() -> None:
    service = _service()
    report, lines = await service.export(TENANT, BEA, "orders.fixture", sort="orders")
    assert report.id == "orders.fixture"
    text = "".join(lines)
    assert text.splitlines()[0] == "Status,Patient,Orders"
    assert "'=HYPERLINK(1)" in text and "\n=" not in text
    assert csv_cell(-1234, "money") == "-12.34" and csv_cell(5, "money") == "0.05"
    assert csv_cell("+1", "text") == "'+1" and csv_cell("@x", "text") == "'@x"
    assert csv_cell(date(2026, 11, 27), "date") == "2026-11-27"


async def test_saved_views_are_a_persons_own() -> None:
    service = _service()
    view = await service.add_view(
        TENANT,
        ANN,
        report_id="orders.fixture",
        name="Open this month",
        params={"start": "2026-11-01"},
        columns=["status"],
        sort="status",
    )
    with pytest.raises(ConflictError):
        await service.add_view(
            TENANT, ANN, report_id="orders.fixture", name="open THIS month", params={}
        )
    with pytest.raises(ValidationError):
        await service.add_view(
            TENANT, ANN, report_id="orders.fixture", name="Bad", params={"kind": "z"}
        )
    with pytest.raises(NotFoundError):
        await service.view(TENANT, BEA, view.id)
    found, total = await service.views(TENANT, ANN, q="open")
    assert total == 1 and found[0].id == view.id
    changed = await service.change_view(
        TENANT, ANN, view.id, name="Open", params={}, columns=[], sort=""
    )
    assert changed.name == "Open"
    await service.remove_view(TENANT, ANN, view.id)
    assert (await service.views(TENANT, ANN))[1] == 0


async def test_dashboards_tiles_need_the_viewers_permission() -> None:
    service = _service()
    with pytest.raises(ValidationError, match="not a counter"):
        await service.add_dashboard(
            TENANT, CAL, name="Billing", tiles=[Tile("billing.fixture", "x")]
        )
    board = await service.add_dashboard(
        TENANT, ANN, name="Orders", tiles=[Tile("orders.fixture", "")], shared=True
    )
    assert board.tiles[0].title == "Orders fixture"
    _board, values = await service.values(TENANT, ANN, board.id)
    assert values[0].shown and values[0].counts == (("done", 5), ("open", 5))
    _board, hidden = await service.values(TENANT, CAL, board.id)
    assert not hidden[0].shown and hidden[0].counts == ()
    with pytest.raises(PermissionDeniedError):
        await service.change_dashboard(TENANT, CAL, board.id, name="Mine", tiles=[], shared=False)
    private = await service.add_dashboard(TENANT, ANN, name="Private", tiles=[])
    with pytest.raises(NotFoundError):
        await service.dashboard(TENANT, CAL, private.id)
    assert (await service.dashboards(TENANT, CAL))[1] == 1


def test_a_definition_is_checked() -> None:
    async def run(tenant_id: UUID, params: object) -> list[dict[str, str]]:
        return []

    with pytest.raises(ValueError, match="owner"):
        check_definition(
            ReportDefinition(
                "orders.twice",
                "X",
                "billing",
                "orders.see",
                run,
                columns=(Column("a", "A", "text"),),
            )
        )
    with pytest.raises(ValueError, match="once"):
        check_definition(
            ReportDefinition(
                "orders.twice",
                "X",
                "orders",
                "orders.see",
                run,
                columns=(Column("a", "A", "text"), Column("a", "A", "text")),
            )
        )
