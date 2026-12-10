"""Public lists: CMS's Required Prior Authorization and WOPD lists, OIG's exclusion list
(LEIE), the DMEPOS Competitive Bidding product categories and areas, FDA's AccessGUDID device
identifiers and openFDA's device recalls; and the PDAC/DMECS stub, which needs authorized
access we do not hold.

Each parser reads the file as the publisher gives it (a CSV, pipe-delimited text in a zip,
or JSON). Columns are found by their names in lower case; a row without its key is skipped.
Written from the publishers' layouts; not yet proven on a real file.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any, cast

from connect.modules.knowledge.application.ports import NeedsAuthorizedAccess, ParsedRelease
from connect.modules.knowledge.domain.library import Item
from connect.modules.knowledge.infrastructure.loaders.common import (
    day,
    decode,
    first,
    is_zip,
    newest,
    one_table,
    tables_of,
)

_HCPCS = re.compile(r"\b([A-Z][0-9]{4})\b")


class RequiredListParser:
    """A CMS list of HCPCS codes (Required Prior Authorization List, WOPD list), as a CSV
    with a code column, or plain text naming the codes. CMS publishes these lists as
    documents; staff save the table as CSV (code, description, effective date) to load it."""

    def parse(self, data: bytes, file_name: str) -> ParsedRelease:
        items: list[Item] = []
        text = decode(data) if not is_zip(data) else ""
        header = text.split("\n", 1)[0].lower() if text else ""
        if is_zip(data) or any(n in header for n in ("hcpcs", "code")):
            for row in one_table(data, file_name):
                code = first(row, "hcpcs", "hcpcs_code", "code", "hcpcs_codes").upper()
                if not _HCPCS.fullmatch(code):
                    continue
                items.append(
                    Item(
                        key=code,
                        title=first(
                            row, "description", "long_description", "item", "short_description"
                        ),
                        body={
                            k: v
                            for k, v in row.items()
                            if k in ("program", "list", "region", "states", "notes")
                        },
                        hcpcs=(code,),
                        payer="medicare",
                        effective_from=day(first(row, "effective_date", "effective", "start_date")),
                        effective_to=day(first(row, "end_date", "termination_date")),
                    )
                )
        else:
            for line in text.splitlines():
                for code in _HCPCS.findall(line.upper()):
                    rest = " ".join(line.replace(code, " ", 1).split())
                    items.append(Item(key=code, title=rest[:300], hcpcs=(code,), payer="medicare"))
        return ParsedRelease(
            items=tuple(items),
            effective_from=newest([i.effective_from for i in items]),
            note=f"{len(items)} codes read from {file_name[-120:]}",
        )


def _leie_key(row: Mapping[str, str]) -> str:
    npi = row.get("npi", "").strip()
    who = first(row, "busname") or " ".join(
        x for x in (row.get("lastname", ""), row.get("firstname", ""), row.get("midname", "")) if x
    )
    seed = f"{who}|{row.get('excldate', '')}|{row.get('state', '')}|{row.get('excltype', '')}"
    mark = hashlib.sha256(seed.upper().encode("utf-8")).hexdigest()[:12]
    return f"{npi}:{mark}" if npi and set(npi) != {"0"} else f"no-npi:{mark}"


class LeieParser:
    """OIG's LEIE (`UPDATED.csv`). Dates of birth and street addresses are not kept."""

    def parse(self, data: bytes, file_name: str) -> ParsedRelease:
        items: list[Item] = []
        for row in one_table(data, file_name):
            last, business = row.get("lastname", ""), row.get("busname", "")
            if not (last or business):
                continue
            npi = row.get("npi", "")
            name = business or ", ".join(x for x in (last, row.get("firstname", "")) if x)
            items.append(
                Item(
                    key=_leie_key(row),
                    title=name,
                    body={
                        "last_name": last,
                        "first_name": row.get("firstname", ""),
                        "middle_name": row.get("midname", ""),
                        "business_name": business,
                        "general": row.get("general", ""),
                        "specialty": row.get("specialty", ""),
                        "npi": npi if npi and set(npi) != {"0"} else "",
                        "upin": row.get("upin", ""),
                        "city": row.get("city", ""),
                        "state": row.get("state", ""),
                        "exclusion_type": row.get("excltype", ""),
                        "waiver_state": row.get("wvrstate", ""),
                        "waiver_date": row.get("waiverdate", ""),
                        "reinstated": row.get("reindate", ""),
                    },
                    jurisdiction=row.get("state", ""),
                    effective_from=day(row.get("excldate", "")),
                    effective_to=day(row.get("reindate", "")),
                )
            )
        return ParsedRelease(
            items=tuple(items),
            effective_from=newest([i.effective_from for i in items]),
            note=f"{len(items)} exclusions read from {file_name[-120:]}",
        )


class CompetitiveBiddingParser:
    """DMEPOS Competitive Bidding: HCPCS codes by product category, or ZIP codes by
    competitive bidding area (CBA), as CSV files (one, or several in a zip)."""

    def parse(self, data: bytes, file_name: str) -> ParsedRelease:
        tables = list(tables_of(data).values()) if is_zip(data) else [one_table(data, file_name)]
        items: list[Item] = []
        for table in tables:
            for row in table:
                code = first(row, "hcpcs", "hcpcs_code").upper()
                zip_code = first(row, "zip", "zip_code", "zipcode")
                category = first(row, "product_category", "category", "product_category_name")
                area = first(row, "cba", "cba_name", "competitive_bidding_area")
                common = {
                    "round": first(row, "round", "round_name"),
                    "product_category": category,
                    "area": area,
                    "area_code": first(row, "cba_code", "cba_id"),
                }
                start = day(first(row, "effective_date", "contract_start", "start_date"))
                end = day(first(row, "end_date", "contract_end"))
                if _HCPCS.fullmatch(code):
                    items.append(
                        Item(
                            key=f"hcpcs:{code}:{category}"[:200],
                            title=f"{code} in {category}" if category else code,
                            body=common,
                            hcpcs=(code,),
                            payer="medicare",
                            effective_from=start,
                            effective_to=end,
                        )
                    )
                elif re.fullmatch(r"\d{5}", zip_code):
                    items.append(
                        Item(
                            key=f"zip:{zip_code}:{area}"[:200],
                            title=f"ZIP {zip_code} in {area}" if area else f"ZIP {zip_code}",
                            body=common,
                            payer="medicare",
                            jurisdiction=area,
                            effective_from=start,
                            effective_to=end,
                        )
                    )
        return ParsedRelease(
            items=tuple(items),
            effective_from=newest([i.effective_from for i in items]),
            note=f"{len(items)} rows read from {file_name[-120:]}",
        )


class GudidParser:
    """AccessGUDID's delimited release: `device.txt` (pipe-delimited), with
    `productCodes.txt` when present. Filter the full release to the product codes needed
    first: one release keeps at most 200,000 devices."""

    def parse(self, data: bytes, file_name: str) -> ParsedRelease:
        if is_zip(data):
            tables = tables_of(data, suffixes=(".txt", ".csv"))
            devices = tables.get("device") or next(iter(tables.values()), [])
            codes_table = tables.get("productcodes", [])
        else:
            devices, codes_table = one_table(data, file_name), []
        codes: dict[str, list[str]] = {}
        for row in codes_table:
            di = first(row, "primarydi")
            code = first(row, "productcode")
            if di and code:
                codes.setdefault(di, []).append(code)
        items: list[Item] = []
        for row in devices:
            di = first(row, "primarydi", "primary_di")
            if not di:
                continue
            items.append(
                Item(
                    key=di,
                    title=first(row, "brandname", "brand_name") or first(row, "devicedescription"),
                    body={
                        "company": first(row, "companyname", "company_name"),
                        "model": first(row, "versionmodelnumber", "version_model_number"),
                        "catalog_number": first(row, "catalognumber", "catalog_number"),
                        "description": first(row, "devicedescription", "device_description")[:1000],
                        "record_status": first(row, "devicerecordstatus"),
                        "product_codes": codes.get(di, []),
                        "prescription": first(row, "rx"),
                        "single_use": first(row, "singleuse"),
                    },
                    effective_from=day(first(row, "devicepublishdate", "publish_date")),
                    effective_to=day(first(row, "devicecommdistributionenddate")),
                )
            )
        return ParsedRelease(
            items=tuple(items),
            effective_from=newest([i.effective_from for i in items]),
            note=f"{len(items)} devices read from {file_name[-120:]}",
        )


class RecallParser:
    """openFDA's device recall answer (`/device/recall.json`), or a file of it."""

    def parse(self, data: bytes, file_name: str) -> ParsedRelease:
        try:
            loaded: Any = json.loads(decode(data))
        except json.JSONDecodeError as error:
            raise ValueError("expected openFDA's JSON answer") from error
        results = loaded.get("results", []) if isinstance(loaded, dict) else loaded
        if not isinstance(results, list):
            raise ValueError("expected a list of recalls")
        items: list[Item] = []
        for raw in cast(list[Any], results):
            if not isinstance(raw, dict):
                continue
            row = cast(dict[str, Any], raw)
            number = str(row.get("product_res_number") or "")
            event = str(row.get("res_event_number") or "")
            code = str(row.get("product_code") or "")
            key = number or (f"{event}:{code}" if event else "")
            if not key:
                continue
            openfda = cast(dict[str, Any], row.get("openfda") or {})
            items.append(
                Item(
                    key=key,
                    title=str(openfda.get("device_name") or row.get("product_description") or "")[
                        :1000
                    ],
                    body={
                        "event": event,
                        "product_code": code,
                        "status": str(row.get("recall_status") or ""),
                        "firm": str(row.get("recalling_firm") or ""),
                        "root_cause": str(row.get("root_cause_description") or ""),
                        "device_class": str(openfda.get("device_class") or ""),
                        "k_numbers": [str(k) for k in cast(list[Any], row.get("k_numbers") or [])],
                        "product_description": str(row.get("product_description") or "")[:1000],
                        # The lot, serial or model numbers recalled, for the order recall
                        # check (wave 2).
                        "code_info": str(row.get("code_info") or "")[:2000],
                    },
                    effective_from=day(str(row.get("event_date_initiated") or "")),
                    effective_to=day(str(row.get("event_date_terminated") or "")),
                )
            )
        return ParsedRelease(
            items=tuple(items),
            effective_from=newest([i.effective_from for i in items]),
            note=f"{len(items)} recalls read from {file_name[-120:]}",
        )


class PdacParser:
    """PDAC/DMECS needs authorized access and agreement to its terms. Until the owner holds
    them, nothing is read: no agreement screen is bypassed and nothing is copied in bulk."""

    def parse(self, data: bytes, file_name: str) -> ParsedRelease:
        raise NeedsAuthorizedAccess(
            "PDAC/DMECS needs authorized access and agreement to its terms, which are not set up"
        )
