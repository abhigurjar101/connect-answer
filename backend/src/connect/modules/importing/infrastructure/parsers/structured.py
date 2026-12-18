"""Structured & contact parsers: JSON, XML (XXE-safe), vCard (.vcf), and HTML."""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from typing import Any, cast
from xml.etree import ElementTree as ET

from connect.modules.importing.domain.analyzer import ParsedTable, detect_header_and_clean
from connect.modules.importing.infrastructure.parsers.tabular import MAX_COLUMNS, decode_bytes
from connect.platform.common.errors import ValidationError

_EMAIL_IN_TEXT = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_CARD_FIELD = re.compile(
    r"(?<!\S)(email|e-mail|company|organization|notes?|name|phone):[ \t]*", re.I
)
_FIELD_NAMES = {"e-mail": "Email", "organization": "Company", "note": "Notes"}


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)[:1000]
    return str(value).strip()[:2000]


def parse_json_data(data: bytes, *, max_rows: int = 100_000) -> list[ParsedTable]:
    text, encoding = decode_bytes(data)
    parsed: object
    try:
        parsed = json.loads(text)
    except ValueError as exc:
        # Attempt NDJSON / JSONL parsing when standard single-document JSON fails.
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if len(lines) > max_rows:
            raise ValidationError(f"a file can hold at most {max_rows} rows. Split it") from exc
        ndjson: list[Any] = []
        if lines:
            try:
                for line in lines:
                    ndjson.append(json.loads(line))
            except ValueError as line_exc:
                raise ValidationError("this file is not valid JSON") from line_exc
            parsed = ndjson
        else:
            raise ValidationError("this file is not valid JSON") from exc

    if isinstance(parsed, dict):
        lists = [v for v in cast(dict[str, Any], parsed).values() if isinstance(v, list)]
        parsed = lists[0] if lists else [parsed]
    if not isinstance(parsed, list):
        raise ValidationError("this JSON file does not contain a list of records")

    if len(parsed) > max_rows:
        raise ValidationError(f"a file can hold at most {max_rows} rows. Split it")
    records = [cast(dict[str, Any], item) for item in parsed if isinstance(item, dict)]
    if not records:
        raise ValidationError("no structured records found in JSON file")

    headers: list[str] = []
    for record in records:
        for key in record:
            key_str = str(key)
            if key_str not in headers and len(headers) < MAX_COLUMNS:
                headers.append(key_str)
    rows = [[_cell(rec.get(h)) for h in headers] for rec in records]
    return [
        detect_header_and_clean(
            [headers, *rows],
            sheet_name="JSON",
            detected_encoding=encoding,
            max_rows=max_rows,
            max_columns=MAX_COLUMNS,
        )
    ]


def parse_xml_data(data: bytes, *, max_rows: int = 100_000) -> list[ParsedTable]:
    text, encoding = decode_bytes(data)
    if "<!DOCTYPE" in text[:4096].upper() or "<!ENTITY" in text[:4096].upper():
        raise ValidationError("XML DTD and entity declarations are not allowed")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValidationError("this XML file is not well-formed") from exc

    children = list(root)
    if not children:
        raise ValidationError("no records found in XML file")

    # Unwrap container elements (e.g. <export><rows><row>...</row></rows></export>),
    # but keep single-record XML (<leads><lead><email>...</email></lead></leads>) intact.
    if len(children) == 1 and any(list(gc) or gc.attrib for gc in children[0]):
        children = list(children[0])

    records: list[dict[str, str]] = []
    headers: list[str] = []
    if len(children) > max_rows:
        raise ValidationError(f"a file can hold at most {max_rows} rows. Split it")
    for el in children:
        rec: dict[str, str] = {}
        for attr_k, attr_v in el.attrib.items():
            rec[attr_k] = _cell(attr_v)
        for child in el:
            tag = child.tag.rsplit("}", 1)[-1]
            val = _cell(child.text or "".join(child.itertext()))
            if tag and val:
                rec[tag] = val
        if rec:
            for k in rec:
                if k not in headers and len(headers) < MAX_COLUMNS:
                    headers.append(k)
            records.append(rec)

    if not records:
        raise ValidationError("no structured records found in XML file")
    rows = [[rec.get(h, "") for h in headers] for rec in records]
    return [
        detect_header_and_clean(
            [headers, *rows],
            sheet_name="XML",
            detected_encoding=encoding,
            max_rows=max_rows,
            max_columns=MAX_COLUMNS,
        )
    ]


def parse_vcards(data: bytes, *, max_rows: int = 100_000) -> list[ParsedTable]:
    text, encoding = decode_bytes(data)
    rows: list[list[str]] = []
    for card in re.split(r"(?im)^BEGIN:VCARD\s*$", text):
        if "END:VCARD" not in card.upper():
            continue
        lines = re.sub(r"\r?\n[ \t]", "", card).splitlines()
        values: dict[str, str] = {}
        for line in lines:
            name, _, value = line.partition(":")
            key = name.split(";")[0].upper()
            if (
                key in ("FN", "ORG", "TITLE", "TEL", "EMAIL", "N", "URL", "NOTE", "ADR")
                and key not in values
            ):
                values[key] = value.strip()
        if not any(values.get(k) for k in ("EMAIL", "TEL", "FN", "N")):
            continue
        family, given = [*values.get("N", "").split(";"), "", ""][:2]
        city = ""
        if "ADR" in values:
            adr_parts = values["ADR"].split(";")
            if len(adr_parts) >= 4:
                city = adr_parts[3].strip()
        rows.append(
            [
                values.get("EMAIL", ""),
                given,
                family,
                values.get("FN", ""),
                values.get("ORG", "").split(";")[0],
                values.get("TITLE", ""),
                values.get("TEL", ""),
                values.get("URL", ""),
                city,
                values.get("NOTE", ""),
            ]
        )
        if len(rows) > max_rows:
            raise ValidationError(f"a file can hold at most {max_rows} rows. Split it")

    if not rows:
        raise ValidationError("no contacts found in this vCard file")
    headers = [
        "Email",
        "First name",
        "Last name",
        "Name",
        "Company",
        "Title",
        "Phone",
        "Website",
        "City",
        "Notes",
    ]
    return [
        detect_header_and_clean(
            [headers, *rows],
            sheet_name="Contacts",
            detected_encoding=encoding,
            max_rows=max_rows,
            max_columns=MAX_COLUMNS,
        )
    ]


class _VisibleHtml(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.tables: list[list[list[str]]] = []
        self._in_ignore = False
        self._cur_table: list[list[str]] | None = None
        self._cur_row: list[str] | None = None
        self._cur_cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower in ("p", "div", "br", "li"):
            self.parts.append("\n")
        if lower in ("script", "style"):
            self._in_ignore = True
            return
        if lower == "table" and self._cur_table is None:
            self._cur_table = []
        elif lower == "tr" and self._cur_table is not None:
            self._cur_row = []
        elif lower in ("th", "td") and self._cur_row is not None:
            self._cur_cell = []
        for name, value in attrs:
            if name == "href" and value and value.lower().startswith("mailto:"):
                addr = value[7:].split("?")[0]
                self.parts.append(" " + addr + " ")

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in ("script", "style"):
            self._in_ignore = False
            return
        if lower in ("th", "td") and self._cur_row is not None and self._cur_cell is not None:
            self._cur_row.append(" ".join("".join(self._cur_cell).split())[:2000])
            self._cur_cell = None
        elif lower == "tr" and self._cur_table is not None and self._cur_row is not None:
            if any(cell for cell in self._cur_row):
                self._cur_table.append(self._cur_row[:MAX_COLUMNS])
            self._cur_row = None
        elif lower == "table" and self._cur_table is not None:
            if self._cur_table:
                self.tables.append(self._cur_table)
            self._cur_table = None

    def handle_data(self, data: str) -> None:
        if self._in_ignore:
            return
        if self._cur_cell is not None:
            self._cur_cell.append(data)
        self.parts.append(data)


def _contact_fields(text: str, *, is_html: bool) -> dict[str, dict[str, str]]:
    """Associate explicit fields only inside a contiguous, email-led contact card."""
    cards: dict[str, dict[str, str]] = {}
    current: dict[str, str] | None = None
    lines = text.splitlines()
    for raw in lines:
        line = raw.strip()
        labels = list(_CARD_FIELD.finditer(line))
        if not labels or labels[0].start():
            current = None
            continue
        for idx, label in enumerate(labels):
            key = label[1].lower()
            field = _FIELD_NAMES.get(key, key.title())
            end = labels[idx + 1].start() if idx + 1 < len(labels) else len(line)
            value = line[label.end() : end].strip()
            if field == "Email":
                address = value.lower()
                current = None
                if _EMAIL_IN_TEXT.fullmatch(address) and address not in cards:
                    current = cards[address] = {}
            elif current is not None and value:
                if field in current or _EMAIL_IN_TEXT.search(value):
                    current = None
                else:
                    current[field] = value

    # A two-paragraph contact export has one bare address and one note. Never
    # infer ownership of a footer or free prose in a multi-contact document.
    if is_html and not cards:
        parts = [line.strip() for line in lines if line.strip()]
        if (
            len(parts) == 2
            and _EMAIL_IN_TEXT.fullmatch(parts[0])
            and not _EMAIL_IN_TEXT.search(parts[1])
        ):
            cards[parts[0].lower()] = {"Notes": re.sub(r"^notes?:\s*", "", parts[1], flags=re.I)}
    return cards


def parse_html_or_text(data: bytes, *, is_html: bool, max_rows: int = 100_000) -> list[ParsedTable]:
    text, encoding = decode_bytes(data)
    if is_html:
        parser = _VisibleHtml()
        parser.feed(text)
        if parser.tables:
            parsed_tables = [
                detect_header_and_clean(
                    tbl,
                    sheet_name=f"Table {idx}",
                    detected_encoding=encoding,
                    max_rows=max_rows,
                    max_columns=MAX_COLUMNS,
                )
                for idx, tbl in enumerate(parser.tables, start=1)
                if tbl
            ]
            if parsed_tables:
                return parsed_tables
        text = " ".join(parser.parts)

    cards = _contact_fields(text, is_html=is_html)
    extra = [key for key in ("Company", "Phone", "Notes") if any(key in c for c in cards.values())]
    rows: list[list[str]] = []
    seen: set[str] = set()
    for match in _EMAIL_IN_TEXT.finditer(text):
        address = match.group(0).lower()
        if address in seen:
            continue
        seen.add(address)
        before = re.split(r"[\n,;|\t:]", text[max(0, match.start() - 60) : match.start()])[-1]
        named = re.search(r"((?:[A-Z][a-z]+ ){0,2}[A-Z][a-z]+)\s*[<(\[]?\s*$", before)
        words = named.group(1).split()[-2:] if named else []
        fields = cards.get(address, {})
        rows.append(
            [address, fields.get("Name", " ".join(words)), *(fields.get(k, "") for k in extra)]
        )
        if len(rows) > max_rows:
            raise ValidationError(f"a file can hold at most {max_rows} rows. Split it")

    if not rows:
        return []
    return [
        detect_header_and_clean(
            [["Email", "Name", *extra], *rows],
            sheet_name="Extracted",
            detected_encoding=encoding,
            max_rows=max_rows,
            max_columns=MAX_COLUMNS,
        )
    ]
