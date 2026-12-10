"""CMS's DMEPOS fee schedule file: one row per HCPCS code and modifiers, with the ceiling,
floor and the non-rural and rural amounts per state.

CMS publishes it as a zip holding a CSV (columns such as `HCPCS`, `Mod`, `Mod2`, `JURIS`,
`CATG`, `Ceiling`, `Floor`, then `AL (NR)`, `AL (R)` and so on per state). Written from the
file's published layout; a column this does not know is not read. Not yet proven on a real
quarterly file.
"""

from __future__ import annotations

import re

from connect.modules.knowledge.application.ports import ParsedRelease
from connect.modules.knowledge.domain.library import Item
from connect.modules.knowledge.infrastructure.loaders.common import first, one_table

_STATE = re.compile(r"^([a-z]{2})_\((nr|r)\)$")
_MONEY = re.compile(r"^-?\d+(\.\d+)?$")


def _amount(value: str) -> str:
    text = value.replace("$", "").replace(",", "").strip()
    return text if _MONEY.match(text) else ""


class DmeposFeeParser:
    def parse(self, data: bytes, file_name: str) -> ParsedRelease:
        rows = one_table(data, file_name)
        items: list[Item] = []
        for row in rows:
            code = first(row, "hcpcs", "hcpcs_code").upper()
            if not re.match(r"^[A-Z][0-9]{4}$", code):
                continue
            modifiers = [m.upper() for m in (row.get("mod", ""), row.get("mod2", "")) if m]
            states: dict[str, dict[str, str]] = {}
            for column, value in row.items():
                found = _STATE.match(column)
                amount = _amount(value)
                if found and amount:
                    states.setdefault(found.group(1).upper(), {})[found.group(2)] = amount
            items.append(
                Item(
                    key="|".join([code, *modifiers]),
                    title=first(row, "short_description", "description"),
                    body={
                        "modifiers": modifiers,
                        "category": first(row, "catg", "category"),
                        "jurisdiction": first(row, "juris", "jurisdiction"),
                        "ceiling": _amount(row.get("ceiling", "")),
                        "floor": _amount(row.get("floor", "")),
                        "states": states,
                    },
                    hcpcs=(code,),
                    payer="medicare",
                )
            )
        if not items:
            raise ValueError("no HCPCS rows found; is this CMS's DMEPOS fee schedule file?")
        return ParsedRelease(
            items=tuple(items), note=f"{len(items)} fee lines read from {file_name[-120:]}"
        )
