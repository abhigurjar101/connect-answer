"""The neutral load format: one CSV file per record kind and a manifest.

A load folder holds `manifest.json` and one UTF-8 CSV file per kind it carries, with a
header row. Each kind's columns are fixed here, in code; an unknown column refuses the
file. Every row has a `legacy_id`, the record's id in the system it came from, unique in
its file. A column that names another kind's record holds that record's `legacy_id`.
Files a document row names sit under the folder, by a path relative to it.

The kinds are loaded in the order below: each needs only kinds before it. The format is
documented, column by column, in `AIDocs/04-Modules/loader/README.md`. It mirrors no other
system's names.

Cleaning is pure: the same text gives the same value, or the same problem, whose words
never repeat the value.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

ColumnType = Literal["text", "date", "int", "bool", "list", "ref"]

FORMAT = "connect-load/1"
MANIFEST = "manifest.json"
MAX_ROWS = 200_000
MAX_TEXT = 500
_SSN_NAME = re.compile(r"(^|_)(ssn|social|social_security|sin|tin)(_|$)")
_SSN_VALUE = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")
_LEGACY_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,119}$")


@dataclass(frozen=True, slots=True)
class Column:
    name: str
    type: ColumnType = "text"
    required: bool = False
    limit: int = 200
    ref: str = ""
    """For a `ref` column: the kind whose `legacy_id` it holds."""
    sensitive: bool = False
    """Sealed by its owner module; never named with its value in a problem."""


@dataclass(frozen=True, slots=True)
class KindSpec:
    kind: str
    columns: tuple[Column, ...]
    owner: str
    """The module whose service makes the record."""
    group: str = ""
    """For a kind saved as one set per parent (a fee schedule's lines): the `ref` column
    naming the parent."""

    @property
    def file(self) -> str:
        return f"{self.kind}.csv"

    def column(self, name: str) -> Column | None:
        return next((c for c in self.columns if c.name == name), None)


def _c(name: str, type: ColumnType = "text", **kwargs: Any) -> Column:
    return Column(name, type, **kwargs)


_ADDRESS = (_c("line1"), _c("line2"), _c("city"), _c("state", limit=2), _c("zip", limit=10))

KINDS: tuple[KindSpec, ...] = (
    KindSpec(
        "reference_values",
        (
            _c("list_owner", required=True, limit=40),
            _c("list_key", required=True, limit=60),
            _c("code", required=True, limit=40),
            _c("label", required=True),
            _c("active", "bool"),
        ),
        "reference",
    ),
    KindSpec(
        "branches",
        (
            _c("name", required=True),
            *_ADDRESS,
            _c("phone", limit=20),
            _c("npi", limit=10),
            _c("tax_id", limit=20, sensitive=True),
            _c("ptan", limit=15),
            _c("taxonomy_code", limit=10),
            _c("time_zone", limit=64),
            _c("default_billing", "bool"),
        ),
        "tenants",
    ),
    KindSpec(
        "directory_people",
        (
            _c("first_name", required=True, limit=45),
            _c("last_name", required=True, limit=45),
            _c("credential", limit=20),
            _c("npi", limit=10),
            _c("specialty", limit=60),
            _c("phone", limit=20),
            _c("fax", limit=20),
            _c("email", limit=120),
            *_ADDRESS,
            _c("practice_name"),
            _c("notes", limit=MAX_TEXT),
        ),
        "directory",
    ),
    KindSpec(
        "directory_places",
        (
            _c("name", required=True),
            _c("kind", limit=40),
            _c("npi", limit=10),
            _c("phone", limit=20),
            _c("fax", limit=20),
            *_ADDRESS,
            _c("notes", limit=MAX_TEXT),
        ),
        "directory",
    ),
    KindSpec(
        "payers",
        (
            _c("payer_id", required=True, limit=40),
            _c("name", required=True),
            _c("phone", limit=20),
            _c("fax", limit=20),
            _c("claims_address", limit=MAX_TEXT),
            _c("website", limit=200),
            _c("medicare", "bool"),
            _c("appeal_days", "int"),
            _c("notes", limit=MAX_TEXT),
        ),
        "coverage",
    ),
    KindSpec(
        "contacts",
        (
            _c("first_name", required=True, limit=45, sensitive=True),
            _c("middle_name", limit=45, sensitive=True),
            _c("last_name", required=True, limit=45, sensitive=True),
            _c("dob", "date", sensitive=True),
            _c("gender", limit=10),
            _c("phone", limit=20, sensitive=True),
            _c("mobile", limit=20, sensitive=True),
            _c("email", limit=120, sensitive=True),
            _c("address", sensitive=True),
            _c("address2", sensitive=True),
            _c("city", sensitive=True),
            _c("state", limit=2),
            _c("zip", limit=10, sensitive=True),
        ),
        "contacts",
    ),
    KindSpec(
        "contact_links",
        (
            _c("contact", "ref", required=True, ref="contacts"),
            _c("linked_contact", "ref", required=True, ref="contacts"),
            _c("kind", required=True, limit=10),
            _c("notes", limit=MAX_TEXT, sensitive=True),
        ),
        "contacts",
    ),
    KindSpec(
        "policies",
        (
            _c("contact", "ref", required=True, ref="contacts"),
            _c("level", required=True, limit=10),
            _c("payer_id", limit=40),
            _c("member_id", limit=40, sensitive=True),
            _c("group_number", limit=40, sensitive=True),
            _c("starts", "date"),
            _c("ends", "date"),
        ),
        "coverage",
    ),
    KindSpec(
        "orders",
        (
            _c("contact", "ref", required=True, ref="contacts"),
            _c("branch", "ref", ref="branches"),
            _c("order_type", limit=20),
            _c("order_date", "date"),
            _c("needed_date", "date"),
            _c("self_pay", "bool"),
            _c("prescriber_name", limit=120),
            _c("prescriber_npi", limit=10),
            _c("external_id", limit=80),
        ),
        "orders",
    ),
    KindSpec(
        "order_items",
        (
            _c("order", "ref", required=True, ref="orders"),
            _c("code", required=True, limit=20),
            _c("quantity", "int"),
            _c("charge_cents", "int"),
            _c("price_type", limit=10),
            _c("modifiers", "list"),
        ),
        "orders",
    ),
    KindSpec(
        "authorizations",
        (
            _c("order", "ref", required=True, ref="orders"),
            _c("payer_id", required=True, limit=40),
            _c("kind", required=True, limit=20),
            _c("channel", required=True, limit=20),
            _c("reference", limit=80),
            _c("number", limit=80),
            _c("starts", "date"),
            _c("ends", "date"),
            _c("units", "int"),
        ),
        "coverage",
    ),
    KindSpec(
        "documents",
        (
            _c("owner_kind", required=True, limit=20),
            _c("owner", required=True, limit=120),
            _c("kind", required=True, limit=20),
            _c("title"),
            _c("file", required=True, limit=300),
            _c("content_type", required=True, limit=60),
            _c("sha256", required=True, limit=64),
        ),
        "documents",
    ),
    KindSpec(
        "inventory_locations",
        (
            _c("code", required=True, limit=40),
            _c("name", required=True),
            _c("kind", required=True, limit=20),
            _c("branch", "ref", ref="branches"),
        ),
        "inventory",
    ),
    KindSpec(
        "inventory_items",
        (
            _c("code", required=True, limit=40),
            _c("name", required=True),
            _c("billing_code", limit=20),
            _c("manufacturer", limit=120),
            _c("unit", limit=20),
            _c("serialized", "bool"),
            _c("lot_tracked", "bool"),
            _c("reorder_point", "int"),
        ),
        "inventory",
    ),
    KindSpec(
        "inventory_stock",
        (
            _c("item", "ref", required=True, ref="inventory_items"),
            _c("location", "ref", required=True, ref="inventory_locations"),
            _c("quantity", "int", required=True),
            _c("lot", limit=40),
            _c("expires_on", "date"),
        ),
        "inventory",
    ),
    KindSpec(
        "fee_schedules",
        (
            _c("name", required=True),
            _c("payer_id", limit=40),
            _c("branch", "ref", ref="branches"),
            _c("region", limit=20),
            _c("currency", limit=3),
        ),
        "billing",
    ),
    KindSpec(
        "fee_lines",
        (
            _c("schedule", "ref", required=True, ref="fee_schedules"),
            _c("code", required=True, limit=20),
            _c("charge_cents", "int", required=True),
            _c("allowed_cents", "int"),
            _c("price_type", limit=10),
            _c("modifiers", "list"),
            _c("rental_month_from", "int"),
            _c("rental_month_to", "int"),
        ),
        "billing",
        group="schedule",
    ),
    KindSpec(
        "vendors",
        (
            _c("name", required=True),
            _c("code", limit=40),
            _c("email", limit=120),
            _c("phone", limit=20),
            _c("terms_days", "int"),
            _c("currency", limit=3),
            _c("active", "bool"),
        ),
        "payables",
    ),
    # Order types and their AI configs are kept by orders as drafts a person accepts or
    # dismisses; a load never overwrites a type or a config already there.
    KindSpec(
        "order_types",
        (
            _c("code", required=True, limit=20),
            _c("name", required=True, limit=80),
            _c("description", limit=1000),
            _c("parent_code", limit=20),
            _c("delivery_type", limit=20),
            _c("urgency", limit=20),
            _c("service_kind", limit=20),
            _c("effective_from", "date"),
            _c("effective_to", "date"),
            _c("claim_route", limit=40),
            _c("tags", "list"),
            _c("skip_billing_validation", "bool"),
            _c("skip_insurance_claim", "bool"),
            _c("appointment_minutes", "int"),
            _c("legacy_status", limit=80),
            _c("legacy_flags", "list", limit=40),
        ),
        "orders",
    ),
    KindSpec(
        "order_type_ai_configs",
        (
            _c("order_type", "ref", ref="order_types"),
            _c("order_type_code", limit=20),
            _c("name", required=True, limit=80),
            _c("kind", limit=20),
            _c("minimum_percent", "int"),
            _c("rule_url", limit=300),
            _c("active", "bool"),
            _c("minimum_score", limit=20),
            _c("default_config", "bool"),
            _c("payer_legacy_ids", limit=2000),
            _c("rule_version", limit=20),
            _c("plan_coverage_tags", limit=1000),
            _c("instructions", limit=20000),
        ),
        "orders",
    ),
)
"""Every kind, in the order it is loaded."""
BY_KIND: dict[str, KindSpec] = {spec.kind: spec for spec in KINDS}
DOCUMENT_OWNERS: dict[str, str] = {"contact": "contacts", "order": "orders"}
"""What a document row's `owner_kind` names, and the kind whose `legacy_id` its `owner`
holds."""


class RowProblem(Exception):
    """Why a row or one of its fields is refused, in words without its value."""

    def __init__(self, field: str, reason: str) -> None:
        super().__init__(reason)
        self.field = field
        self.reason = reason


def looks_like_ssn_column(name: str) -> bool:
    return bool(_SSN_NAME.search(name.strip().lower()))


def check_header(spec: KindSpec, header: list[str]) -> list[tuple[str, str]]:
    """The problems with a file's header: (field, reason). Any problem refuses the file."""
    problems: list[tuple[str, str]] = []
    seen: set[str] = set()
    for raw in header:
        name = raw.strip()
        if looks_like_ssn_column(name):
            problems.append(
                (name[:60], "social security numbers are not stored: remove this column")
            )
            continue
        if name in seen:
            problems.append((name[:60], "the column is given twice"))
        seen.add(name)
        if name != "legacy_id" and spec.column(name) is None:
            problems.append((name[:60], f"{spec.file} has no column of this name"))
    if "legacy_id" not in seen:
        problems.append(("legacy_id", "every file has a legacy_id column"))
    for column in spec.columns:
        if column.required and column.name not in seen:
            problems.append((column.name, "this column is required"))
    return problems


def _value(column: Column, raw: str) -> Any:
    text = raw.strip()
    if not text:
        if column.required:
            raise RowProblem(column.name, "a value is required")
        return [] if column.type == "list" else None if column.type != "text" else ""
    if len(text) > column.limit and column.type in ("text", "ref"):
        raise RowProblem(column.name, f"at most {column.limit} characters")
    if _SSN_VALUE.search(text):
        raise RowProblem(column.name, "looks like a social security number, which is not stored")
    if column.type == "date":
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError:
            raise RowProblem(column.name, "not a date (year-month-day)") from None
    if column.type == "int":
        if not re.fullmatch(r"-?\d{1,12}", text):
            raise RowProblem(column.name, "not a whole number")
        return int(text)
    if column.type == "bool":
        lowered = text.lower()
        if lowered in ("true", "yes", "y", "1"):
            return True
        if lowered in ("false", "no", "n", "0"):
            return False
        raise RowProblem(column.name, "not true or false")
    if column.type == "list":
        parts = [p.strip() for p in text.split("|") if p.strip()]
        if len(parts) > 10:
            raise RowProblem(column.name, "at most 10 values, joined by |")
        return parts
    return " ".join(text.split())


def clean_row(spec: KindSpec, raw: Mapping[str, str]) -> dict[str, Any]:
    """A row's values by column, typed. Raises `RowProblem`."""
    legacy_id = (raw.get("legacy_id") or "").strip()
    if not _LEGACY_ID.match(legacy_id):
        raise RowProblem("legacy_id", "a legacy_id is 1 to 120 letters, digits and _ . : / -")
    cleaned: dict[str, Any] = {"legacy_id": legacy_id}
    for column in spec.columns:
        cleaned[column.name] = _value(column, raw.get(column.name) or "")
    if spec.kind == "documents":
        if cleaned["owner_kind"] not in DOCUMENT_OWNERS:
            raise RowProblem("owner_kind", "a document belongs to a contact or an order")
        if not re.fullmatch(r"[0-9a-f]{64}", str(cleaned["sha256"]).lower()):
            raise RowProblem("sha256", "not a SHA-256 in hexadecimal")
        cleaned["sha256"] = str(cleaned["sha256"]).lower()
    return cleaned


def references(spec: KindSpec, row: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    """The records a row names: (field, kind, legacy_id)."""
    found: list[tuple[str, str, str]] = []
    for column in spec.columns:
        if column.type == "ref" and row.get(column.name):
            found.append((column.name, column.ref, str(row[column.name])))
    if spec.kind == "documents":
        found.append(("owner", DOCUMENT_OWNERS[str(row["owner_kind"])], str(row["owner"])))
    return found


def canonical(spec: KindSpec, row: Mapping[str, Any]) -> str:
    """The row as one line of text, the same for the same values: what its fingerprint
    is taken of."""
    parts = [spec.kind, str(row["legacy_id"])]
    for column in spec.columns:
        value = row.get(column.name)
        parts.append(f"{column.name}={'|'.join(value) if isinstance(value, list) else value}")
    return "\x1f".join(parts)
