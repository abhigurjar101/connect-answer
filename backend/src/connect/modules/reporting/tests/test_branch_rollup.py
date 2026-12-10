"""Branch roll-up reports (master prompt 14B: parent/child branch reporting and restricted
access): rows by branch grouped by the branch, its parent or its top branch on a day; a
person limited to some branches sees only theirs, never grouped under a branch they may not
see; a report run per person gets their user id and is never a counter. All values are
invented."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from uuid import UUID

import pytest

from connect.modules.reporting.application.rollup import BranchRollup
from connect.modules.reporting.application.service import ReportingService, Viewer
from connect.modules.reporting.domain.reports import (
    Column,
    Counter,
    Params,
    ReportDefinition,
    Row,
    check_definition,
)
from connect.modules.reporting.domain.rollup import (
    BRANCH_COLUMNS,
    GROUP_BY,
    NO_BRANCH,
    TREE_DAY,
    BranchNode,
    roll_up,
)
from connect.modules.reporting.tests.fakes import MemoryReportingStore

TENANT = UUID("11111111-1111-4111-8111-111111111111")
ANN = UUID("33333333-3333-4333-8333-333333333333")
BEA = UUID("44444444-4444-4444-8444-444444444444")
REGION = UUID("a0000000-0000-4000-8000-000000000001")
EAST = UUID("a0000000-0000-4000-8000-000000000002")
WEST = UUID("a0000000-0000-4000-8000-000000000003")
DEPOT = UUID("a0000000-0000-4000-8000-000000000004")
SOLO = UUID("a0000000-0000-4000-8000-000000000005")
NODES = [
    BranchNode(REGION, "North Region"),
    BranchNode(EAST, "East Office", REGION),
    BranchNode(WEST, "West Office", REGION),
    BranchNode(DEPOT, "East Depot", EAST),
    BranchNode(SOLO, "Solo Office"),
]
ROWS: list[Row] = [
    {"branch_id": REGION, "orders": 1},
    {"branch_id": EAST, "orders": 4},
    {"branch_id": WEST, "orders": 3},
    {"branch_id": DEPOT, "orders": 2},
    {"branch_id": SOLO, "orders": 5},
    {"branch_id": None, "orders": 7},
]


def _sums(rows: Sequence[Row]) -> dict[str, object]:
    return {str(r["branch"]): (r["orders"], r["branches"]) for r in rows}


def test_rows_are_grouped_by_branch_parent_or_top() -> None:
    by_branch = roll_up(ROWS, NODES, group_by="branch", sums=("orders",), allowed=None)
    assert _sums(by_branch)["East Depot"] == (2, 1)
    assert _sums(by_branch)[NO_BRANCH] == (7, 0)
    by_parent = roll_up(ROWS, NODES, group_by="parent", sums=("orders",), allowed=None)
    # One level up: the depot joins East Office; the offices join the region.
    assert _sums(by_parent) == {
        "North Region": (1 + 4 + 3, 3),
        "East Office": (2, 1),
        "Solo Office": (5, 1),
        NO_BRANCH: (7, 0),
    }
    by_top = roll_up(ROWS, NODES, group_by="top", sums=("orders",), allowed=None)
    assert _sums(by_top) == {
        "North Region": (10, 4),
        "Solo Office": (5, 1),
        NO_BRANCH: (7, 0),
    }
    # Largest first.
    assert by_top[0]["branch"] == "North Region"


def test_a_person_limited_to_some_branches_sees_only_theirs() -> None:
    # Allowed the two east branches only: the region and the west are not counted, the
    # rows of no branch are not shown, and nothing is grouped under the region.
    allowed = frozenset({EAST, DEPOT})
    by_top = roll_up(ROWS, NODES, group_by="top", sums=("orders",), allowed=allowed)
    assert _sums(by_top) == {"East Office": (6, 2)}
    assert all(r["branch_id"] != REGION for r in by_top)
    alone = roll_up(ROWS, NODES, group_by="parent", sums=("orders",), allowed=frozenset({DEPOT}))
    assert _sums(alone) == {"East Depot": (2, 1)}


def test_a_loop_in_the_tree_never_hangs() -> None:
    looped = [BranchNode(EAST, "East", WEST), BranchNode(WEST, "West", EAST)]
    rows: list[Row] = [{"branch_id": EAST, "orders": 1}, {"branch_id": WEST, "orders": 1}]
    found = roll_up(rows, looped, group_by="top", sums=("orders",), allowed=None)
    assert sum(int(str(r["orders"])) for r in found) == 2


class Tree:
    def __init__(self) -> None:
        self.days: list[date] = []

    async def nodes(self, tenant_id: UUID, on: date) -> list[BranchNode]:
        self.days.append(on)
        return NODES


class Access:
    async def allowed(self, tenant_id: UUID, user_id: UUID) -> frozenset[UUID] | None:
        return frozenset({EAST, DEPOT}) if user_id == BEA else None


class RollupCatalog:
    def __init__(self, rollup: BranchRollup) -> None:
        self._rollup = rollup

    async def _rows(self, tenant_id: UUID, params: Params) -> Sequence[Row]:
        return ROWS

    def reports(self) -> Sequence[ReportDefinition]:
        return (
            ReportDefinition(
                id="orders.by_branch",
                title="Orders by branch",
                owner="orders",
                permission="orders.see",
                run=self._rows,
                run_for=self._rollup.run(self._rows, ("orders",)),
                params=(GROUP_BY, TREE_DAY),
                columns=(*BRANCH_COLUMNS, Column("orders", "Orders", "integer")),
            ),
        )


async def test_the_report_runs_with_the_persons_own_branch_access() -> None:
    tree = Tree()
    service = ReportingService(MemoryReportingStore(), RollupCatalog(BranchRollup(tree, Access())))
    everyone = await service.run(
        TENANT,
        Viewer(ANN, frozenset({"orders.see"})),
        "orders.by_branch",
        params={"group_by": "top", "tree_on": "2027-01-01"},
    )
    assert {r["branch"]: r["orders"] for r in everyone.rows} == {
        "North Region": 10,
        "Solo Office": 5,
        NO_BRANCH: 7,
    }
    assert tree.days == [date(2027, 1, 1)]
    limited = await service.run(
        TENANT,
        Viewer(BEA, frozenset({"orders.see"})),
        "orders.by_branch",
        params={"group_by": "top"},
    )
    assert [(r["branch"], r["orders"]) for r in limited.rows] == [("East Office", 6)]


def test_a_report_run_per_person_is_never_a_counter() -> None:
    async def rows(tenant_id: UUID, params: Params) -> Sequence[Row]:
        return []

    async def per_person(tenant_id: UUID, user_id: UUID, params: Params) -> Sequence[Row]:
        return []

    with pytest.raises(ValueError, match="not a counter"):
        check_definition(
            ReportDefinition(
                id="orders.bad",
                title="Bad",
                owner="orders",
                permission="orders.see",
                run=rows,
                run_for=per_person,
                columns=(Column("status", "Status", "text"), Column("n", "N", "integer")),
                counter=Counter("status", "n"),
            )
        )
