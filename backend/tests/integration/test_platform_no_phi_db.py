"""The shared platform database holds no patient data (audit row C0069).

The platform database is shared by every organization (jobs, `tenant_work_item`, platform
events, the knowledge library, Alex's webhook tables, the AI usage meter, the integration
call log). Patient data lives only in each organization's own database. This test reads the
migrated platform schema and fails on any column whose name says it holds a person's
details or free text, unless it is in the reviewed list below with the reason it is allowed.
`backend/tests/unit/test_platform_payloads.py` checks what the code writes there.
"""

from __future__ import annotations

import re

from sqlalchemy import Engine, text

# Names that point at a person's details, health details or free text.
PHI_NAME = re.compile(
    r"(^|_)(name|full_name|dob|birth|phone|mobile|fax|address|street|city|zip|postal|ssn|"
    r"social|mbi|medicare|member|subscriber|patient|diagnos|icd|hcpcs|note|notes|text|body|"
    r"message|transcript|summary|email|comment|reason|detail|details|payload|content|prompt|"
    r"answer|question|said|words)($|_)"
)
# Ids, kinds, times and hashes are not data about a person.
NOT_DATA = re.compile(r"_(id|ids|type|at|sha256|count|key|code|kind)$")

# Reviewed: platform columns whose names match but that hold no patient data. Each says why.
REVIEWED: dict[str, str] = {
    # Website visitors who asked to be contacted on the public site. They belong to no
    # organization and are prospective customers, not patients: their contact details are
    # kept by design, with consent, until sales follows up. The message is what a visitor
    # typed, so a visitor could type a health detail there (see the report's proposal).
    "concierge_leads.name": "a website visitor (prospective customer), by design",
    "concierge_leads.email": "a website visitor, by design",
    "concierge_leads.phone": "a website visitor, by design",
    "concierge_leads.message": "what a website visitor typed, by design",
    "concierge_voice_calls.phone": "a visitor who asked the website to call them",
    "concierge_voice_calls.first_name": "a visitor who asked the website to call them",
    "concierge_voice_calls.failure_reason": "why the call failed (a vendor code)",
    # Platform events and job runs: ids and codes, and who asked for a run and why.
    "job_trigger.payload": "who asked for a job run (staff) and why",
    "dead_letter.payload": "a platform event: ids and codes only",
    "messaging_outbox.payload": "a platform event: ids and codes only",
    # The knowledge library: public coverage policies (CMS and payer text) and staff notes.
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
    # Reference lists and staff settings.
    "ai_model_price.note": "staff's note on a model price",
    "eligibility_payer_catalogue.name": "a payer's name",
    "loader_saved_mappings.name": "the name staff gave a column mapping",
    "platform_app_versions.message": "the update message a phone app shows",
    "scribe_drug_list_runs.file_name": "the public drug list file loaded",
    "scribe_drug_list_runs.message": "the load's outcome",
}


def _columns(engine: Engine) -> list[tuple[str, str, str]]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT table_name, column_name, data_type FROM information_schema.columns"
                " WHERE table_schema = 'public' AND table_name <> 'alembic_version'"
                " ORDER BY table_name, ordinal_position"
            )
        ).all()
    return [(str(t), str(c), str(d)) for t, c, d in rows]


def _flagged(column: str) -> bool:
    return bool(PHI_NAME.search(column)) and not NOT_DATA.search(column)


def test_platform_columns_hold_no_patient_data(platform_engine: Engine) -> None:
    columns = _columns(platform_engine)
    tables = {table for table, _, _ in columns}
    # The platform tables of wave 1 are part of the check.
    assert {
        "tenant_work_item",
        "job_trigger",
        "knowledge_items",
        "knowledge_passages",
        "acquisition_webhook_endpoints",
        "acquisition_webhook_receipts",
    } <= tables
    flagged = sorted(
        f"{table}.{column}"
        for table, column, _ in columns
        if _flagged(column) and f"{table}.{column}" not in REVIEWED
    )
    assert flagged == []


def test_shared_tables_keep_ids_and_codes_only(platform_engine: Engine) -> None:
    """Alex's webhook tables keep which organization and source a hook belongs to and the
    delivery keys; a lead's details go straight to the organization's own database. The
    work queue keeps which organization has work. None of them has a JSON or file column."""
    columns = _columns(platform_engine)
    for table in (
        "acquisition_webhook_endpoints",
        "acquisition_webhook_receipts",
        "tenant_work_item",
    ):
        kinds = {column: kind for t, column, kind in columns if t == table}
        assert kinds, table
        assert not any(kind in {"jsonb", "json", "bytea"} for kind in kinds.values()), table
        assert not any(_flagged(column) for column in kinds), table


def test_the_reviewed_list_names_real_columns(platform_engine: Engine) -> None:
    present = {f"{t}.{c}" for t, c, _ in _columns(platform_engine)}
    assert sorted(set(REVIEWED) - present) == []
