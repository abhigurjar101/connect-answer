"""The thirty DME datasets of the master prompt (section 7), each scored and described.

For each dataset: where it lives, who owns it, the shape of its rows, its licence, how often
it changes, where the original comes from, who may see it, and the wrapper that makes it an
approved, versioned dataset (a library release, an approved rule set, numbered versions with
an approval, or a change history). The score says how far it is:

- 3: versioned and approved before use (a library release, a rule set, a version a second
  person approves);
- 2: versioned with history, no approval step before use;
- 1: kept, with history or partly structured;
- 0: not kept as a dataset yet.

This is the catalogue the staff and the organization read; it holds no data itself. Where a
dataset needs an expert, an owner decision or data that does not exist yet, `needs` says so.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

Wrapper = Literal["release", "rule_set", "approved_versions", "versions", "history", "none"]
Holder = Literal["library", "organization", "code", "legacy"]

WRAPPER_LABELS: Final[dict[str, str]] = {
    "release": "Library release: checksum, diff, staff approval, publish, rollback",
    "rule_set": "Rule set: versioned, approved by the organization's approver",
    "approved_versions": "Numbered versions with an approval before use",
    "versions": "Numbered versions, no approval step",
    "history": "Change history only",
    "none": "Not kept as a dataset yet",
}


@dataclass(frozen=True, slots=True)
class Dataset:
    code: str
    name: str
    audit_row: str
    holder: Holder
    where: str
    """The module and record that keep it."""
    owner: str
    schema: str
    licence: str
    refresh: str
    original_location: str
    visibility: str
    wrapper: Wrapper
    score: int
    needs: str = ""
    """What is still needed: an expert, an owner decision or data."""


_ORG = "The organization's own people with the module's permission"
_ALL = "Every organization and Connect Answer staff (public reference data)"
_OWN = "Created by the organization; its own"
_PUBLIC = "US government work, public domain"

DATASETS: Final[tuple[Dataset, ...]] = (
    Dataset("product_master", "Product master", "C0324", "organization",
            "inventory items, product families, relationships, required documents",
            "Inventory lead", "item, HCPCS, family, relationship, required documents", _OWN,
            "as products change", "Manufacturer catalogues and the HCPCS file", _ORG,
            "history", 1, "DME expert for product families (starter marked needs your review)"),
    Dataset("payer_plan_master", "Payer and plan master", "C0325", "organization",
            "coverage payers, plans, groups, administrators, networks, change history",
            "Billing lead", "payer, plan, group, administrator, network, end dates, aliases",
            _OWN, "as contracts change", "Payer contracts and cards", _ORG, "history", 1,
            "owner decision on a shared payer master"),
    Dataset("product_qualification", "Product qualification", "C0326", "organization",
            "rules: qualification rule sets per HCPCS and payer", "Compliance lead",
            "rule set: requirements per item code and payer", _OWN, "as policies change",
            "LCDs and payer policies", _ORG, "rule_set", 3),
    Dataset("documentation_requirements", "Documentation requirements", "C0327",
            "library", "library: CMS WOPD list; rules: document requirements in rule sets",
            "Connect Answer knowledge staff", "item code on the WOPD list", _PUBLIC,
            "as released", "CMS WOPD list page", _ALL, "release", 3,
            "DME billing/compliance review of the WOPD check"),
    Dataset("prescription_requirements", "Prescription requirements", "C0328",
            "organization", "rules: per-payer prescription requirement rule sets",
            "Compliance lead", "payer, required prescription elements", _OWN,
            "as payer rules change", "Payer policies", _ORG, "rule_set", 3,
            "DME billing/compliance review"),
    Dataset("prior_auth", "Prior authorization", "C0329", "library",
            "library: CMS Required Prior Authorization List", "Connect Answer knowledge staff",
            "item code, list date", _PUBLIC, "as released", "CMS prior authorization page",
            _ALL, "release", 3, "payer (non-Medicare) prior authorization lists: data"),
    Dataset("same_similar", "Same or similar", "C0330", "code",
            "intake: asked live through portal agents", "Intake lead",
            "patient, item code, answer", "Payer portal terms", "per order",
            "Payer portals", _ORG, "none", 0, "not a dataset: a live question per order"),
    Dataset("product_diagnosis", "Product to diagnosis mapping", "C0331", "organization",
            "rules: diagnosis mapping drafts from LCD articles", "Compliance lead",
            "item code, ICD-10 groups", _PUBLIC, "weekly with the articles",
            "CMS LCD policy articles", _ORG, "rule_set", 3, "DME coding review of each draft"),
    Dataset("eligibility_interpretation", "Eligibility interpretation", "C0332", "code",
            "eligibility: interpretation in code", "Billing lead",
            "response field, meaning", _OWN, "with releases", "Clearinghouse responses",
            _ORG, "none", 0, "owner decision: kept in code"),
    Dataset("fee_schedules", "Reimbursement and fee schedules", "C0333", "organization",
            "billing: fee schedule versions (approval switch); library: DMEPOS fee schedule",
            "Billing lead", "code, modifiers, rate, dates, branch, plan", _OWN,
            "quarterly (DMEPOS) and per contract", "Payer contracts; CMS DMEPOS file", _ORG,
            "approved_versions", 3),
    Dataset("resupply_frequency", "Resupply frequency", "C0334", "organization",
            "rules: replacement schedule rule sets", "Resupply lead",
            "item code, payer, days", _OWN, "as payer rules change", "Payer policies", _ORG,
            "rule_set", 3),
    Dataset("therapy_compliance", "Therapy compliance", "C0335", "organization",
            "rules: usage pattern rule sets", "Clinical lead", "item code, payer, thresholds",
            _OWN, "as payer rules change", "LCDs and payer policies", _ORG, "rule_set", 3),
    Dataset("billing_modifiers", "Billing modifiers", "C0336", "organization",
            "billing: fee lines and modifier checks", "Billing lead",
            "code, modifier, when it applies", _OWN, "as rules change", "CMS and payer manuals",
            _ORG, "history", 1, "DME billing review"),
    Dataset("rental_purchase", "Rental and purchase", "C0337", "organization",
            "billing: fee lines; reference: HCPCS pricing indicator", "Billing lead",
            "code, rental months, purchase option", _PUBLIC, "quarterly",
            "HCPCS file and fee schedules", _ORG, "versions", 2,
            "owner decision on scope beyond H1"),
    Dataset("replacement_repair", "Replacement and repair", "C0338", "organization",
            "resupply: replacement schedule only", "Resupply lead",
            "item code, useful life, repair rules", _OWN, "as rules change",
            "CMS reasonable useful lifetime rules", _ORG, "none", 0, "DME expert and data"),
    Dataset("denial_reasons", "Denial reasons and resolution", "C0339", "code",
            "billing: CARC reasons mapped to scrub checks", "Billing lead",
            "reason code, check, resolution", "X12 code lists (licence for the full list)",
            "as code lists change", "X12 CARC/RARC lists", _ORG, "none", 1,
            "billing expert"),
    Dataset("document_classification", "Document classification", "C0340", "code",
            "intake: page sorting model with keyword cross-check", "Intake lead",
            "page, class, confidence", _OWN, "with corrections", "Corrected pages", _ORG,
            "history", 1),
    Dataset("field_extraction", "Field extraction", "C0341", "organization",
            "intake: field catalog and reader hints", "Intake lead",
            "field, kind, critical, hints", _OWN, "with corrections", "Corrected fields", _ORG,
            "history", 1),
    Dataset("exceptions", "Exceptions and resolution", "C0342", "organization",
            "workqueue: items and their resolution", "Operations lead",
            "item kind, resolution", _OWN, "continuous", "Work queue", _ORG, "none", 0,
            "data: defined after intelligence events flow"),
    Dataset("sops", "Standard operating procedures", "C0343", "organization",
            "knowledge: organization source registry", "Each source's named owner",
            "title, kind, scope, text, original location", _OWN, "per source's review date",
            "The organization's documents", "Per source: everyone, or named people and roles",
            "approved_versions", 3),
    Dataset("payer_portals", "Payer portal and integration directory", "C0344",
            "organization", "coverage: payer directory (portal, eligibility ids, claim route)",
            "Billing lead", "payer, portal type, address, contacts, integration ids", _OWN,
            "as portals change", "Payer websites", _ORG, "history", 1),
    Dataset("physician_templates", "Physician templates", "C0345", "organization",
            "intake: doctor-request templates with versions and approval",
            "Intake lead", "template, merge fields, version", _OWN, "as wording changes",
            "Written by the organization", _ORG, "approved_versions", 3),
    Dataset("patient_templates", "Patient templates", "C0346", "organization",
            "messaging: patient templates with versions and approval", "Operations lead",
            "template, channel, version", _OWN, "as wording changes",
            "Written by the organization", _ORG, "approved_versions", 3),
    Dataset("equipment_catalog", "Manufacturer and equipment catalog", "C0347", "library",
            "library: FDA AccessGUDID; inventory items", "Connect Answer knowledge staff",
            "device identifier, company, product code", "Public domain (FDA)", "monthly",
            "AccessGUDID download", _ALL, "release", 3),
    Dataset("fulfillment_rules", "Inventory and fulfillment rules", "C0348", "code",
            "inventory: stock, lot expiry and allocation in code", "Inventory lead",
            "rule, value", _OWN, "with releases", "Operations", _ORG, "none", 0,
            "owner decision: kept in code"),
    Dataset("order_outcomes", "Historical order outcomes", "C0349", "organization",
            "intelligence: tenant event history (ids and codes)", "Operations lead",
            "order id, event, outcome", _OWN, "continuous", "Orders", _ORG, "history", 1,
            "legacy history: imported with connect-load"),
    Dataset("claim_outcomes", "Historical claim outcomes", "C0350", "organization",
            "billing: remittances and denials per claim", "Billing lead",
            "claim, payer, outcome, reason", _OWN, "continuous", "Remittances", _ORG,
            "history", 1, "legacy history: imported with connect-load"),
    Dataset("evaluation_sets", "Evaluation datasets", "C0351", "organization",
            "knowledge: golden cases; intake: reading cases", "Compliance lead",
            "case, facts, expected verdict", _OWN, "as cases are added", "Corrected orders",
            _ORG, "versions", 2),
    Dataset("corrections", "Human correction library", "C0352", "organization",
            "intake: field checks", "Intake lead", "field, value, correction", _OWN,
            "continuous", "People's corrections", _ORG, "history", 2),
    Dataset("benchmarks", "Operational benchmarks", "C0353", "organization",
            "knowledge: benchmark metrics (shell)", "Operations lead",
            "metric, period, value, sample size", _OWN, "monthly once data flows",
            "Intelligence events", _ORG, "versions", 0,
            "data: values appear once intelligence events flow"),
)  # fmt: skip

DATASETS_BY_CODE: Final[dict[str, Dataset]] = {d.code: d for d in DATASETS}


def needing_wrapper() -> tuple[Dataset, ...]:
    """Datasets scored below 2 that are kept as data (not code or a live question)."""
    return tuple(d for d in DATASETS if d.score < 2 and d.holder in ("organization", "library"))
