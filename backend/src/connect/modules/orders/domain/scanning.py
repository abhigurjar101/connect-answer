"""Serial and lot capture at fulfilment: reading a scanned barcode, matching it to the
order's items and the organization's stock items, and the warnings a person sees.

A scan is what a barcode scanner (a keyboard-wedge scanner on the web, the phone's camera
on the mobile app) typed. Three shapes are read:

- **GS1** (the UDI format most devices use): application identifiers, with brackets as
  printed under the barcode (`(01)00812345678906(17)270101(10)LOT7(21)SN9`) or as the
  scanner sends them (`01008123456789061727010110LOT7<GS>21SN9`, a group separator
  ending each variable field, often with a `]d2`, `]C1` or `]Q3` symbology prefix). The
  device identifier is the GTIN-14 in `(01)`; its check digit is checked.
- **HIBCC** (`+` first): the labeler and product code are the device identifier; the
  rest is kept as written.
- **Plain**: anything else is a serial number as printed.

Scanning is optional. An item needs a scan only when the organization switches "serial
required" (or "lot required") on for that stock item; delivering an order then waits for
each unit's scan. Nothing here stops a delivery on its own.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

ScanKind = Literal["gs1", "hibcc", "plain"]
ScanSource = Literal["web", "mobile"]
SCAN_SOURCES: tuple[ScanSource, ...] = get_args(ScanSource)
ScanStatus = Literal["kept", "removed"]
ScanWarning = Literal[
    "unknown_item",
    "wrong_item",
    "serial_used",
    "already_scanned",
    "line_full",
    "expired",
    "bad_check_digit",
    "no_serial",
]
WARNING_TEXT: Mapping[ScanWarning, str] = {
    "unknown_item": "No stock item matches this barcode.",
    "wrong_item": "This item is not on the order.",
    "serial_used": "This serial number was already delivered on another order.",
    "already_scanned": "This serial number is already scanned on this order.",
    "line_full": "Every unit of this order item is already scanned.",
    "expired": "The lot on this barcode is past its expiry date.",
    "bad_check_digit": "The device identifier's check digit is wrong: scan it again.",
    "no_serial": "This item needs a serial number and the barcode has none.",
}
MAX_RAW = 200
MAX_PART = 60
MAX_IDENTIFIERS = 10
MAX_REASON = 300

GS = "\x1d"
_SYMBOLOGY = re.compile(r"^\][A-Za-z][0-9]")
_DIGITS = re.compile(r"^\d+$")
_PLAIN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-/_ ]{0,59}$")

# Application identifiers read: fixed length, or variable up to a length.
_FIXED: Mapping[str, int] = {"01": 14, "11": 6, "17": 6}
_VARIABLE: Mapping[str, int] = {"10": 20, "21": 20, "240": 30, "30": 8}


def gtin_check_digit(body: str) -> int:
    """The GS1 check digit of the digits before it."""
    total = 0
    for position, char in enumerate(reversed(body)):
        total += int(char) * (3 if position % 2 == 0 else 1)
    return (10 - total % 10) % 10


def clean_gtin(text: str) -> str:
    """A GTIN-8, -12, -13 or -14 as the 14 digits a UDI carries; refused when its check
    digit is wrong."""
    value = "".join(text.split())
    if not _DIGITS.match(value) or len(value) not in (8, 12, 13, 14):
        raise ValidationError("a device identifier (GTIN) is 8, 12, 13 or 14 digits")
    value = value.rjust(14, "0")
    if gtin_check_digit(value[:-1]) != int(value[-1]):
        raise ValidationError(f"{value} has a wrong check digit")
    return value


def clean_identifiers(values: Sequence[str]) -> tuple[str, ...]:
    """Device identifiers of one stock item, each as written for HIBCC or as 14 digits."""
    kept: list[str] = []
    for value in values:
        text = value.strip()
        if not text:
            continue
        cleaned = text.upper() if text.startswith("+") else clean_gtin(text)
        if len(cleaned) > MAX_PART:
            raise ValidationError(f"a device identifier is at most {MAX_PART} characters")
        if cleaned not in kept:
            kept.append(cleaned)
    if len(kept) > MAX_IDENTIFIERS:
        raise ValidationError(f"at most {MAX_IDENTIFIERS} device identifiers per item")
    return tuple(kept)


def _gs1_date(value: str) -> date | None:
    """YYMMDD; day 00 is the month's last day. The century is the one within 50 years of
    2000, as GS1 says for dates on a label."""
    if len(value) != 6 or not value.isdigit():
        return None
    year, month, day = 2000 + int(value[:2]), int(value[2:4]), int(value[4:])
    if year >= 2051:
        year -= 100
    if not 1 <= month <= 12:
        return None
    if day == 0:
        following = date(year + (month == 12), month % 12 + 1, 1)
        return date.fromordinal(following.toordinal() - 1)
    try:
        return date(year, month, day)
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class ScanReading:
    """What a barcode says."""

    raw: str
    kind: ScanKind
    device_identifier: str = ""
    serial: str = ""
    lot: str = ""
    expires_on: date | None = None
    made_on: date | None = None
    check_digit_ok: bool = True
    unread: str = ""
    """Anything after the last application identifier that could be read."""


def _bracketed(text: str) -> list[tuple[str, str]]:
    return [(ai, value) for ai, value in re.findall(r"\((\d{2,4})\)([^(]*)", text)]


def _element_string(text: str) -> tuple[list[tuple[str, str]], str]:
    """A GS1 element string as a scanner sends it; the rest it could not read."""
    found: list[tuple[str, str]] = []
    rest = text
    while rest:
        rest = rest.lstrip(GS)
        if not rest:
            break
        ai = next((k for k in (*_FIXED, *_VARIABLE) if rest.startswith(k)), None)
        if ai is None:
            break
        rest = rest[len(ai) :]
        if ai in _FIXED:
            size = _FIXED[ai]
            value, rest = rest[:size], rest[size:]
        else:
            end = rest.find(GS)
            limit = _VARIABLE[ai]
            if end == -1:
                end = len(rest)
            value, rest = rest[: min(end, limit)], rest[min(end, limit) :]
        found.append((ai, value))
    return found, rest


def parse_scan(text: str) -> ScanReading:
    """Read one scan. Refused only when it is empty or too long."""
    raw = text.replace("\r", "").replace("\n", "").strip()
    raw = raw.replace("<GS>", GS).replace("{GS}", GS)
    if not raw:
        raise ValidationError("scan a barcode first")
    if len(raw) > MAX_RAW:
        raise ValidationError(f"a scan is at most {MAX_RAW} characters")
    body = _SYMBOLOGY.sub("", raw)
    if body.startswith("+"):
        # HIBCC: + labeler (4) product (1-18) unit of measure (1) / ... check character.
        primary = body[1:].split("/", 1)[0]
        return ScanReading(
            raw=raw, kind="hibcc", device_identifier=("+" + primary[:-1]).upper()[:MAX_PART]
        )
    pairs: list[tuple[str, str]] = []
    unread = ""
    if body.startswith("(") and _bracketed(body):
        pairs = _bracketed(body)
    elif len(body) >= 16 and body.startswith("01") and body[2:16].isdigit():
        pairs, unread = _element_string(body)
    if not pairs:
        serial = body.replace(GS, "").strip()
        if not _PLAIN.match(serial):
            raise ValidationError("that scan is not a barcode we can read")
        return ScanReading(raw=raw, kind="plain", serial=serial)
    values = {ai: value.strip() for ai, value in pairs}
    di = values.get("01", "")
    ok = bool(di) and di.isdigit() and len(di) == 14
    ok = ok and gtin_check_digit(di[:-1]) == int(di[-1])
    return ScanReading(
        raw=raw,
        kind="gs1",
        device_identifier=di,
        serial=values.get("21", "")[:MAX_PART],
        lot=values.get("10", "")[:MAX_PART],
        expires_on=_gs1_date(values.get("17", "")),
        made_on=_gs1_date(values.get("11", "")),
        check_digit_ok=ok,
        unread=unread[:MAX_PART],
    )


# ---- what a scan is matched against ------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StockItem:
    """A stock item as `inventory` keeps it, with what orders needs to match a scan."""

    id: UUID
    code: str
    name: str
    billing_code: str = ""
    manufacturer: str = ""
    reference_id: str = ""
    serialized: bool = False
    lot_tracked: bool = False
    active: bool = True


@dataclass(frozen=True, slots=True)
class SerialFact:
    """A serial unit inventory knows by this number."""

    item_id: UUID
    status: str
    order_id: UUID | None = None
    order_item_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class DeviceRecord:
    """A device as AccessGUDID describes it, from the knowledge library."""

    device_identifier: str
    brand: str = ""
    company: str = ""
    model: str = ""
    catalog_number: str = ""
    description: str = ""


@dataclass(frozen=True, slots=True)
class ItemScanSettings:
    """What the organization asks of one stock item at fulfilment. Without a row, nothing:
    scanning it is optional."""

    tenant_id: UUID
    item_id: UUID
    updated_at: datetime
    serial_required: bool = False
    lot_required: bool = False
    device_identifiers: tuple[str, ...] = ()
    updated_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class DeliveryScan:
    """One scan kept on an order's delivery. Removed, never deleted."""

    id: UUID
    tenant_id: UUID
    order_id: UUID
    raw: str
    kind: ScanKind
    status: ScanStatus
    source: ScanSource
    scanned_at: datetime
    scanned_by: UUID | None
    order_item_id: UUID | None = None
    inventory_item_id: UUID | None = None
    device_identifier: str = ""
    serial: str = ""
    lot: str = ""
    expires_on: date | None = None
    made_on: date | None = None
    device: DeviceRecord | None = None
    warnings: tuple[ScanWarning, ...] = ()
    """Warnings a person saw and kept the scan anyway."""
    removed_at: datetime | None = None
    removed_by: UUID | None = None
    remove_reason: str = ""


@dataclass(frozen=True, slots=True)
class OrderLine:
    id: UUID
    code: str
    quantity: int


@dataclass(frozen=True, slots=True)
class Hold:
    """Stock held for an order item (inventory's allocation)."""

    order_item_id: UUID
    item_id: UUID
    serial_id: UUID | None = None
    lot_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class ScanCheck:
    """What a scan matched and what a person should know before keeping it."""

    reading: ScanReading
    order_item_id: UUID | None
    inventory_item_id: UUID | None
    device: DeviceRecord | None
    warnings: tuple[ScanWarning, ...] = ()
    matched_by: str = ""
    """device_identifier, serial, order_item, reference or "" (nothing matched)."""
    candidates: tuple[UUID, ...] = field(default=())
    """Order items it could be for, when more than one."""


def lines_of_item(
    item: StockItem, lines: Sequence[OrderLine], holds: Sequence[Hold]
) -> list[OrderLine]:
    """The order items a stock item fills: those it is held for, else those billed under
    its billing code."""
    held = {h.order_item_id for h in holds if h.item_id == item.id}
    found = [line for line in lines if line.id in held]
    if found:
        return found
    if item.billing_code:
        return [line for line in lines if line.code == item.billing_code]
    return []


def _item_for(
    reading: ScanReading,
    items: Sequence[StockItem],
    settings: Mapping[UUID, ItemScanSettings],
    device: DeviceRecord | None,
    serials: Sequence[SerialFact],
) -> tuple[StockItem | None, str]:
    by_id = {item.id: item for item in items}
    if reading.device_identifier:
        for item_id, setting in settings.items():
            if reading.device_identifier in setting.device_identifiers and item_id in by_id:
                return by_id[item_id], "device_identifier"
    known = [by_id[s.item_id] for s in serials if s.item_id in by_id]
    if len({item.id for item in known}) == 1:
        return known[0], "serial"
    if device is not None:
        names = {n.upper() for n in (device.model, device.catalog_number) if n}
        matched = [
            item
            for item in items
            if names and ({item.code.upper(), item.reference_id.upper()} & names)
        ]
        if len(matched) == 1:
            return matched[0], "reference"
    return None, ""


def check_scan(
    reading: ScanReading,
    *,
    order_id: UUID,
    lines: Sequence[OrderLine],
    holds: Sequence[Hold],
    items: Sequence[StockItem],
    settings: Mapping[UUID, ItemScanSettings],
    serials: Sequence[SerialFact],
    scans: Sequence[DeliveryScan],
    used_elsewhere: bool,
    device: DeviceRecord | None,
    today: date,
    order_item_id: UUID | None = None,
) -> ScanCheck:
    """Match a scan to the order item and stock item, with every warning that applies.

    `serials` are inventory's units of this number; `scans` the order's kept scans;
    `used_elsewhere` whether a kept scan of this serial is on another order."""
    item, matched_by = _item_for(reading, items, settings, device, serials)
    warnings: list[ScanWarning] = []
    if not reading.check_digit_ok and reading.kind == "gs1":
        warnings.append("bad_check_digit")
    line: OrderLine | None = None
    candidates: tuple[UUID, ...] = ()
    if order_item_id is not None:
        line = next((x for x in lines if x.id == order_item_id), None)
        if line is None:
            raise ValidationError("that item is not on the order")
    if item is None:
        if line is None:
            warnings.append("unknown_item")
        else:
            matched_by = "order_item"
    else:
        fits = lines_of_item(item, lines, holds)
        if line is not None:
            if fits and line not in fits:
                warnings.append("wrong_item")
        elif len(fits) == 1:
            line = fits[0]
        elif fits:
            candidates = tuple(x.id for x in fits)
            open_lines = [
                x
                for x in fits
                if sum(1 for s in scans if s.order_item_id == x.id and s.status == "kept")
                < x.quantity
            ]
            line = open_lines[0] if open_lines else fits[0]
        else:
            warnings.append("wrong_item")
    serial = reading.serial
    if serial:
        if any(s.serial == serial and s.status == "kept" for s in scans):
            warnings.append("already_scanned")
        delivered_elsewhere = any(
            s.status in ("delivered", "written_off") and s.order_id != order_id for s in serials
        )
        if used_elsewhere or delivered_elsewhere:
            warnings.append("serial_used")
    elif item is not None:
        setting = settings.get(item.id)
        if setting is not None and setting.serial_required:
            warnings.append("no_serial")
    if reading.expires_on is not None and reading.expires_on < today:
        warnings.append("expired")
    if line is not None:
        kept = sum(1 for s in scans if s.order_item_id == line.id and s.status == "kept")
        if kept >= line.quantity:
            warnings.append("line_full")
    return ScanCheck(
        reading=reading,
        order_item_id=line.id if line is not None else None,
        inventory_item_id=item.id if item is not None else None,
        device=device,
        warnings=tuple(dict.fromkeys(warnings)),
        matched_by=matched_by,
        candidates=candidates,
    )


def clean_reason(text: str) -> str:
    reason = " ".join(text.split())
    if not reason:
        raise ValidationError("say why the scan is removed")
    if len(reason) > MAX_REASON:
        raise ValidationError(f"a reason is at most {MAX_REASON} characters")
    return reason


def source_of(value: str) -> ScanSource:
    for source in SCAN_SOURCES:
        if source == value:
            return source
    raise ValidationError("a scan comes from the web or the mobile app")


# ---- what delivery waits for ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MissingScan:
    """An order item whose stock item needs a serial or lot scanned before delivery."""

    order_item_id: UUID
    code: str
    needed: int
    scanned: int
    what: Literal["serial", "lot"]


def missing_scans(
    lines: Sequence[OrderLine],
    holds: Sequence[Hold],
    items: Sequence[StockItem],
    settings: Mapping[UUID, ItemScanSettings],
    scans: Sequence[DeliveryScan],
) -> list[MissingScan]:
    """Order items whose stock item has "serial required" (or "lot required") switched on
    and fewer kept scans than units. A unit held by its serial number counts as scanned
    for a serial. Without any setting switched on, nothing is missing."""
    required = {
        item_id: s for item_id, s in settings.items() if s.serial_required or s.lot_required
    }
    if not required:
        return []
    by_id = {item.id: item for item in items}
    missing: list[MissingScan] = []
    for line in lines:
        held = [h for h in holds if h.order_item_id == line.id]
        item_ids = {h.item_id for h in held}
        if not item_ids:
            billed = [item.id for item in items if item.billing_code == line.code and item.active]
            if len(billed) == 1:
                item_ids = set(billed)
        needs = [required[i] for i in item_ids if i in required and i in by_id]
        if not needs:
            continue
        kept = [s for s in scans if s.status == "kept" and s.order_item_id == line.id]
        if any(s.serial_required for s in needs):
            done = sum(1 for s in kept if s.serial) + sum(1 for h in held if h.serial_id)
            if done < line.quantity:
                missing.append(MissingScan(line.id, line.code, line.quantity, done, "serial"))
                continue
        if any(s.lot_required for s in needs):
            done = sum(1 for s in kept if s.lot) + sum(1 for h in held if h.lot_id)
            if done < line.quantity:
                missing.append(MissingScan(line.id, line.code, line.quantity, done, "lot"))
    return missing


@dataclass(frozen=True, slots=True)
class DispensedUnit:
    """One unit that went out on the order, with its serial or lot: what billing narratives
    and the delivery record read."""

    order_item_id: UUID | None
    code: str
    """The order item's code (for a medical supplier, the HCPCS code)."""
    inventory_item_id: UUID | None
    serial: str = ""
    lot: str = ""
    device_identifier: str = ""
    expires_on: date | None = None
    source: Literal["scan", "stock"] = "scan"
    recorded_at: datetime | None = None
