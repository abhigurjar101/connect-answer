"""A load run, its counts per kind, its problems, and what the loader keeps of each record
it loaded.

A run validates, loads or reconciles one load folder for one organization. Its status is
planned, validating, validated, loading, done, failed or cancelled; the table below says
which moves are allowed. Each kind gets counts: rows read, records created, updated, left
unchanged, rows skipped (a record they name was not loaded), conflicts (a record changed
by someone since it was loaded) and errors. A problem names the kind, the row number, the
field and why, and never the row's values.

An entry is what the loader keeps of a record it made: the kind and `legacy_id`, the
record's id, a keyed fingerprint of the row it came from and one of the record as the
loader left it, so a second load can tell unchanged, changed by the file, and changed by
someone since.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ConflictError

RunMode = Literal["validate", "load", "reconcile"]
RUN_MODES: tuple[RunMode, ...] = get_args(RunMode)
RunStatus = Literal["planned", "validating", "validated", "loading", "done", "failed", "cancelled"]
RUN_STATUSES: tuple[RunStatus, ...] = get_args(RunStatus)
RUN_MOVES: dict[RunStatus, frozenset[RunStatus]] = {
    "planned": frozenset({"validating", "cancelled"}),
    "validating": frozenset({"validated", "failed", "cancelled"}),
    "validated": frozenset({"loading", "done", "cancelled"}),
    "loading": frozenset({"done", "failed", "cancelled"}),
    "done": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
}
"""A validate run ends validated; a reconcile run goes from validated to done; a load run
loads after it validated. Done, failed and cancelled are the end."""
Outcome = Literal["read", "created", "updated", "unchanged", "skipped", "conflict", "error"]
OUTCOMES: tuple[Outcome, ...] = get_args(Outcome)
MAX_PROBLEMS = 5000
"""Problems kept per run; the counts go on."""


@dataclass
class Counts:
    read: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped: int = 0
    conflict: int = 0
    error: int = 0

    def add(self, outcome: Outcome) -> None:
        setattr(self, outcome, getattr(self, outcome) + 1)

    def as_dict(self) -> dict[str, int]:
        return {name: getattr(self, name) for name in OUTCOMES}


@dataclass(frozen=True, slots=True)
class Problem:
    kind: str
    row: int
    """The row's line in its file (the header is line 1); 0 for the file or the run."""
    field: str
    reason: str


@dataclass(frozen=True, slots=True)
class Run:
    id: UUID
    tenant_id: UUID
    mode: RunMode
    status: RunStatus
    folder: str
    """The folder's own name, not its path."""
    created_at: datetime
    updated_at: datetime
    source_system: str = ""
    """What the manifest says the records came from."""
    manifest_sha256: str = ""
    counts: Mapping[str, Mapping[str, int]] = field(default_factory=dict[str, dict[str, int]])
    problem_count: int = 0
    message: str = ""
    finished_at: datetime | None = None
    run_by: str = ""
    """Who ran it, as the command was told."""


@dataclass(frozen=True, slots=True)
class Entry:
    tenant_id: UUID
    kind: str
    legacy_id: str
    record_id: UUID
    row_hash: str
    record_stamp: str
    run_id: UUID
    loaded_at: datetime
    updated_at: datetime


def check_run_move(current: RunStatus, to: RunStatus) -> None:
    if to not in RUN_MOVES[current]:
        raise ConflictError(f"a run that is {current} cannot become {to}")
