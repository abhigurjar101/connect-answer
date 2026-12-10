"""Write a SYNTHETIC load folder for `connect-load`, covering all 18 kinds.

    uv run --frozen --no-sync python scripts/database/make_load_folder.py --out <folder>
        [--rows 24] [--change] [--ssn-column]

The format is `AIDocs/04-Modules/loader/README.md`. Every name, number and date is
invented ("Synthia Fakerson", 555 phone numbers, example.test mail). The folder is written
outside the repository (a temporary folder by default) and is never committed.

A few rows are bad on purpose, so a run has problems to report:

| Kind | legacy_id | Why it is refused |
|---|---|---|
| contacts | `C-BAD-MISSING` | `last_name` is required and empty |
| contacts | `C-BAD-SSN` | a cell looks like a social security number |
| vendors | `V-001` (second time) | the legacy_id is given twice |

`--change` changes two rows (a contact's phone, a vendor's payment terms), so a load
after a load updates exactly those two. `--ssn-column` adds an `ssn` column to the
contacts file, which must refuse the whole folder at validation.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import random
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

FIRST = ("Synthia", "Testa", "Mocky", "Dummo", "Fakey", "Placey", "Samplo", "Exemplia")
LAST = ("Fakerson", "Testwell", "Mockridge", "Dummond", "Placeholder", "Sampleby")


def _npi(seed: int) -> str:
    """A ten digit number that passes the NPI check digit (Luhn over 80840 + 9 digits)."""
    base = f"1{seed % 100_000_000:08d}"
    digits = [int(d) for d in "80840" + base]
    total = 0
    for index, digit in enumerate(reversed(digits)):
        if index % 2 == 0:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return base + str((10 - total % 10) % 10)


def _dob(pick: random.Random) -> str:
    year, month, day = 1940 + pick.randrange(60), 1 + pick.randrange(12), 1 + pick.randrange(28)
    return f"{year}-{month:02d}-{day:02d}"


def _phone(n: int) -> str:
    return f"55555{n % 100_000:05d}"


def records(rows: int, *, change: bool = False) -> dict[str, list[dict[str, str]]]:
    """Every kind's rows, the same for the same arguments."""
    pick = random.Random(20261127)
    n = range(1, rows + 1)
    out: dict[str, list[dict[str, str]]] = {}
    out["reference_values"] = [
        {
            "legacy_id": f"RV-{i:03d}",
            "list_owner": "documents",
            "list_key": "document_type",
            "code": f"SY{i:02d}",
            "label": f"Synthetic paper {i:02d}",
            "active": "true" if i % 5 else "false",
        }
        for i in n
    ]
    out["branches"] = [
        {
            "legacy_id": f"B-{i:03d}",
            "name": f"Fakeville Branch {i:02d}",
            "line1": f"{i} Sample Way",
            "line2": "",
            "city": "Sampleton",
            "state": "FL",
            "zip": "33601",
            "phone": _phone(1000 + i),
            "npi": _npi(500_000 + i),
            "tax_id": f"98-76{i:05d}",
            "ptan": "",
            "taxonomy_code": "",
            "time_zone": "America/New_York",
            "default_billing": "true" if i == 1 else "false",
        }
        for i in n
    ]
    out["directory_people"] = [
        {
            "legacy_id": f"D-{i:03d}",
            "first_name": FIRST[i % len(FIRST)],
            "last_name": f"{LAST[i % len(LAST)]}doc{i:02d}",
            "credential": "MD",
            "npi": _npi(600_000 + i),
            "specialty": "",
            "phone": _phone(2000 + i),
            "fax": _phone(3000 + i),
            "email": f"doctor{i:02d}@example.test",
            "line1": f"{i} Clinic Road",
            "line2": "",
            "city": "Sampleton",
            "state": "FL",
            "zip": "33602",
            "practice_name": f"Sample Practice {i:02d}",
            "notes": "",
        }
        for i in n
    ]
    out["directory_places"] = [
        {
            "legacy_id": f"F-{i:03d}",
            "name": f"Sample Clinic {i:02d}",
            "kind": "CLIN",
            "npi": _npi(700_000 + i),
            "phone": _phone(4000 + i),
            "fax": "",
            "line1": f"{i} Facility Lane",
            "line2": "",
            "city": "Sampleton",
            "state": "FL",
            "zip": "33603",
            "notes": "",
        }
        for i in n
    ]
    out["payers"] = [
        {
            "legacy_id": f"P-{i:03d}",
            "payer_id": f"SYN{i:03d}",
            "name": f"Synthetic Health Plan {i:02d}",
            "phone": _phone(5000 + i),
            "fax": "",
            "claims_address": f"PO Box {i}, Sampleton FL 33604",
            "website": "",
            "medicare": "false",
            "appeal_days": "90",
            "notes": "",
        }
        for i in n
    ]
    contacts = [
        {
            "legacy_id": f"C-{i:03d}",
            "first_name": FIRST[i % len(FIRST)],
            "middle_name": "",
            "last_name": f"{LAST[i % len(LAST)]}{i:02d}",
            "dob": _dob(pick),
            "gender": ("M", "F", "O")[i % 3],
            "phone": _phone(6000 + i),
            "mobile": "",
            "email": f"person{i:02d}@example.test",
            "address": f"{i} Pretend Street",
            "address2": "",
            "city": "Sampleton",
            "state": "FL",
            "zip": "33605",
        }
        for i in n
    ]
    if change:
        contacts[0]["phone"] = _phone(6999)
    blank = dict.fromkeys(contacts[0], "")
    contacts.append({**blank, "legacy_id": "C-BAD-MISSING", "first_name": "Nolast"})
    contacts.append(
        {
            **blank,
            "legacy_id": "C-BAD-SSN",
            "first_name": "Hidden",
            "last_name": "Number",
            # Shaped like a social security number (all zeros), built so no file holds one.
            "city": "-".join(("000", "00", "0000")),
        }
    )
    out["contacts"] = contacts
    out["contact_links"] = [
        {
            "legacy_id": f"L-{i:03d}",
            "contact": f"C-{i:03d}",
            "linked_contact": f"C-{i % rows + 1:03d}",
            "kind": "RP",
            "notes": "",
        }
        for i in n
    ]
    out["policies"] = [
        {
            "legacy_id": f"PO-{i:03d}",
            "contact": f"C-{i:03d}",
            "level": "P",
            "payer_id": f"SYN{i:03d}",
            "member_id": f"MSYN{i:05d}",
            "group_number": f"GSYN{i:03d}",
            "starts": "2026-01-01",
            "ends": "",
        }
        for i in n
    ]
    out["orders"] = [
        {
            "legacy_id": f"O-{i:03d}",
            "contact": f"C-{i:03d}",
            "branch": f"B-{(i - 1) % rows + 1:03d}",
            "order_type": "CP",
            "order_date": "2026-10-01",
            "needed_date": "2026-10-15",
            "self_pay": "false",
            "prescriber_name": f"Dr Sample {i:02d}",
            "prescriber_npi": _npi(600_000 + i),
            "external_id": f"OLD-{1000 + i}",
        }
        for i in n
    ]
    out["order_items"] = [
        {
            "legacy_id": f"OI-{i:03d}",
            "order": f"O-{i:03d}",
            "code": "E0601" if i % 2 else "A7030",
            "quantity": "1",
            "charge_cents": str(10_000 + i * 100),
            "price_type": "RENT" if i % 2 else "PUR",
            "modifiers": "NU|KX" if i % 2 else "",
        }
        for i in n
    ]
    out["authorizations"] = [
        {
            "legacy_id": f"A-{i:03d}",
            "order": f"O-{i:03d}",
            "payer_id": f"SYN{i:03d}",
            "kind": "first",
            "channel": ("portal", "fax", "phone")[i % 3],
            "reference": "",
            "number": f"AUTH-SYN-{i:03d}",
            "starts": "2026-10-01",
            "ends": "2027-09-30",
            "units": "13",
        }
        for i in n
    ]
    out["documents"] = [
        {
            "legacy_id": f"DOC-{i:03d}",
            "owner_kind": "contact" if i % 2 else "order",
            "owner": f"C-{i:03d}" if i % 2 else f"O-{i:03d}",
            "kind": "IC",
            "title": f"Synthetic card {i:02d}",
            "file": f"files/doc-{i:03d}.pdf",
            "content_type": "application/pdf",
            "sha256": hashlib.sha256(_pdf(i)).hexdigest(),
        }
        for i in n
    ]
    out["inventory_locations"] = [
        {
            "legacy_id": f"LOC-{i:03d}",
            "code": f"SYNLOC{i:02d}",
            "name": f"Sample shelf {i:02d}",
            "kind": ("warehouse", "vehicle", "shelf")[i % 3],
            "branch": f"B-{(i - 1) % rows + 1:03d}",
        }
        for i in n
    ]
    out["inventory_items"] = [
        {
            "legacy_id": f"IT-{i:03d}",
            "code": f"SYNITEM{i:02d}",
            "name": f"Sample mask {i:02d}",
            "billing_code": "A7030",
            "manufacturer": "Sample Maker",
            "unit": "each",
            "serialized": "false",
            "lot_tracked": "true" if i % 4 == 0 else "false",
            "reorder_point": "5",
        }
        for i in n
    ]
    out["inventory_stock"] = [
        {
            "legacy_id": f"ST-{i:03d}",
            "item": f"IT-{i:03d}",
            "location": f"LOC-{i:03d}",
            "quantity": str(10 + i),
            "lot": f"LOT{i:03d}" if i % 4 == 0 else "",
            "expires_on": "2028-01-31" if i % 4 == 0 else "",
        }
        for i in n
    ]
    out["fee_schedules"] = [
        {
            "legacy_id": f"FS-{i:03d}",
            "name": f"Synthetic fees {i:02d}",
            "payer_id": f"SYN{i:03d}",
            "branch": "",
            "region": "",
            "currency": "USD",
        }
        for i in n
    ]
    out["fee_lines"] = [
        {
            "legacy_id": f"FL-{i:03d}-{code}",
            "schedule": f"FS-{i:03d}",
            "code": code,
            "charge_cents": str(cents),
            "allowed_cents": str(cents * 8 // 10),
            "price_type": "",
            "modifiers": "",
            "rental_month_from": "",
            "rental_month_to": "",
        }
        for i in n
        for code, cents in (("E0601", 10_000 + i), ("A7030", 2_500 + i))
    ]
    vendors = [
        {
            "legacy_id": f"V-{i:03d}",
            "name": f"Synthetic Supply {i:02d}",
            "code": f"SYNV{i:02d}",
            "email": f"vendor{i:02d}@example.test",
            "phone": _phone(7000 + i),
            "terms_days": "30",
            "currency": "USD",
            "active": "true",
        }
        for i in n
    ]
    if change:
        vendors[1]["terms_days"] = "45"
    vendors.append({**vendors[0], "name": "Synthetic Supply duplicate"})
    out["vendors"] = vendors
    return out


def _pdf(i: int) -> bytes:
    return f"%PDF-1.4\n% synthetic test document {i}\n%%EOF\n".encode("ascii")


def _csv(rows: list[dict[str, str]]) -> bytes:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def write(
    root: Path, rows: int = 24, *, change: bool = False, ssn_column: bool = False
) -> dict[str, int]:
    """Write the folder. Returns the rows written per kind."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "files").mkdir(exist_ok=True)
    for i in range(1, rows + 1):
        (root / "files" / f"doc-{i:03d}.pdf").write_bytes(_pdf(i))
    found = records(rows, change=change)
    if ssn_column:
        for row in found["contacts"]:
            row["ssn"] = ""
    listed = []
    for kind, kind_rows in found.items():
        data = _csv(kind_rows)
        (root / f"{kind}.csv").write_bytes(data)
        listed.append(
            {
                "kind": kind,
                "file": f"{kind}.csv",
                "rows": len(kind_rows),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        )
    manifest = {"format": "connect-load/1", "source_system": "Synthetic generator", "files": listed}
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {kind: len(kind_rows) for kind, kind_rows in found.items()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="make_load_folder", description="Write a synthetic load folder."
    )
    parser.add_argument(
        "--out",
        default=str(Path(tempfile.gettempdir()) / "connect-load-synthetic"),
        help="the folder to write (outside the repository)",
    )
    parser.add_argument("--rows", type=int, default=24, help="rows per kind (3 to 500)")
    parser.add_argument("--change", action="store_true", help="change two rows")
    parser.add_argument("--ssn-column", action="store_true", help="add a refused ssn column")
    args = parser.parse_args(argv)
    out = Path(args.out).resolve()
    if out == REPO or REPO in out.parents:
        print("write the folder outside the repository: it is never committed", file=sys.stderr)
        return 2
    if not 3 <= args.rows <= 500:
        print("--rows is 3 to 500", file=sys.stderr)
        return 2
    counts = write(out, args.rows, change=args.change, ssn_column=args.ssn_column)
    print(f"wrote {out}")
    for kind, count in counts.items():
        print(f"  {kind}: {count} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
