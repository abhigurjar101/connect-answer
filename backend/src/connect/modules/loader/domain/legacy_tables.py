"""The existing product's order type and AI config tables, read as an import source.

Staff export each table below to a CSV file named after it (`order_type_ref.csv`), header
row as the table's column names, and point `connect-load` at the folder with
`--legacy-tables`. The rows are turned here, in memory, into the neutral kinds
`order_types` and `order_type_ai_configs`, which the loader then checks and keeps as drafts
a person accepts or dismisses. Nothing is overwritten and no value is printed: only counts
and notes without values.

What each table gives (column names are matched without regard to case):

- `order_type_ref`, one order type per row: its id is the draft's `legacy_id`; the name
  gives the code (letters and digits, upper case, up to 20; a clash takes the id as a
  suffix) and the name; the description; the status id as the legacy status, listed for a
  person to map; the appointment duration in minutes; the billing validation and patient
  claim flags; and yes/no flags (same day, resupply, prescription, chart notes, approval
  required, billing off, compliance) kept as words for the person to read. Urgency,
  service or equipment, dates, delivery type and claim route are not in the table: they
  stay empty, for a person to set.
- `xref_order_type_tag`: the type's tags (the first ten).
- `ai_config`, one config per row, only those whose entity is an order type (an entity
  type naming an order type, or any entity id that is an order type of the file): name,
  enabled, default, the rule link when it is https without a query (a link with a query may
  carry an access key and is dropped), the configuration text, plan coverage tags, and the
  minimum qualification as a display-only score: the old product only stored and showed it,
  so it is never used to decide anything.
- `xref_ai_config_insurance`: the payers a config is for, as the old product's payer ids.
- `ai_config_rule_history`: the newest rule version number of a config.

Read but not imported: the order type's products, branch packages, forms, documents,
diagnosis codes, resupply links and validations (other kinds own those), and the claim
tables `blg_claim_submission` and `blg_ready_submission` (per-claim records with patient
data: no routing rule is in them) and `xref_order_routing_errors` (delivery routing to
technicians, not claim routing). The claim routing matrix is imported from its own
spreadsheet.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

LEGACY_TABLES: tuple[str, ...] = (
    "order_type_ref",
    "xref_order_type_tag",
    "ai_config",
    "xref_ai_config_insurance",
    "ai_config_rule_history",
)
"""The tables read, each from `<table>.csv`. Only `order_type_ref` is required."""

NOT_IMPORTED: tuple[str, ...] = (
    "order_type_product",
    "order_type_branch_package",
    "order_type_branch_package_cpt",
    "xref_order_type_cmn_form",
    "xref_order_type_document",
    "xref_order_type_form",
    "xref_order_type_ref_icd_code_ref",
    "xref_order_type_resupply_order_type",
    "xref_order_type_validation",
    "blg_claim_submission",
    "blg_ready_submission",
    "xref_order_routing_errors",
)
"""Tables a folder may hold that are not turned into drafts. A file of one is left unread."""

MAX_TAGS = 10
_FLAGS: tuple[tuple[str, str], ...] = (
    ("same_day_flg", "same day"),
    ("resupply_flg", "resupply"),
    ("rx_flg", "prescription needed"),
    ("chart_notes_flg", "chart notes needed"),
    ("approval_required_flg", "approval required"),
    ("cmpl_flg", "compliance"),
)
_NOT_CODE = re.compile(r"[^A-Z0-9]+")


@dataclass
class Translation:
    """The neutral rows made, by kind, and what was left out, in words without values."""

    rows: dict[str, list[dict[str, str]]] = field(default_factory=dict[str, list[dict[str, str]]])
    notes: list[str] = field(default_factory=list[str])

    def note(self, count: int, words: str) -> None:
        if count:
            self.notes.append(f"{count} {words}")


_NULLS = ("NULL", "\\N")


def _lower(row: Mapping[str, str]) -> dict[str, str]:
    """A row by lower-case column name; an export's NULL (written `NULL` or backslash-N)
    is empty."""
    found: dict[str, str] = {}
    for key, value in row.items():
        if key:
            text = (value or "").strip()
            found[key.strip().lower()] = "" if text in _NULLS else text
    return found


def flag(value: str) -> bool | None:
    """A legacy yes/no: `Y`/`N`, `1`/`0`, a MySQL bit as `b'1'` or a byte, true/false."""
    text = value.strip().lower()
    if text in ("y", "yes", "1", "true", "b'1'", "\x01"):
        return True
    if text in ("n", "no", "0", "false", "b'0'", "\x00"):
        return False
    return None


def _bool(value: str) -> str:
    found = flag(value)
    return "" if found is None else ("true" if found else "false")


def _code(name: str) -> str:
    return _NOT_CODE.sub("", name.upper())[:20]


def _minutes(value: str) -> str:
    try:
        minutes = int(Decimal(value))
    except InvalidOperation, ValueError:
        return ""
    return str(minutes) if 5 <= minutes <= 1440 else ""


def _score(value: str) -> str:
    try:
        return format(Decimal(value).normalize(), "f")[:20] if value else ""
    except InvalidOperation:
        return ""


def _is_order_type_entity(entity_type: str) -> bool:
    words = entity_type.upper().replace("-", "_").replace(" ", "_")
    return "ORDER_TYPE" in words or words in ("ORDERTYPE", "ORDER")


def _by(rows: Iterable[dict[str, str]], key: str) -> dict[str, list[dict[str, str]]]:
    found: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        found.setdefault(row.get(key, ""), []).append(row)
    return found


def translate(tables: Mapping[str, Iterable[Mapping[str, str]]]) -> Translation:
    """The legacy tables' rows as neutral `order_types` and `order_type_ai_configs` rows."""
    out = Translation()
    types = [_lower(r) for r in tables.get("order_type_ref", ())]
    tags = _by((_lower(r) for r in tables.get("xref_order_type_tag", ())), "order_type_id")
    configs = [_lower(r) for r in tables.get("ai_config", ())]
    payers = _by((_lower(r) for r in tables.get("xref_ai_config_insurance", ())), "ai_config_id")
    history = _by((_lower(r) for r in tables.get("ai_config_rule_history", ())), "ai_config_id")

    made: list[dict[str, str]] = []
    codes: set[str] = set()
    type_ids: set[str] = set()
    no_name = many_tags = 0
    for row in types:
        legacy = row.get("order_type_id", "")
        name = " ".join(row.get("order_type_nm", "").split())
        code = _code(name)
        if not legacy or not code:
            no_name += 1
            continue
        if code in codes:
            code = f"{code[: 19 - len(legacy)]}-{legacy}"[-20:]
        codes.add(code)
        type_ids.add(legacy)
        own_tags = [t.get("tag", "").replace("|", " ").strip() for t in tags.get(legacy, [])]
        own_tags = [t for t in own_tags if t]
        if len(own_tags) > MAX_TAGS:
            many_tags += 1
        words = [w for column, w in _FLAGS if flag(row.get(column, "")) is True]
        if flag(row.get("blg_enable_flg", "")) is False:
            words.append("billing off")
        made.append(
            {
                "legacy_id": legacy,
                "code": code,
                "name": name[:80],
                "description": " ".join(row.get("order_type_dsc", "").split())[:1000],
                "tags": "|".join(own_tags[:MAX_TAGS]),
                "skip_billing_validation": _bool(row.get("is_billing_val", "")),
                "skip_insurance_claim": _bool(row.get("is_patient_claim", "")),
                "appointment_minutes": _minutes(row.get("appointment_duration", "")),
                "legacy_status": f"status {row['status_id']}" if row.get("status_id") else "",
                "legacy_flags": "|".join(words),
            }
        )
    out.rows["order_types"] = made
    out.note(no_name, "order type rows had no id or no name and were left out")
    out.note(many_tags, f"order types had more than {MAX_TAGS} tags; the first {MAX_TAGS} kept")

    kept: list[dict[str, str]] = []
    other_entity = no_type = dropped_links = 0
    for row in configs:
        legacy = row.get("ai_config_id", "")
        entity = row.get("entity_id", "")
        entity_type = row.get("entity_type", "")
        if not _is_order_type_entity(entity_type) and not (entity_type == "" and entity):
            other_entity += 1
            continue
        if entity not in type_ids or not legacy:
            no_type += 1
            continue
        link = row.get("rule_url", "")
        if link and (not link.lower().startswith("https://") or "?" in link or len(link) > 300):
            dropped_links += 1
            link = ""
        versions = sorted(
            (h.get("rule_version_no", "") for h in history.get(legacy, [])),
            key=lambda v: (len(v), v),
        )
        enabled = flag(row.get("is_enabled", ""))
        kept.append(
            {
                "legacy_id": legacy,
                "order_type": entity,
                "name": " ".join(row.get("config_name", "").split())[:80],
                "kind": "qualification",
                "minimum_score": _score(row.get("minimum_qualification", "")),
                "rule_url": link,
                "active": "" if enabled is None else ("true" if enabled else "false"),
                "default_config": _bool(row.get("is_default_config", "")),
                "payer_legacy_ids": " ".join(
                    p.get("insurance_provider_id", "") for p in payers.get(legacy, [])
                ).strip()[:2000],
                "rule_version": versions[-1][:20] if versions else "",
                "plan_coverage_tags": " ".join(row.get("plan_coverage_tags", "").split())[:1000],
                "instructions": row.get("ai_configuration_text", "")[:20000],
            }
        )
    out.rows["order_type_ai_configs"] = kept
    out.note(other_entity, "AI configs are for something other than an order type; left out")
    out.note(no_type, "AI configs name an order type not in the file; left out")
    out.note(dropped_links, "AI config rule links were not plain https links and were dropped")
    return out
