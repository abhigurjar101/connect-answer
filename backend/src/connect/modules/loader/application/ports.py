"""What the loader needs: the load folder, its own storage, and one target per kind.

A target makes, changes and reads back one kind of record through its owner module's own
service; the host wires each one, so the loader imports no other module and never writes
another module's table.
"""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol
from uuid import UUID

from connect.modules.loader.domain.runs import Entry, Problem, Run


class FolderError(Exception):
    """The folder or a file in it cannot be read, in words without any of its values."""


class NotUpdatable(Exception):
    """A loaded record of this kind is never changed by a load (stock moves only by a
    movement): a changed row is a conflict, with these words."""


class LoadFolder(Protocol):
    @property
    def name(self) -> str:
        """The folder's own name, not its path."""
        ...

    def manifest(self) -> tuple[str, Any]:
        """The manifest's SHA-256 and its parsed JSON. Raises `FolderError`."""
        ...

    def read(self, file: str) -> tuple[str, builtins.list[str], builtins.list[dict[str, str]]]:
        """A CSV file's SHA-256, its header and its rows by column. Raises `FolderError`."""
        ...

    def file_bytes(self, path: str) -> bytes:
        """A file under the folder, by a path relative to it; a path that leaves the folder
        is refused. Raises `FolderError`."""
        ...


class LoaderStore(Protocol):
    async def add_run(self, run: Run) -> None: ...

    async def save_run(self, run: Run) -> None: ...

    async def get_run(self, tenant_id: UUID, run_id: UUID) -> Run | None: ...

    async def runs(self, tenant_id: UUID, *, limit: int, offset: int) -> builtins.list[Run]:
        """Newest first."""
        ...

    async def add_problems(self, run: Run, problems: Sequence[Problem]) -> None: ...

    async def problems(
        self, tenant_id: UUID, run_id: UUID, *, limit: int, offset: int
    ) -> builtins.list[Problem]: ...

    async def entries(self, tenant_id: UUID, kind: str) -> dict[str, Entry]:
        """What the loader made of this kind, by `legacy_id`."""
        ...

    async def put_entry(self, entry: Entry) -> None: ...

    async def fingerprint(self, text: str) -> str:
        """A keyed fingerprint of the text: the same text gives the same, and it cannot be
        turned back into the text."""
        ...

    def savepoint(self) -> AbstractAsyncContextManager[object]: ...

    async def commit(self) -> None: ...


class Target(Protocol):
    """One kind of record, made and changed through its owner module's own service. A row
    names other records by their ids (resolved from their `legacy_id`)."""

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID: ...

    async def update(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> None:
        """May raise `NotUpdatable`."""
        ...

    async def state(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> str | None:
        """The loaded fields of the record as its owner keeps them, as text; None when it is
        no longer there. `row` is the row it was loaded from (it names the parent records
        some kinds are read through)."""
        ...


class GroupTarget(Protocol):
    """A kind saved as one set per parent record (a fee schedule's lines, as a version)."""

    async def save_group(
        self, tenant_id: UUID, parent_id: UUID, rows: Sequence[Mapping[str, Any]]
    ) -> dict[str, UUID]:
        """Save the whole set; the id of each row's record by its `legacy_id`."""
        ...

    async def group_state(self, tenant_id: UUID, parent_id: UUID) -> str | None:
        """The parent's current set as its owner keeps it; None when it has none."""
        ...
