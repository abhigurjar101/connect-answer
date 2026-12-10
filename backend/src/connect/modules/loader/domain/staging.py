"""A staged batch: one uploaded (or fetched) file of one kind for one organization, held
until staff load it or clear it.

Staff upload a CSV or Excel file for an organization and a kind. Nothing is loaded on its
own: the file is kept as a batch of rows, staff map its columns to the kind's columns
(matches are suggested from the headers and a saved mapping can be reused), validate it,
fix failed rows in the page, load it after a confirm step and reconcile it. Validation is
the loader's own: a batch is turned into a load folder of one file (`BatchFolder`) and run
through `LoaderService`, so this module never checks a value itself.

A batch keeps only what the flow needs. A column named like a social security number is
dropped when the file is staged and never kept. The row values are sealed with the
organization's own key; problems keep the row's line, the column and why, never a value.
When the batch is cleared (by staff, or when it reaches its keep-until date) the rows are
deleted and only the counts stay.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from connect.modules.loader.domain.format import KindSpec, check_header, looks_like_ssn_column
from connect.platform.common.errors import ConflictError

BatchStatus = Literal["staged", "validated", "loaded", "reconciled", "cleared"]
BATCH_STATUSES: tuple[BatchStatus, ...] = get_args(BatchStatus)
BatchSource = Literal["upload", "s3"]
BATCH_SOURCES: tuple[BatchSource, ...] = get_args(BatchSource)

BATCH_MOVES: dict[BatchStatus, frozenset[BatchStatus]] = {
    "staged": frozenset({"staged", "validated", "cleared"}),
    "validated": frozenset({"staged", "validated", "loaded", "cleared"}),
    "loaded": frozenset({"loaded", "reconciled", "cleared"}),
    "reconciled": frozenset({"reconciled", "cleared"}),
    "cleared": frozenset(),
}
"""Staged until a full validation; a change to the mapping or a row stages it again. Only
a validated batch loads. A loaded batch may be loaded again (nothing that is the same
changes) and reconciled. Cleared is the end: its rows are gone."""

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
"""An uploaded file: it arrives in one request."""
MAX_FILE_BYTES = 50 * 1024 * 1024
"""A file fetched from a bucket."""
DEFAULT_MAX_ROWS = 200_000
"""Rows per batch unless the setting says fewer. Never more than the load format takes."""

JobAction = Literal["validate", "load", "reconcile"]
JOB_ACTIONS: tuple[JobAction, ...] = get_args(JobAction)
JobState = Literal["idle", "queued", "running", "done", "failed"]
JOB_STATES: tuple[JobState, ...] = get_args(JobState)
BUSY: frozenset[str] = frozenset({"queued", "running"})
"""A batch with a job queued or running cannot be changed, queued again or cleared."""
MAX_COLUMNS = 80
MAX_CELL = 500
LEGACY_ID = "legacy_id"
IGNORE = ""
"""A header mapped to nothing: its values are not used."""


@dataclass(frozen=True, slots=True)
class RowIssue:
    field: str
    """The kind's column, `legacy_id`, or empty for the whole row."""
    reason: str


@dataclass(frozen=True, slots=True)
class Batch:
    id: UUID
    tenant_id: UUID
    kind: str
    file_name: str
    """The file's own name, not a path."""
    source: BatchSource
    header: tuple[str, ...]
    """The file's headers, in order, without any dropped column."""
    mapping: Mapping[str, str]
    """Each header to the kind's column it fills, or empty for none."""
    row_count: int
    status: BatchStatus
    created_by: str
    created_at: datetime
    updated_at: datetime
    keep_until: datetime
    source_bucket: str = ""
    source_key: str = ""
    """For a file fetched from a bucket: where it came from, so document files can be read
    beside it."""
    dropped: tuple[str, ...] = ()
    """Columns not kept because they looked like social security numbers."""
    error_rows: int = 0
    """Rows with a problem at the last check."""
    file_problems: tuple[RowIssue, ...] = ()
    """Problems with the file or the mapping as a whole, from the last check."""
    estimate: Mapping[str, int] = field(default_factory=dict[str, int])
    """What the last validation said a load would do (created, updated, ...)."""
    validated_run_id: UUID | None = None
    load_run_id: UUID | None = None
    reconcile_run_id: UUID | None = None
    loaded_counts: Mapping[str, int] = field(default_factory=dict[str, int])
    reconciled_counts: Mapping[str, int] = field(default_factory=dict[str, int])
    cleared_at: datetime | None = None
    cleared_reason: str = ""
    job: BatchJob | None = None
    """The last background job asked for on this batch (check, load or reconcile)."""

    @property
    def busy(self) -> bool:
        return self.job is not None and self.job.state in BUSY


@dataclass(frozen=True, slots=True)
class BatchJob:
    """A check, load or reconcile of a batch, run by the platform's job system so a large
    file does not have to finish inside one request."""

    action: JobAction
    state: JobState
    queued_by: str
    queued_at: datetime
    expected_rows: int | None = None
    """For a load: the good rows staff confirmed."""
    started_at: datetime | None = None
    finished_at: datetime | None = None
    heartbeat_at: datetime | None = None
    phase: str = ""
    """checking, loading or reconciling."""
    done: int = 0
    total: int = 0
    message: str = ""


@dataclass(frozen=True, slots=True)
class StagedRow:
    line: int
    """The row's line in the file (the header is line 1)."""
    cells: tuple[str, ...]
    """One value per header, in the batch's header order."""
    problems: tuple[RowIssue, ...] = ()
    edited: bool = False


@dataclass(frozen=True, slots=True)
class SavedMapping:
    """A column mapping kept for reuse on the next file of the same shape. Headers and
    column names only, never a value; shared by staff across organizations."""

    id: UUID
    kind: str
    name: str
    mapping: Mapping[str, str]
    created_by: str
    created_at: datetime
    updated_at: datetime


def check_batch_move(current: BatchStatus, to: BatchStatus) -> None:
    if to not in BATCH_MOVES[current]:
        raise ConflictError(f"a batch that is {current} cannot become {to}")


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


_SYNONYMS: dict[str, tuple[str, ...]] = {
    LEGACY_ID: ("id", "legacyid", "oldid", "recordid", "externalid", "sourceid", "key"),
    "first_name": ("first", "firstname", "givenname", "fname"),
    "last_name": ("last", "lastname", "surname", "familyname", "lname"),
    "middle_name": ("middle", "middlename", "middleinitial", "mi"),
    "dob": ("dob", "dateofbirth", "birthdate", "birthday", "born"),
    "phone": ("phone", "phonenumber", "telephone", "homephone", "workphone"),
    "mobile": ("mobile", "cell", "cellphone", "mobilephone"),
    "email": ("email", "emailaddress", "mail"),
    "address": ("address", "address1", "street", "streetaddress", "addressline1"),
    "address2": ("address2", "addressline2", "suite", "apt"),
    "line1": ("address", "address1", "street", "addressline1"),
    "line2": ("address2", "addressline2", "suite"),
    "zip": ("zip", "zipcode", "postalcode", "postcode"),
    "payer_id": ("payerid", "payercode", "insuranceid", "payer"),
    "member_id": ("memberid", "subscriberid", "policynumber", "policyno"),
    "group_number": ("group", "groupno", "groupnumber", "groupid"),
    "name": ("name", "fullname", "title"),
    "npi": ("npi", "npinumber"),
    "notes": ("notes", "note", "comments", "comment", "remarks"),
    "quantity": ("qty", "quantity", "count"),
    "code": ("code", "hcpcs", "itemcode", "sku"),
}


def suggest_mapping(spec: KindSpec, header: Sequence[str]) -> dict[str, str]:
    """For each header, the kind's column it most likely fills, or empty. A column is
    suggested for one header at most: an exact name first, then a known other name."""
    columns = [LEGACY_ID, *(c.name for c in spec.columns)]
    taken: set[str] = set()
    found: dict[str, str] = {name: IGNORE for name in header}
    for name in header:
        exact = next((c for c in columns if _norm(c) == _norm(name)), None)
        if exact and exact not in taken:
            found[name] = exact
            taken.add(exact)
    for name in header:
        if found[name]:
            continue
        key = _norm(name)
        for column in columns:
            if column in taken:
                continue
            if key in _SYNONYMS.get(column, ()):
                found[name] = column
                taken.add(column)
                break
    if LEGACY_ID not in taken:
        # The record's id in the old system is most often a header ending in "id".
        for name in header:
            if not found[name] and _norm(name).endswith("id"):
                found[name] = LEGACY_ID
                break
    return found


def clean_mapping(
    spec: KindSpec, header: Sequence[str], mapping: Mapping[str, str]
) -> dict[str, str]:
    """The mapping for this file's headers: a header the file does not have is left out,
    one not named maps to nothing. A name that is not a column of the kind is kept as
    given, so the check says so in words."""
    return {name: str(mapping.get(name, IGNORE) or IGNORE).strip() for name in header}


def mapped_header(header: Sequence[str], mapping: Mapping[str, str]) -> list[str]:
    """The kind's columns the mapping fills, in the file's order."""
    return [mapping[name] for name in header if mapping.get(name)]


def mapping_problems(
    spec: KindSpec, header: Sequence[str], mapping: Mapping[str, str]
) -> list[RowIssue]:
    """What is wrong with the mapping, by the loader's own header check."""
    return [
        RowIssue(field, reason)
        for field, reason in check_header(spec, mapped_header(header, mapping))
    ]


def mapped_row(
    header: Sequence[str], mapping: Mapping[str, str], cells: Sequence[str]
) -> dict[str, str]:
    """A row's values by the kind's column."""
    found: dict[str, str] = {}
    for index, name in enumerate(header):
        column = mapping.get(name)
        if column:
            found[column] = cells[index] if index < len(cells) else ""
    return found


def keep_columns(header: Sequence[str]) -> tuple[list[int], list[str], list[str]]:
    """Which of a file's columns are kept: (their indexes, their names, the names dropped).
    A column named like a social security number is never kept, nor a column with no name
    and a name given twice after its first."""
    kept: list[int] = []
    names: list[str] = []
    dropped: list[str] = []
    seen: set[str] = set()
    for index, raw in enumerate(header[:MAX_COLUMNS]):
        name = " ".join(str(raw).split())[:120]
        if looks_like_ssn_column(re.sub(r"[^a-z0-9]+", "_", name.lower())):
            dropped.append(name[:60])
            continue
        if not name or name in seen:
            continue
        seen.add(name)
        kept.append(index)
        names.append(name)
    return kept, names, dropped


def clip(value: object) -> str:
    return str(value if value is not None else "").strip()[:MAX_CELL]
