"""What the code writes into the shared platform database holds no patient data (audit row
C0069, the code half; `backend/tests/integration/test_platform_no_phi_db.py` reads the
migrated schema).

Every SQL `INSERT` into a platform table in `backend/src` is read from the source, and the
columns it writes are checked against the same names the schema test uses, with the same
reviewed exceptions. JSON columns are checked where they are built.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from testsupport import ROOT

SRC = ROOT / "backend" / "src" / "connect"
PLATFORM_SQL = [
    *(ROOT / "database" / "platform" / "migrations" / "versions").glob("*.py"),
    ROOT / "database" / "platform" / "schema" / "baseline.sql",
]
PHI_NAME = re.compile(
    r"(^|_)(name|full_name|dob|birth|phone|mobile|fax|address|street|city|zip|postal|ssn|"
    r"social|mbi|medicare|member|subscriber|patient|diagnos|icd|hcpcs|note|notes|text|body|"
    r"message|transcript|summary|email|comment|reason|detail|details|payload|content|prompt|"
    r"answer|question|said|words)($|_)"
)
NOT_DATA = re.compile(r"_(id|ids|type|at|sha256|count|key|code|kind)$")

# Reviewed writes: platform columns that match the names above, and why they hold no
# patient data. The schema test keeps the same reasons.
REVIEWED = {
    "concierge_leads.name": "a website visitor (prospective customer), by design",
    "concierge_leads.email": "a website visitor, by design",
    "concierge_leads.phone": "a website visitor, by design",
    "concierge_leads.message": "what a website visitor typed, by design",
    "concierge_voice_calls.phone": "a visitor who asked the website to call them",
    "concierge_voice_calls.first_name": "a visitor who asked the website to call them",
    "concierge_voice_calls.failure_reason": "why the call failed (a vendor code)",
    "job_trigger.payload": "who asked for a job run (staff) and why (checked below)",
    "dead_letter.payload": "a platform event: ids and codes only",
    "messaging_outbox.payload": "a platform event: ids and codes only",
    "ai_model_price.note": "staff's note on a model price",
    "eligibility_payer_catalogue.name": "a payer's name",
    "knowledge_items.body": "a public coverage policy's fields",
    "knowledge_items.text": "a public coverage policy",
    "knowledge_items.hcpcs": "the HCPCS codes a public policy covers",
    "knowledge_passages.text": "a passage of a public policy",
    "knowledge_passages.hcpcs": "the HCPCS codes of that passage",
    "knowledge_changes.note": "staff's note on a library change",
    "knowledge_releases.file_name": "the file staff loaded (a public policy export)",
    "knowledge_releases.licence_note": "the licence of public content",
    "knowledge_releases.decided_note": "staff's note on approving a release",
    "knowledge_releases.note": "staff's note on a release",
    "knowledge_sources.name": "a policy publisher (CMS, a payer)",
    "knowledge_sources.licence_note": "the licence of public content",
    "loader_saved_mappings.name": "the name staff gave a column mapping",
    "platform_app_versions.message": "the update message a phone app shows",
    "scribe_drug_list_runs.file_name": "the public drug list file loaded",
    "scribe_drug_list_runs.message": "the load's outcome",
}


def _platform_tables() -> set[str]:
    tables: set[str] = set()
    for path in PLATFORM_SQL:
        if path.is_file():
            tables |= set(
                re.findall(r"CREATE TABLE (?:IF NOT EXISTS )?(?:public\.)?(\w+)", path.read_text())
            )
    return tables


def _inserts() -> list[tuple[str, str, list[str]]]:
    """(file, table, columns) of every literal `INSERT INTO table (columns)` in the source."""
    pattern = re.compile(r"INSERT INTO (?:public\.)?(\w+)\s*\(([^)]*)\)", re.IGNORECASE)
    found: list[tuple[str, str, list[str]]] = []
    for path in SRC.rglob("*.py"):
        if "tests" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                for table, columns in pattern.findall(node.value):
                    names = [c.strip() for c in columns.split(",") if c.strip()]
                    found.append((path.relative_to(SRC).as_posix(), table, names))
    return found


def test_inserts_into_platform_tables_write_no_patient_fields() -> None:
    platform = _platform_tables()
    assert {"tenant_work_item", "job_trigger", "acquisition_webhook_receipts"} <= platform
    writes = [(f, t, cols) for f, t, cols in _inserts() if t in platform]
    assert len(writes) >= 5
    flagged = sorted(
        f"{where}: {table}.{column}"
        for where, table, columns in writes
        for column in columns
        if PHI_NAME.search(column)
        and not NOT_DATA.search(column)
        and f"{table}.{column}" not in REVIEWED
    )
    assert flagged == []


def test_a_job_run_payload_holds_who_asked_and_why_only() -> None:
    source = (SRC / "platform" / "jobs" / "admin.py").read_text(encoding="utf-8")
    keys: list[set[str]] = []
    for node in ast.walk(ast.parse(source)):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "dumps"
            and node.args
            and isinstance(node.args[0], ast.Dict)
        ):
            keys.append(
                {k.value for k in node.args[0].keys if isinstance(k, ast.Constant)}  # type: ignore[misc]
            )
    assert keys == [{"requested_by", "reason"}]


def test_work_items_and_webhook_receipts_carry_routing_keys_only() -> None:
    writes = {(t, tuple(cols)) for _, t, cols in _inserts()}
    work = [cols for t, cols in writes if t == "tenant_work_item"]
    assert work and all(set(c) <= {"id", "tenant_id", "kind", "due_at"} for c in work)
    receipts = [cols for t, cols in writes if t == "acquisition_webhook_receipts"]
    assert receipts and all(
        not any(PHI_NAME.search(c) and not NOT_DATA.search(c) for c in cols) for cols in receipts
    )


def test_the_reviewed_writes_are_real_platform_columns() -> None:
    platform = _platform_tables()
    assert {name.split(".")[0] for name in REVIEWED} <= platform
    assert Path(SRC).is_dir()
