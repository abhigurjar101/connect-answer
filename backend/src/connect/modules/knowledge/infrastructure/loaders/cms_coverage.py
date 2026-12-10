"""CMS Medicare Coverage Database downloads: LCDs, NCDs and LCD policy articles.

Each download is a zip of CSV files (often a zip holding a zip of them). The layouts below
are those CMS publishes for its "Downloads" exports; the LCD layout is the one the Intake
weekly job proved on CMS's file of 23 November 2026. The NCD and article layouts are written
from CMS's published data dictionary and are not yet proven on a real file: a column this
does not know is simply not read. Only the mapping functions know the columns.

Payer is `medicare` for every row. Jurisdiction is the contractors (MACs) that publish the
policy; an NCD applies nationally.
"""

from __future__ import annotations

from collections.abc import Mapping

from connect.modules.knowledge.application.ports import ParsedRelease
from connect.modules.knowledge.domain.library import Item
from connect.modules.knowledge.infrastructure.loaders.common import (
    Table,
    day,
    first,
    is_zip,
    newest,
    plain,
    tables_of,
)


def _codes(
    tables: Mapping[str, Table], table: str, id_column: str
) -> dict[tuple[str, str], list[str]]:
    found: dict[tuple[str, str], list[str]] = {}
    version_column = id_column.replace("_id", "_version")
    for row in tables.get(table, []):
        key = (row.get(id_column, ""), row.get(version_column, ""))
        code = first(row, "hcpc_code_id", "hcpc_code", "hcpcs_code", "hcpcs")
        if code:
            found.setdefault(key, []).append(code)
    return found


def _contractors(
    tables: Mapping[str, Table], table: str, id_column: str
) -> dict[tuple[str, str], list[str]]:
    names: dict[str, str] = {}
    for row in tables.get("contractor", []):
        cid = row.get("contractor_id", "")
        name = first(row, "contractor_bus_name", "contractor_name")
        number = first(row, "contractor_number")
        if cid and name:
            names[cid] = f"{name} ({number})" if number else name
    found: dict[tuple[str, str], list[str]] = {}
    version_column = id_column.replace("_id", "_version")
    for row in tables.get(table, []):
        cid = row.get("contractor_id", "")
        if cid:
            key = (row.get(id_column, ""), row.get(version_column, ""))
            found.setdefault(key, []).append(names.get(cid, cid))
    return found


def _active(row: Mapping[str, str]) -> bool:
    status = row.get("status", "").strip().upper()
    return not status or status in ("A", "ACTIVE")


def _narrative(row: Mapping[str, str], columns: tuple[str, ...]) -> str:
    return "\n\n".join(plain(row[c]) for c in columns if row.get(c, "").strip())


def _need_zip(data: bytes) -> None:
    if not is_zip(data):
        raise ValueError("expected CMS's zip download")


class LcdParser:
    """CMS's "Current LCDs" download."""

    def parse(self, data: bytes, file_name: str) -> ParsedRelease:
        _need_zip(data)
        tables = tables_of(data)
        codes = _codes(tables, "lcd_x_hcpc_code", "lcd_id")
        contractors = _contractors(tables, "lcd_x_contractor", "lcd_id")
        items: list[Item] = []
        for row in tables.get("lcd", []):
            if not _active(row):
                continue
            raw = row.get("lcd_id", "")
            version = row.get("lcd_version", "")
            shown = first(row, "display_id", "determination_number") or raw
            if not shown:
                continue
            if shown.isdigit():
                shown = f"L{shown}"
            items.append(
                Item(
                    key=shown,
                    title=first(row, "title"),
                    body={"version": version, "status": row.get("status", "")},
                    text=_narrative(row, ("indication", "doc_reqs", "coding_guidelines")),
                    hcpcs=tuple(codes.get((raw, version), [])),
                    payer="medicare",
                    jurisdiction=", ".join(contractors.get((raw, version), [])),
                    effective_from=day(first(row, "rev_eff_date", "orig_det_eff_date")),
                    effective_to=day(first(row, "date_retired", "rev_end_date")),
                )
            )
        return ParsedRelease(
            items=tuple(items),
            effective_from=newest([i.effective_from for i in items]),
            note=f"{len(items)} active LCDs read from {file_name[-120:]}",
        )


class NcdParser:
    """CMS's NCD download (`ncd_trkg` table)."""

    def parse(self, data: bytes, file_name: str) -> ParsedRelease:
        _need_zip(data)
        tables = tables_of(data)
        rows = tables.get("ncd_trkg") or tables.get("ncd") or []
        newest_version: dict[str, Mapping[str, str]] = {}
        for row in rows:
            ncd = first(row, "ncd_id")
            if not ncd:
                continue
            kept = newest_version.get(ncd)
            if kept is None or _int(row.get("ncd_vrsn_num", "")) >= _int(
                kept.get("ncd_vrsn_num", "")
            ):
                newest_version[ncd] = row
        items: list[Item] = []
        for ncd, row in sorted(newest_version.items()):
            section = first(row, "ncd_mnl_sect")
            ended = day(first(row, "ncd_trmntn_dt"))
            items.append(
                Item(
                    key=f"NCD {section}" if section else f"NCD id {ncd}",
                    title=first(row, "ncd_mnl_sect_title", "itm_srvc_desc"),
                    body={
                        "ncd_id": ncd,
                        "version": row.get("ncd_vrsn_num", ""),
                        "coverage_type": row.get("natl_cvrg_type", ""),
                    },
                    text=_narrative(row, ("itm_srvc_desc", "indctn_lmtn", "xref_txt", "othr_txt")),
                    payer="medicare",
                    jurisdiction="National",
                    effective_from=day(first(row, "ncd_efctv_dt", "ncd_impltn_dt")),
                    effective_to=ended,
                )
            )
        return ParsedRelease(
            items=tuple(items),
            effective_from=newest([i.effective_from for i in items]),
            note=f"{len(items)} NCDs read from {file_name[-120:]}",
        )


def _related_lcds(tables: Mapping[str, Table]) -> dict[tuple[str, str], list[str]]:
    """The LCDs each article goes with (`article_related_documents`), as LCD ids (L33718)."""
    found: dict[tuple[str, str], list[str]] = {}
    for name in ("article_related_documents", "article_x_lcd", "article_related_lcd"):
        for row in tables.get(name, []):
            lcd = first(row, "r_lcd_id", "lcd_id", "related_lcd_id")
            if not lcd:
                continue
            shown = f"L{lcd}" if lcd.isdigit() else lcd.upper()
            key = (row.get("article_id", ""), row.get("article_version", ""))
            if shown not in found.setdefault(key, []):
                found[key].append(shown)
    return found


def _covered_icd10(tables: Mapping[str, Table]) -> dict[tuple[str, str], list[str]]:
    """The ICD-10 codes an article lists as supporting medical necessity."""
    found: dict[tuple[str, str], list[str]] = {}
    for row in tables.get("article_x_icd10_covered", []):
        code = first(row, "icd10_code_id", "icd10_code").upper()
        if not code:
            continue
        if "." not in code and len(code) > 3:
            code = f"{code[:3]}.{code[3:]}"
        key = (row.get("article_id", ""), row.get("article_version", ""))
        if code not in found.setdefault(key, []):
            found[key].append(code)
    return found


def _int(value: str) -> int:
    return int(value) if value.strip().isdigit() else -1


class ArticleParser:
    """CMS's "Current Articles" download: billing and coding articles beside the LCDs."""

    def parse(self, data: bytes, file_name: str) -> ParsedRelease:
        _need_zip(data)
        tables = tables_of(data)
        codes = _codes(tables, "article_x_hcpc_code", "article_id")
        contractors = _contractors(tables, "article_x_contractor", "article_id")
        related = _related_lcds(tables)
        icd10 = _covered_icd10(tables)
        items: list[Item] = []
        for row in tables.get("article", []):
            if not _active(row):
                continue
            raw = row.get("article_id", "")
            version = row.get("article_version", "")
            shown = first(row, "display_id", "article_number") or raw
            if not shown:
                continue
            if shown.isdigit():
                shown = f"A{shown}"
            items.append(
                Item(
                    key=shown,
                    title=first(row, "title"),
                    body={
                        "version": version,
                        "article_type": row.get("article_type", ""),
                        "related_lcds": related.get((raw, version), []),
                        "icd10": icd10.get((raw, version), [])[:2000],
                    },
                    text=_narrative(row, ("description", "other_comments", "coding_guidelines")),
                    hcpcs=tuple(codes.get((raw, version), [])),
                    payer="medicare",
                    jurisdiction=", ".join(contractors.get((raw, version), [])),
                    effective_from=day(
                        first(row, "article_eff_date", "rev_eff_date", "orig_eff_date")
                    ),
                    effective_to=day(first(row, "date_retired", "article_end_date")),
                )
            )
        return ParsedRelease(
            items=tuple(items),
            effective_from=newest([i.effective_from for i in items]),
            note=f"{len(items)} active articles read from {file_name[-120:]}",
        )
