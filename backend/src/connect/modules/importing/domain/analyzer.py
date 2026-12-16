"""Structural analysis for raw uploaded tables: banners, blank rows, missing/duplicate headers."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from connect.modules.importing.domain.models import FieldDataType
from connect.modules.importing.domain.normalizers import infer_column_type, normalize_email
from connect.modules.importing.domain.security import sanitize_for_prompt
from connect.platform.common.errors import ValidationError

_SUMMARY_PREFIXES = ("total", "subtotal", "grand total", "count:", "summary")
_EMAIL_HINT = re.compile(r"^[^@\s]+@[^@\s.]+\.[^@\s.]+$")


@dataclass(frozen=True, slots=True)
class ParsedTable:
    """Normalized rectangular table ready for mapping and row profiling."""

    sheet_name: str
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    made_up_headers: bool = False
    detected_encoding: str = "utf-8"
    banner_rows_skipped: int = 0


@dataclass(frozen=True, slots=True)
class ColumnProfile:
    """Bounded column profile used for deterministic & LLM semantic mapping."""

    index: int
    header: str
    inferred_type: FieldDataType
    non_empty_count: int
    samples: tuple[str, ...]


def _is_summary_row(cells: Sequence[str]) -> bool:
    non_empty = [cell.strip() for cell in cells if cell.strip()]
    if not non_empty:
        return True
    first = non_empty[0].lower()
    if any(first == prefix or first.startswith(prefix + " ") for prefix in _SUMMARY_PREFIXES):
        # Treat as summary only when there is no email in the row.
        return not any(_EMAIL_HINT.match(cell) for cell in non_empty)
    return False


def _header_score(row: Sequence[str], following_rows: Sequence[Sequence[str]]) -> float:
    non_empty = [cell.strip() for cell in row if cell.strip()]
    if not non_empty:
        return -10.0
    if any(_EMAIL_HINT.match(cell) for cell in non_empty):
        return -5.0
    width_ratio = len(non_empty) / max(1, len(row))
    unique_ratio = len({cell.lower() for cell in non_empty}) / len(non_empty)
    pure_numeric = sum(1 for cell in non_empty if cell.replace(".", "", 1).isdigit())
    numeric_penalty = (pure_numeric / len(non_empty)) * 2.0
    # Banner rows typically span only 1-2 cells above a much wider data grid.
    max_below = max(
        (sum(1 for c in r if c.strip()) for r in following_rows[:5]), default=len(non_empty)
    )
    banner_penalty = 3.0 if len(non_empty) <= 2 and max_below >= 3 else 0.0
    return width_ratio * 2.0 + unique_ratio - numeric_penalty - banner_penalty


def _disambiguate_headers(raw_headers: Sequence[str]) -> tuple[str, ...]:
    seen: dict[str, int] = {}
    out: list[str] = []
    for idx, cell in enumerate(raw_headers, start=1):
        label = " ".join(cell.strip().split()) or f"Column {idx}"
        key = label.lower()
        count = seen.get(key, 0) + 1
        seen[key] = count
        out.append(label if count == 1 else f"{label} ({count})")
    return tuple(out)


def detect_header_and_clean(
    raw_rows: list[list[str]],
    *,
    sheet_name: str = "",
    detected_encoding: str = "utf-8",
    max_rows: int = 100_000,
    max_columns: int = 120,
) -> ParsedTable:
    """Drop blank/banner/summary rows, identify headers, and disambiguate duplicate names."""
    cleaned = [
        [cell.strip() for cell in row[:max_columns]]
        for row in raw_rows
        if any(cell.strip() for cell in row[:max_columns])
    ]
    if not cleaned:
        raise ValidationError("this file is empty")
    if len(cleaned) > max_rows + 1:
        raise ValidationError(f"a file can hold at most {max_rows} rows. Split it")

    width = max(len(row) for row in cleaned)
    padded = [row + [""] * (width - len(row)) for row in cleaned]

    # Pick the best header candidate among the top rows (skips report title/banner lines).
    probe_limit = min(15, len(padded))
    best_idx = 0
    best_score = -100.0
    for idx in range(probe_limit):
        score = _header_score(padded[idx], padded[idx + 1 :])
        if score > best_score:
            best_score = score
            best_idx = idx

    first = padded[best_idx]
    looks_like_data = any(normalize_email(cell)[1] == "" and "@" in cell for cell in first if cell)
    if looks_like_data or best_score < 0:
        headers = tuple(f"Column {n}" for n in range(1, width + 1))
        body = padded[best_idx:]
        made_up = True
    else:
        headers = _disambiguate_headers(first)
        body = padded[best_idx + 1 :]
        made_up = False

    # Strip trailing summary/subtotal rows if present.
    while body and _is_summary_row(body[-1]):
        body.pop()

    if not body:
        raise ValidationError("this file contains headers but no data rows")

    return ParsedTable(
        sheet_name=sheet_name,
        headers=headers,
        rows=tuple(tuple(row) for row in body),
        made_up_headers=made_up,
        detected_encoding=detected_encoding,
        banner_rows_skipped=best_idx,
    )


def profile_columns(table: ParsedTable, *, sample_rows: int = 50) -> list[ColumnProfile]:
    """Summarize each column's type, population, and sanitized sample snippets."""
    sample_slice = table.rows[:sample_rows]
    profiles: list[ColumnProfile] = []
    for idx, header in enumerate(table.headers):
        col_values = [
            row[idx].strip() for row in sample_slice if idx < len(row) and row[idx].strip()
        ]
        inferred = infer_column_type(col_values)
        unique_samples: list[str] = []
        seen: set[str] = set()
        for val in col_values:
            safe = sanitize_for_prompt(val, max_len=80)
            if safe and safe.lower() not in seen:
                seen.add(safe.lower())
                unique_samples.append(safe)
            if len(unique_samples) >= 5:
                break
        profiles.append(
            ColumnProfile(
                index=idx,
                header=header,
                inferred_type=inferred,
                non_empty_count=len(col_values),
                samples=tuple(unique_samples),
            )
        )
    return profiles
