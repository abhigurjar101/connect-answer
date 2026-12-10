"""The ports of Intake's referral and document options (wave 3, builder G): the options
row, the flags kept beside each fax, receipt confirmations, the retention job's record, and
the outside pieces it reads with (a PDF's text layer, a page clean-up, a report printer).

Each is optional on the engine: None keeps today's behavior.
"""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.intake.domain.document_flags import DocumentFlags
from connect.modules.intake.domain.options import IntakeOptions
from connect.modules.intake.domain.receipts import Receipt


class OptionsStore(Protocol):
    """An organization's referral and document options (`intake_options`, t_0101). None:
    no row kept, so every option is off."""

    async def get(self, tenant_id: UUID) -> IntakeOptions | None: ...

    async def save(
        self, tenant_id: UUID, options: IntakeOptions, *, at: datetime, by: UUID | None
    ) -> None: ...


class FlagStore(Protocol):
    """What Intake noticed on each fax (`intake_fax_flags`, t_0101). No patient detail."""

    async def get(self, tenant_id: UUID, fax_id: UUID) -> DocumentFlags | None: ...

    async def many(self, tenant_id: UUID, fax_ids: Sequence[UUID]) -> dict[UUID, DocumentFlags]: ...

    async def save(self, tenant_id: UUID, flags: DocumentFlags, *, at: datetime) -> None: ...


class ReceiptStore(Protocol):
    """Receipt confirmations to a referral's sender (`intake_receipts`, t_0101)."""

    async def add(self, receipt: Receipt) -> None: ...

    async def get(self, tenant_id: UUID, receipt_id: UUID) -> Receipt | None: ...

    async def save(self, receipt: Receipt) -> None: ...

    async def for_fax(self, tenant_id: UUID, fax_id: UUID) -> Receipt | None: ...

    async def listed(
        self, tenant_id: UUID, *, state: str = "", limit: int = 100
    ) -> builtins.list[Receipt]: ...


@dataclass(frozen=True, slots=True)
class RetentionRun:
    id: UUID
    tenant_id: UUID
    at: datetime
    by: UUID | None
    """The person who ran it by hand; None for the scheduled job."""
    faxes: int
    orders: int
    fax_days: int
    case_days: int


class RetentionStore(Protocol):
    """What the retention job deleted (`intake_retention_items`, `intake_retention_runs`,
    t_0101), so nothing is deleted twice and every run can be shown."""

    async def old_faxes(self, tenant_id: UUID, before: datetime, limit: int) -> builtins.list[UUID]:
        """Faxes received before `before` the job has not deleted yet, oldest first."""
        ...

    async def old_cases(self, tenant_id: UUID, before: datetime, limit: int) -> builtins.list[UUID]:
        """Finished or closed orders last changed before `before` the job has not deleted
        yet, oldest first."""
        ...

    async def done(self, tenant_id: UUID, kind: str, ids: Sequence[UUID]) -> set[UUID]:
        """Of these faxes or orders, the ones already deleted."""
        ...

    async def mark(self, tenant_id: UUID, kind: str, item_id: UUID, run_id: UUID) -> None: ...

    async def add_run(self, run: RetentionRun) -> None: ...

    async def runs(self, tenant_id: UUID, limit: int = 20) -> builtins.list[RetentionRun]: ...


class FileRemover(Protocol):
    """Deletes a stored file. The platform's object stores have this."""

    async def delete(self, *, key: str) -> None: ...


class TextLayer(Protocol):
    """A PDF's own text, page by page (the documents module's text layer). A scanned page
    gives an empty string."""

    def pages(self, data: bytes, content_type: str) -> list[str]: ...


class PageCleaner(Protocol):
    """Straightens page pictures before they are read: turns a page lying on its side and
    takes out a small skew. The picture that was received is never changed: the clean
    copy is only read."""

    def clean(self, *, data: bytes, content_type: str) -> tuple[bytes, str]:
        """The cleaned file and what was done, in plain words ("" when nothing was)."""
        ...


class ReceiptGate(Protocol):
    """Whether a receipt confirmation may be faxed to this number: the organization's
    contact rules for an office (the directory's number on file, not marked "do not
    contact"). It answers why when it may not."""

    async def may_fax(self, tenant_id: UUID, number: str) -> tuple[bool, str]: ...


class ReportPrinter(Protocol):
    """Prints a plain report (titled sections of label and value lines) as a PDF."""

    def report(
        self, title: str, sections: Sequence[tuple[str, Sequence[tuple[str, str]]]]
    ) -> bytes: ...


class NpiRules(Protocol):
    """Whether the organization approved looking this NPI up before asking the doctor
    (a rule set of the kind `npi_registry_first`, kept by `rules`)."""

    async def registry_first(self, tenant_id: UUID, npi: str) -> bool: ...
