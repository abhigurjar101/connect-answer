"""What staged batches need: where batches and their rows are kept, where saved mappings
are kept, how a file becomes rows, and the buckets staff may stage a file from."""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.integrations.ports import DocumentSource
from connect.modules.loader.domain.staging import Batch, RowIssue, SavedMapping, StagedRow


class SheetReader(Protocol):
    def __call__(
        self, file_name: str, data: bytes, *, limit: int
    ) -> tuple[builtins.list[str], builtins.list[tuple[int, builtins.list[str]]]]:
        """A CSV or Excel file's header and its rows with their line numbers; empty rows
        are left out. Raises `ValidationError` in words without a value."""
        ...


class BatchStore(Protocol):
    async def add_batch(self, batch: Batch, rows: Sequence[StagedRow]) -> None: ...

    async def save_batch(self, batch: Batch) -> None: ...

    async def get_batch(self, tenant_id: UUID, batch_id: UUID) -> Batch | None: ...

    async def batches(self, tenant_id: UUID, *, limit: int, offset: int) -> builtins.list[Batch]:
        """Newest first."""
        ...

    async def rows(
        self,
        tenant_id: UUID,
        batch_id: UUID,
        *,
        lines: Sequence[int] | None = None,
        only_problems: bool = False,
        limit: int | None = None,
        offset: int = 0,
    ) -> builtins.list[StagedRow]:
        """By line."""
        ...

    async def count_rows(
        self, tenant_id: UUID, batch_id: UUID, *, only_problems: bool = False
    ) -> int: ...

    async def put_cells(
        self, tenant_id: UUID, batch_id: UUID, line: int, cells: Sequence[str]
    ) -> None:
        """Change a row's values; the row is marked edited."""
        ...

    async def set_problems(
        self,
        tenant_id: UUID,
        batch_id: UUID,
        problems: Mapping[int, Sequence[RowIssue]],
        *,
        all_rows: bool,
    ) -> None:
        """The rows' problems by line. With `all_rows`, every row not named has none."""
        ...

    async def delete_rows(self, tenant_id: UUID, batch_id: UUID) -> None: ...

    async def due(self, tenant_id: UUID, now: datetime) -> builtins.list[Batch]:
        """Batches not cleared whose keep-until has passed."""
        ...

    async def queued(self, tenant_id: UUID) -> builtins.list[Batch]:
        """Batches with a job waiting to run, the oldest first."""
        ...

    async def claim(self, tenant_id: UUID, batch_id: UUID, now: datetime) -> bool:
        """Mark a queued job running; False when someone else took it."""
        ...

    async def stalled(self, tenant_id: UUID, before: datetime) -> builtins.list[Batch]:
        """Batches whose running job has said nothing since `before`."""
        ...

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


class ProgressSink(Protocol):
    """Where a running job says how far it is. Written and committed on its own, so the
    batch page sees it while the job's own work is not committed yet."""

    async def progress(
        self, tenant_id: UUID, batch_id: UUID, phase: str, done: int, total: int
    ) -> None: ...


class MappingStore(Protocol):
    async def mappings(self, kind: str | None) -> builtins.list[SavedMapping]: ...

    async def get(self, mapping_id: UUID) -> SavedMapping | None: ...

    async def save(self, mapping: SavedMapping) -> SavedMapping:
        """Add, or replace the one of the same kind and name; the saved one."""
        ...

    async def delete(self, mapping_id: UUID) -> bool: ...


@dataclass(frozen=True, slots=True)
class SourceInfo:
    key: str
    label: str
    bucket: str
    configured: bool


class SourceCatalog(Protocol):
    def sources(self) -> builtins.list[SourceInfo]: ...

    def source(self, key: str) -> tuple[SourceInfo, DocumentSource] | None:
        """A configured source by its key; None when there is none or it is not set up."""
        ...


class StaticSources:
    """The buckets the host configured, each with its reader; one without a reader is
    listed as not set up."""

    def __init__(self, entries: Sequence[tuple[SourceInfo, DocumentSource | None]]) -> None:
        self._entries = {info.key: (info, source) for info, source in entries}

    def sources(self) -> builtins.list[SourceInfo]:
        return [info for info, _source in self._entries.values()]

    def source(self, key: str) -> tuple[SourceInfo, DocumentSource] | None:
        found = self._entries.get(key)
        if found is None or found[1] is None or not found[0].configured:
            return None
        return found[0], found[1]
