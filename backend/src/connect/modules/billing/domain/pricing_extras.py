"""Pricing beyond a schedule's own lines: packages priced together, the Medicare fee
schedule by state and ZIP, and lines read from a spreadsheet.

A package is a named set of codes (each with a price type, modifiers and a quantity),
optionally for one order type, with its own price for the whole set or, without one, the
sum of what its items are priced at.

The Medicare DMEPOS fee schedule is a public file: a row per code and modifiers with a
rate per state, non-rural and rural. A person uploads it (saved from the CMS site as CSV)
for the period it starts; the rural ZIP file of the same period says which ZIP codes are
rural. A rate is looked up by the period in force on the day, the code and modifiers, the
patient's state and whether the patient's ZIP is rural.

A spreadsheet of lines (CSV, one line per row, a header naming the columns) is read row by
row; every row's problem is reported with its row number, and nothing is saved while any
row has one.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Literal, get_args
from uuid import UUID, uuid4

from connect.modules.billing.domain.money import clean_cents
from connect.modules.billing.domain.pricing import (
    MAX_LINES,
    MAX_NAME,
    FeeLine,
    PriceAsk,
    Quote,
    check_lines,
    clean_code,
    clean_modifiers,
    clean_price_type,
)
from connect.platform.common.errors import ValidationError

MAX_PACKAGE_ITEMS = 50
MAX_FILE_CHARS = 20_000_000
"""A Medicare file is a few megabytes; anything far larger is not one."""
MAX_ROW_ERRORS = 200

_STATE = re.compile(r"^[A-Z]{2}$")
_ZIP = re.compile(r"^\d{5}$")
_RATE_COLUMN = re.compile(r"^([A-Z]{2})\s*\((NR|R)\)$")


# ---- packages -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PackageItem:
    code: str
    quantity: int = 1
    price_type: str = ""
    modifiers: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class FeePackage:
    id: UUID
    tenant_id: UUID
    name: str
    items: tuple[PackageItem, ...]
    created_at: datetime
    updated_at: datetime
    order_type: str = ""
    """A code of the order type list; empty for any order type."""
    price_cents: int | None = None
    """The price of the whole set. None: the sum of its items' prices."""
    active: bool = True
    note: str = ""
    created_by: UUID | None = None
    updated_by: UUID | None = None


def clean_package_item(item: PackageItem) -> PackageItem:
    code = clean_code(item.code, "a package item")
    if not 1 <= item.quantity <= 999:
        raise ValidationError(f"the quantity of {code} is 1 to 999")
    return PackageItem(
        code=code,
        quantity=item.quantity,
        price_type=clean_price_type(item.price_type),
        modifiers=clean_modifiers(item.modifiers, code),
    )


def clean_package(package: FeePackage) -> FeePackage:
    name = " ".join(package.name.split())
    if not name:
        raise ValidationError("give the package a name")
    if len(name) > MAX_NAME:
        raise ValidationError(f"a name is at most {MAX_NAME} characters")
    if not package.items:
        raise ValidationError("a package has at least one item")
    if len(package.items) > MAX_PACKAGE_ITEMS:
        raise ValidationError(f"a package has at most {MAX_PACKAGE_ITEMS} items")
    items = tuple(clean_package_item(item) for item in package.items)
    keys = [(i.code, i.price_type, tuple(sorted(i.modifiers))) for i in items]
    if len(set(keys)) != len(keys):
        raise ValidationError("a package lists each code once: raise its quantity instead")
    price = package.price_cents
    if price is not None:
        price = clean_cents(price, "the package price")
    order_type = package.order_type.strip().upper()
    if len(order_type) > 20:
        raise ValidationError("an order type is at most 20 characters")
    return FeePackage(
        id=package.id,
        tenant_id=package.tenant_id,
        name=name,
        items=items,
        created_at=package.created_at,
        updated_at=package.updated_at,
        order_type=order_type,
        price_cents=price,
        active=package.active,
        note=" ".join(package.note.split())[:500],
        created_by=package.created_by,
        updated_by=package.updated_by,
    )


def package_asks(package: FeePackage, day: date) -> list[PriceAsk]:
    return [
        PriceAsk(
            code=item.code,
            day=day,
            price_type=item.price_type,
            modifiers=item.modifiers,
            quantity=item.quantity,
        )
        for item in package.items
    ]


@dataclass(frozen=True, slots=True)
class PackageQuote:
    package: FeePackage
    quotes: tuple[Quote, ...]
    items_cents: int
    """What the items add up to at their own prices (an unpriced item counts nothing)."""
    price_cents: int
    """The package's price, else what the items add up to."""
    unpriced: tuple[str, ...]
    """Codes no schedule has a price for."""

    @property
    def difference_cents(self) -> int:
        """The package price less the items' own prices: negative is a discount."""
        return self.price_cents - self.items_cents


def package_quote(package: FeePackage, quotes: Sequence[Quote]) -> PackageQuote:
    items = sum(q.total_cents or 0 for q in quotes)
    return PackageQuote(
        package=package,
        quotes=tuple(quotes),
        items_cents=items,
        price_cents=package.price_cents if package.price_cents is not None else items,
        unpriced=tuple(q.code for q in quotes if not q.found),
    )


def fits_order(package: FeePackage, order_type: str, codes: Iterable[str]) -> bool:
    """A package fits an order when it is active, for the order's type (or any), and the
    order has every one of its codes."""
    have = set(codes)
    return (
        package.active
        and package.order_type in ("", order_type.strip().upper())
        and all(item.code in have for item in package.items)
    )


# ---- reading CSV ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RowError:
    row: int
    """The row number in the file, the header being row 1."""
    problem: str


def _rows(text: str) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    if len(text) > MAX_FILE_CHARS:
        raise ValidationError("the file is too large")
    reader = csv.reader(io.StringIO(text.lstrip("﻿")))
    try:
        header = next(reader)
    except StopIteration as empty:
        raise ValidationError("the file is empty") from empty
    names = [" ".join(h.split()).lower() for h in header]
    rows: list[tuple[int, dict[str, str]]] = []
    for number, values in enumerate(reader, start=2):
        if not any(v.strip() for v in values):
            continue
        rows.append(
            (
                number,
                {n: (values[i].strip() if i < len(values) else "") for i, n in enumerate(names)},
            )
        )
    return names, rows


def _money(value: str, what: str) -> int | None:
    text = value.replace("$", "").replace(",", "").strip()
    if not text:
        return None
    try:
        amount = Decimal(text)
    except InvalidOperation as bad:
        raise ValidationError(f"{what} is not an amount") from bad
    if amount < 0:
        raise ValidationError(f"{what} cannot be negative")
    return clean_cents(int((amount * 100).quantize(Decimal(1))), what)


def _whole(value: str, what: str) -> int | None:
    text = value.strip()
    if not text:
        return None
    if not text.isdigit():
        raise ValidationError(f"{what} is a whole number")
    return int(text)


def _yes(value: str) -> bool:
    return value.strip().lower() in ("y", "yes", "true", "1", "x")


def _day(value: str, what: str) -> date | None:
    text = value.strip()
    if not text:
        return None
    for shape in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, shape).date()
        except ValueError:
            continue
    raise ValidationError(f"{what} is a date like 2026-01-31 or 01/31/2026")


LINE_COLUMNS = (
    "code",
    "price type",
    "modifiers",
    "charge",
    "allowed",
    "cost",
    "max units",
    "authorization",
    "rental from",
    "rental to",
    "starts",
    "ends",
    "alert",
    "claim note",
    "default type",
    "medicare allowed",
)
"""The columns a schedule spreadsheet may have; code and charge are needed."""


def _mapped(
    names: list[str], rows: list[tuple[int, dict[str, str]]], columns: Mapping[str, str]
) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    """The file's columns renamed by a saved column map (t_0107). A column mapped to nothing
    is left out; a column the map does not name keeps its own name."""
    rename = {" ".join(k.split()).lower(): " ".join(v.split()).lower() for k, v in columns.items()}
    kept = [n for n in names if rename.get(n, n)]
    new_names = [rename.get(n, n) for n in kept]
    new_rows = [(number, {rename.get(n, n): row.get(n, "") for n in kept}) for number, row in rows]
    return new_names, new_rows


def read_lines(
    text: str, columns: Mapping[str, str] | None = None
) -> tuple[list[FeeLine], list[RowError]]:
    """The fee lines of a spreadsheet, and each row's problem. Modifiers are separated by
    spaces, commas or semicolons; yes/no columns take Y, yes, true or 1. A column map, when
    given, renames the file's own columns first."""
    names, rows = _rows(text)
    if columns:
        names, rows = _mapped(names, rows, columns)
    missing = [n for n in ("code", "charge") if n not in names]
    if missing:
        raise ValidationError(f"the file needs a {missing[0]} column")
    unknown = [n for n in names if n and n not in LINE_COLUMNS]
    if unknown:
        raise ValidationError(f"{unknown[0][:30]} is not a column this import reads")
    if len(rows) > MAX_LINES:
        raise ValidationError(f"a schedule can have at most {MAX_LINES} lines")
    lines: list[FeeLine] = []
    errors: list[RowError] = []
    for number, row in rows:
        try:
            charge = _money(row.get("charge", ""), "the charge")
            if charge is None:
                raise ValidationError("the charge is needed")
            line = FeeLine(
                id=uuid4(),
                code=row.get("code", ""),
                charge_cents=charge,
                price_type=row.get("price type", ""),
                authorization_required=_yes(row.get("authorization", "")),
                allowed_cents=_money(row.get("allowed", ""), "the allowed amount"),
                max_units=_whole(row.get("max units", ""), "the units") or 0,
                modifiers=tuple(re.split(r"[\s,;]+", row.get("modifiers", "").strip()))
                if row.get("modifiers", "").strip()
                else (),
                rental_month_from=_whole(row.get("rental from", ""), "the first rental month"),
                rental_month_to=_whole(row.get("rental to", ""), "the last rental month"),
                starts_on=_day(row.get("starts", ""), "the start"),
                ends_on=_day(row.get("ends", ""), "the end"),
                cost_cents=_money(row.get("cost", ""), "the cost"),
                alert=row.get("alert", ""),
                narrative=row.get("claim note", ""),
                preferred=_yes(row.get("default type", "")),
                medicare_allowed=_yes(row.get("medicare allowed", "")),
            )
            lines.append(check_lines([line])[0])
        except ValidationError as problem:
            if len(errors) < MAX_ROW_ERRORS:
                errors.append(RowError(number, str(problem)))
    if not errors:
        try:
            check_lines(lines)
        except ValidationError as problem:
            errors.append(RowError(0, str(problem)))
    return lines, errors


# ---- the Medicare fee schedule ---------------------------------------------------------------

MedicarePart = Literal["rates", "rural_zips"]
MEDICARE_PARTS: tuple[MedicarePart, ...] = get_args(MedicarePart)


@dataclass(frozen=True, slots=True)
class MedicareRate:
    code: str
    modifiers: str
    """The modifiers as the file gives them, sorted and joined by a space; empty for none."""
    state: str
    rural: bool
    cents: int


@dataclass(frozen=True, slots=True)
class MedicarePeriod:
    id: UUID
    tenant_id: UUID
    starts_on: date
    created_at: datetime
    name: str = ""
    rates: int = 0
    rural_zips: int = 0
    rates_file: str = ""
    zips_file: str = ""
    created_by: UUID | None = None
    updated_at: datetime | None = None


def modifier_key(modifiers: Iterable[str]) -> str:
    return " ".join(sorted(m.strip().upper() for m in modifiers if m.strip()))


def read_medicare_rates(text: str) -> tuple[list[MedicareRate], list[RowError]]:
    """The rates of the DMEPOS fee schedule file: a HCPCS column, one or two modifier
    columns, and a column per state and area named like "AL (NR)" and "AL (R)". Empty
    rate cells are skipped."""
    names, rows = _rows(text)
    upper = [n.upper() for n in names]
    if "HCPCS" not in upper:
        raise ValidationError("the file needs a HCPCS column: is it the DMEPOS fee schedule?")
    rate_columns = [
        (n, m.group(1), m.group(2) == "R")
        for n, u in zip(names, upper, strict=True)
        if (m := _RATE_COLUMN.match(u))
    ]
    if not rate_columns:
        raise ValidationError('the file has no state columns like "AL (NR)"')
    code_col = names[upper.index("HCPCS")]
    mod_cols = [
        n
        for n, u in zip(names, upper, strict=True)
        if u in ("MOD", "MOD2", "MODIFIER", "MODIFIER 2")
    ]
    found: dict[tuple[str, str, str, bool], MedicareRate] = {}
    errors: list[RowError] = []
    for number, row in rows:
        try:
            code = clean_code(row[code_col], "a row")
            modifiers = modifier_key(clean_modifiers([row.get(c, "") for c in mod_cols], code))
            for column, state, rural in rate_columns:
                cents = _money(row.get(column, ""), f"the {state} rate")
                if cents is None:
                    continue
                found[(code, modifiers, state, rural)] = MedicareRate(
                    code, modifiers, state, rural, cents
                )
        except ValidationError as problem:
            if len(errors) < MAX_ROW_ERRORS:
                errors.append(RowError(number, str(problem)))
    return list(found.values()), errors


def read_rural_zips(text: str) -> tuple[list[str], list[RowError]]:
    """The rural ZIP codes of the DMEPOS rural ZIP file: a column named like "ZIP" or
    "ZIP code"; ZIP+4 codes count by their first five digits."""
    names, rows = _rows(text)
    column = next((n for n in names if n.replace(" ", "").startswith("zip")), None)
    if column is None:
        raise ValidationError("the file needs a ZIP column")
    found: set[str] = set()
    errors: list[RowError] = []
    for number, row in rows:
        digits = "".join(ch for ch in row.get(column, "") if ch.isdigit())
        zip5 = digits[:5].zfill(5) if 3 <= len(digits) <= 5 else digits[:5]
        if not _ZIP.match(zip5):
            if len(errors) < MAX_ROW_ERRORS:
                errors.append(RowError(number, "not a ZIP code"))
            continue
        found.add(zip5)
    return sorted(found), errors


def clean_state(value: str) -> str:
    state = value.strip().upper()
    if not _STATE.match(state):
        raise ValidationError("a state is its two-letter code")
    return state


def clean_zip(value: str) -> str:
    digits = "".join(ch for ch in value if ch.isdigit())[:5]
    if not _ZIP.match(digits):
        raise ValidationError("a ZIP code is five digits")
    return digits


def period_on(periods: Iterable[MedicarePeriod], day: date) -> MedicarePeriod | None:
    """The period in force on a day: the latest that starts by then and has rates."""
    starting = [p for p in periods if p.starts_on <= day and p.rates]
    return max(starting, key=lambda p: p.starts_on) if starting else None


@dataclass(frozen=True, slots=True)
class MedicareAnswer:
    code: str
    modifiers: str
    state: str
    zip: str
    rural: bool
    day: date
    cents: int | None
    period_id: UUID | None = None
    period_starts: date | None = None
    why: str = ""


@dataclass(frozen=True, slots=True)
class ImportPreview:
    lines: tuple[FeeLine, ...]
    errors: tuple[RowError, ...]
    added: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class InactivationPreview:
    """What taking lines out of a schedule touches: the lines and the open orders that use
    their codes (and so may be priced by them)."""

    lines: tuple[FeeLine, ...]
    orders: tuple[tuple[UUID, str, tuple[str, ...]], ...] = field(default_factory=tuple)
    """Each open order's id, number and the codes it uses."""
