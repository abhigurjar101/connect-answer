"""Branch roll-up reports: the owner module's rows by branch, grouped up the branch tree.

The host gives the tree (`BranchTree`, kept by `tenants`) and each person's branch access
(`BranchAccess`); reporting imports neither module. A roll-up report is a new report beside
the existing ones, which are unchanged.
"""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from datetime import date
from typing import Protocol
from uuid import UUID

from connect.modules.reporting.domain.reports import Params, Row, Run, ScopedRun
from connect.modules.reporting.domain.rollup import BranchNode, parse_group, roll_up
from connect.platform.common.time import utcnow


class BranchTree(Protocol):
    async def nodes(self, tenant_id: UUID, on: date) -> builtins.list[BranchNode]:
        """Every branch with its parent on the day."""
        ...


class BranchAccess(Protocol):
    async def allowed(self, tenant_id: UUID, user_id: UUID) -> frozenset[UUID] | None:
        """The branches the person may see, or None when they are not limited."""
        ...


class BranchRollup:
    def __init__(self, tree: BranchTree, access: BranchAccess) -> None:
        self._tree = tree
        self._access = access

    def run(self, base: Run, sums: Sequence[str], *, branch_key: str = "branch_id") -> ScopedRun:
        """A report run per person: `base` gives rows by branch; they are grouped by the
        `group_by` parameter on the tree of the `tree_on` day (today when empty)."""

        async def run_for(tenant_id: UUID, user_id: UUID, params: Params) -> Sequence[Row]:
            rows = await base(tenant_id, params)
            day = params.get("tree_on")
            on = day if isinstance(day, date) else utcnow().date()
            return roll_up(
                rows,
                await self._tree.nodes(tenant_id, on),
                group_by=parse_group(params.get("group_by")),
                sums=sums,
                allowed=await self._access.allowed(tenant_id, user_id),
                branch_key=branch_key,
            )

        return run_for
