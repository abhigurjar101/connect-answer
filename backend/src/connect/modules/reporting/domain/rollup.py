"""Rolling a report's rows up the branch tree (master prompt 3A: parent and child branches).

A report that counts by branch may be grouped by the branch itself, by its parent, or by
its top branch, using the parent links that apply on a day. What a person sees respects
their branch access: rows of a branch they may not see are left out before anything is
added up, and a row is never grouped under a branch they may not see (it stops at the
highest branch above it they may see). A person limited to some branches does not see
rows that belong to no branch.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from connect.modules.reporting.domain.reports import Column, Param, Row, Value

GroupBy = Literal["branch", "parent", "top"]
GROUPS: tuple[GroupBy, ...] = ("branch", "parent", "top")
GROUP_BY = Param("group_by", "Group by", "choice", choices=GROUPS)
TREE_DAY = Param("tree_on", "Branch tree as of", "date")
NO_BRANCH = "No branch"
BRANCH_COLUMNS = (
    Column("branch", "Branch", "text"),
    Column("branch_id", "Branch id", "uuid"),
    Column("branches", "Branches in the group", "integer"),
)


@dataclass(frozen=True, slots=True)
class BranchNode:
    id: UUID
    name: str
    parent_id: UUID | None = None
    """The parent on the day the tree was read; None for a top branch."""


def group_of(
    branch_id: UUID,
    parents: Mapping[UUID, UUID | None],
    group_by: GroupBy,
    allowed: frozenset[UUID] | None,
) -> UUID:
    """The branch a branch's rows are counted under."""
    if group_by == "branch":
        return branch_id

    def visible(node: UUID) -> bool:
        return allowed is None or node in allowed

    seen = {branch_id}
    current = branch_id
    while True:
        parent = parents.get(current)
        if parent is None or parent in seen or not visible(parent):
            return current
        seen.add(parent)
        current = parent
        if group_by == "parent":
            return current


def roll_up(
    rows: Sequence[Row],
    nodes: Sequence[BranchNode],
    *,
    group_by: GroupBy,
    sums: Sequence[str],
    allowed: frozenset[UUID] | None,
    branch_key: str = "branch_id",
) -> list[dict[str, Value]]:
    """The rows added up by group, largest first by the first sum. `rows` each give a
    branch id (`branch_key`, None for no branch) and the numbers in `sums`."""
    names = {node.id: node.name for node in nodes}
    parents: dict[UUID, UUID | None] = {node.id: node.parent_id for node in nodes}
    totals: dict[UUID | None, dict[str, int]] = {}
    members: dict[UUID | None, set[UUID]] = {}
    for row in rows:
        raw = row.get(branch_key)
        branch = raw if isinstance(raw, UUID) else None
        if allowed is not None and (branch is None or branch not in allowed):
            continue
        key = None if branch is None else group_of(branch, parents, group_by, allowed)
        bucket = totals.setdefault(key, dict.fromkeys(sums, 0))
        for name in sums:
            value = row.get(name)
            bucket[name] += value if isinstance(value, int) else 0
        if branch is not None:
            members.setdefault(key, set()).add(branch)
    found: list[dict[str, Value]] = []
    for key, values in totals.items():
        label = NO_BRANCH if key is None else names.get(key, "Branch no longer listed")
        found.append(
            {
                "branch": label,
                "branch_id": key,
                "branches": len(members.get(key, set())),
                **values,
            }
        )
    first = sums[0] if sums else ""

    def order(row: dict[str, Value]) -> tuple[int, str]:
        value = row.get(first)
        return (-value if isinstance(value, int) else 0, str(row["branch"]).casefold())

    found.sort(key=order)
    return found


def parse_group(value: object) -> GroupBy:
    for group in GROUPS:
        if group == value:
            return group
    return "branch"
