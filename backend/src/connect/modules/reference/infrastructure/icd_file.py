"""Reading CMS's ICD-10-CM "order" file (`icd10cm_order_2027.txt`), inside its zip or alone.

Each line is fixed width: positions 1-5 the order number, 7-13 the code without its dot,
15 a flag (1: the code may be billed, 0: a heading), 17-76 the short description and 78 on
the long description. A line that does not fit is left out; a file with no code is
refused by the load.
"""

from __future__ import annotations

import io
import zipfile

from connect.modules.reference.domain.icd import MAX_DESCRIPTION, IcdCode, dotted, is_code

MAX_FILE = 50 * 1024 * 1024


def _lines(data: bytes) -> list[str]:
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = [
                n for n in archive.namelist() if "order" in n.lower() and n.lower().endswith(".txt")
            ]
            if not names:
                raise ValueError("the zip has no ICD-10-CM order file")
            info = archive.getinfo(sorted(names)[0])
            if info.file_size > MAX_FILE:
                raise ValueError("the ICD-10-CM order file is too large")
            data = archive.read(info)
    return data.decode("latin-1").splitlines()


def read_order_file(data: bytes) -> list[IcdCode]:
    found: dict[str, IcdCode] = {}
    for line in _lines(data):
        if len(line) < 18:
            continue
        code = line[6:13].strip()
        if not is_code(code):
            continue
        flag = line[14:15]
        long = line[77:].strip() if len(line) > 77 else ""
        short = line[16:76].strip()
        description = " ".join((long or short).split())[:MAX_DESCRIPTION]
        if not description:
            continue
        found[dotted(code)] = IcdCode(dotted(code), description, billable=flag == "1")
    return list(found.values())
