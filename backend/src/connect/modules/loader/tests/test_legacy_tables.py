"""The existing product's order type and AI config table exports as an import source: rows
turned into the neutral kinds, the minimum qualification kept as a display-only score,
links that may carry a key dropped, and a folder read without writing anything. Every id,
name and value is invented."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from connect.modules.loader.application.ports import FolderError
from connect.modules.loader.domain.format import BY_KIND, clean_row
from connect.modules.loader.domain.legacy_tables import flag, translate
from connect.modules.loader.infrastructure.legacy_tables import LegacyTablesFolder

TYPES = [
    {
        "ORDER_TYPE_ID": "11",
        "STATUS_ID": "1",
        "ORDER_TYPE_NM": "Sleep Setup",
        "ORDER_TYPE_DSC": "Invented  setup",
        "SAME_DAY_FLG": "Y",
        "BLG_ENABLE_FLG": "N",
        "APPOINTMENT_DURATION": "45",
        "IS_BILLING_VAL": "b'1'",
        "IS_PATIENT_CLAIM": "NULL",
    },
    {"ORDER_TYPE_ID": "12", "STATUS_ID": "2", "ORDER_TYPE_NM": "sleep-setup"},
    {"ORDER_TYPE_ID": "13", "STATUS_ID": "1", "ORDER_TYPE_NM": ""},
]
TAGS = [{"ORDER_TYPE_ID": "11", "TAG": f"tag{i}"} for i in range(12)]
CONFIGS = [
    {
        "AI_CONFIG_ID": "501",
        "ENTITY_TYPE": "ORDER_TYPE",
        "ENTITY_ID": "11",
        "CONFIG_NAME": "Setup rules",
        "MINIMUM_QUALIFICATION": "72.50",
        "IS_ENABLED": "1",
        "IS_DEFAULT_CONFIG": "0",
        "rule_url": "https://rules.example.test/a?sig=invented",
        "AI_CONFIGURATION_TEXT": "Check the invented things.",
    },
    {"AI_CONFIG_ID": "502", "ENTITY_TYPE": "PAYER", "ENTITY_ID": "11", "CONFIG_NAME": "x"},
    {"AI_CONFIG_ID": "503", "ENTITY_TYPE": "ORDER_TYPE", "ENTITY_ID": "99", "CONFIG_NAME": "y"},
]
PAYERS = [
    {"AI_CONFIG_ID": "501", "INSURANCE_PROVIDER_ID": "7"},
    {"AI_CONFIG_ID": "501", "INSURANCE_PROVIDER_ID": "8"},
]
HISTORY = [
    {"AI_CONFIG_ID": "501", "RULE_VERSION_NO": "9"},
    {"AI_CONFIG_ID": "501", "RULE_VERSION_NO": "10"},
]


def test_flags_read_every_way_the_old_tables_write_them() -> None:
    assert [flag(v) for v in ("Y", "n", "1", "b'0'", "\x01", "", "maybe")] == [
        True,
        False,
        True,
        False,
        True,
        None,
        None,
    ]


def test_tables_become_order_type_and_ai_config_rows() -> None:
    found = translate(
        {
            "order_type_ref": TYPES,
            "xref_order_type_tag": TAGS,
            "ai_config": CONFIGS,
            "xref_ai_config_insurance": PAYERS,
            "ai_config_rule_history": HISTORY,
        }
    )
    types = found.rows["order_types"]
    assert [t["code"] for t in types] == ["SLEEPSETUP", "SLEEPSETUP-12"]
    first = types[0]
    assert first["legacy_status"] == "status 1" and first["appointment_minutes"] == "45"
    assert first["skip_billing_validation"] == "true" and first["skip_insurance_claim"] == ""
    assert first["legacy_flags"].split("|") == ["same day", "billing off"]
    assert len(first["tags"].split("|")) == 10
    # Urgency, service kind, dates and the claim route are not in the old table.
    assert "urgency" not in first and "claim_route" not in first

    (config,) = found.rows["order_type_ai_configs"]
    assert config["order_type"] == "11" and config["minimum_score"] == "72.5"
    assert config["rule_url"] == "" and config["payer_legacy_ids"] == "7 8"
    assert config["rule_version"] == "10" and config["active"] == "true"
    assert any("no id or no name" in n for n in found.notes)
    assert any("other than an order type" in n for n in found.notes)
    assert any("not in the file" in n for n in found.notes)
    assert any("dropped" in n for n in found.notes)
    for kind, rows in found.rows.items():
        for row in rows:
            clean_row(BY_KIND[kind], row)


def _write(folder: Path, table: str, rows: list[dict[str, str]]) -> None:
    header = sorted({k for r in rows for k in r})
    with (folder / f"{table}.csv").open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, header)
        writer.writeheader()
        writer.writerows(rows)


def test_a_folder_of_exports_reads_as_a_load_folder_and_writes_nothing(tmp_path: Path) -> None:
    with pytest.raises(FolderError, match="order_type_ref"):
        LegacyTablesFolder(tmp_path)
    _write(tmp_path, "order_type_ref", TYPES)
    _write(tmp_path, "ai_config", CONFIGS)
    before = sorted(p.name for p in tmp_path.iterdir())
    folder = LegacyTablesFolder(tmp_path)
    _sha, manifest = folder.manifest()
    listed = {f["kind"]: f["rows"] for f in manifest["files"]}
    assert listed == {"order_types": 2, "order_type_ai_configs": 1}
    sha, header, rows = folder.read("order_types.csv")
    assert header[0] == "legacy_id" and len(rows) == 2 and len(sha) == 64
    with pytest.raises(FolderError):
        folder.read("contacts.csv")
    assert sorted(p.name for p in tmp_path.iterdir()) == before
