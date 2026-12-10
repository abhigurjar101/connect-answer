"""Parent and child branches, for reports that roll branches up (master prompt 3A).

A branch may report under one parent branch, for the days the link applies (`starts_on`
and `ends_on`, both optional and inclusive). A branch with no parent is a top branch. The
tree never loops: a branch cannot be its own parent, nor the parent of any branch above
it, whatever the dates. A link only groups branches for reporting: it shares no billing
identity, contract or access between them.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from connect.platform.common.errors import ConflictError, ValidationError

MAX_DEPTH = 8
"""How many levels a branch tree may have, the top branch counted."""


@dataclass(frozen=True, slots=True)
class BranchLink:
    branch_id: UUID
    parent_id: UUID | None
    starts_on: date | None = None
    ends_on: date | None = None

    def applies_on(self, day: date) -> bool:
        if self.parent_id is None:
            return False
        if self.starts_on is not None and day < self.starts_on:
            return False
        return self.ends_on is None or day <= self.ends_on


@dataclass(frozen=True, slots=True)
class TreeNode:
    id: UUID
    name: str
    active: bool
    parent_id: UUID | None
    """The parent on the day the tree was read; None for a top branch."""
    link: BranchLink
    depth: int


def check_link(link: BranchLink, links: Iterable[BranchLink], known: Iterable[UUID]) -> None:
    """Refuses a parent that is not a branch of the organization, the branch itself, a
    branch below it (a loop), dates the wrong way round, or a tree deeper than allowed."""
    if link.parent_id is None:
        return
    if link.starts_on and link.ends_on and link.ends_on < link.starts_on:
        raise ValidationError("the link ends before it starts")
    if link.parent_id == link.branch_id:
        raise ConflictError("a branch cannot be its own parent")
    if link.parent_id not in set(known):
        raise ValidationError("choose a parent among your branches")
    parents = {item.branch_id: item.parent_id for item in links if item.parent_id is not None}
    parents[link.branch_id] = link.parent_id
    seen: set[UUID] = {link.branch_id}
    current: UUID | None = link.parent_id
    depth = 1
    while current is not None:
        if current in seen:
            raise ConflictError("that parent is already below this branch: it would make a loop")
        seen.add(current)
        depth += 1
        if depth > MAX_DEPTH:
            raise ConflictError(f"a branch tree has at most {MAX_DEPTH} levels")
        current = parents.get(current)
    if depth + _height(link.branch_id, parents) - 1 > MAX_DEPTH:
        raise ConflictError(f"a branch tree has at most {MAX_DEPTH} levels")


def _height(branch_id: UUID, parents: Mapping[UUID, UUID | None]) -> int:
    """The levels from this branch down to its lowest child, itself counted."""
    children: dict[UUID, list[UUID]] = {}
    for child, parent in parents.items():
        if parent is not None:
            children.setdefault(parent, []).append(child)
    best, stack, seen = 1, [(branch_id, 1)], {branch_id}
    while stack:
        node, level = stack.pop()
        best = max(best, level)
        for child in children.get(node, ()):
            if child not in seen:
                seen.add(child)
                stack.append((child, level + 1))
    return best


def parents_on(links: Iterable[BranchLink], day: date) -> dict[UUID, UUID]:
    """Each branch's parent on a day, for the links that apply then."""
    return {
        item.branch_id: item.parent_id for item in links if item.applies_on(day) and item.parent_id
    }


def top_of(branch_id: UUID, parents: Mapping[UUID, UUID]) -> UUID:
    """The top branch above a branch (itself when it has no parent). Stops at a loop."""
    seen = {branch_id}
    current = branch_id
    while (parent := parents.get(current)) is not None and parent not in seen:
        seen.add(parent)
        current = parent
    return current


def tree(
    branches: Iterable[tuple[UUID, str, bool]], links: Iterable[BranchLink], day: date
) -> list[TreeNode]:
    """The branches in tree order on a day: each top branch, then its children by name
    under it. A child whose parent is gone is shown as a top branch."""
    found = list(branches)
    known = {item[0] for item in found}
    by_id = {item.branch_id: item for item in links}
    parents = {k: v for k, v in parents_on(by_id.values(), day).items() if v in known}
    children: dict[UUID | None, list[tuple[UUID, str, bool]]] = {}
    for item in found:
        children.setdefault(parents.get(item[0]), []).append(item)
    for group in children.values():
        group.sort(key=lambda item: (item[1].casefold(), str(item[0])))
    ordered: list[TreeNode] = []
    seen: set[UUID] = set()

    def walk(parent: UUID | None, depth: int) -> None:
        for branch_id, name, active in children.get(parent, ()):
            if branch_id in seen:
                continue
            seen.add(branch_id)
            link = by_id.get(branch_id) or BranchLink(branch_id, None)
            ordered.append(TreeNode(branch_id, name, active, parent, link, depth))
            walk(branch_id, depth + 1)

    walk(None, 0)
    # Anything left was in a loop the database let through: shown at the top.
    for branch_id, name, active in found:
        if branch_id not in seen:
            seen.add(branch_id)
            link = by_id.get(branch_id) or BranchLink(branch_id, None)
            ordered.append(TreeNode(branch_id, name, active, None, link, 0))
    return ordered
