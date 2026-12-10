"""The shared library of public reference data: sources, releases, items and changes.

A source is one public dataset (CMS's HCPCS file, the NCDs, OIG's exclusion list). Each time
it is read, a release is kept with its version, effective dates, licence note, the checksum
of what was read and a snapshot of it in blob storage. The release's items are the dataset's
rows in a normal form; comparing them with the current release's gives the change (added,
removed, changed), and its impact on each organization's rules and open orders.

A release from a library loader waits for staff: approved, then published (the previous
published release is superseded), or rejected. Rolling back marks the published release
rolled back and publishes the one before it again. The weekly HCPCS and LCD jobs already put
their data into use; their releases are recorded as published, with the change shown.

No patient data: every source here is public reference data.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from connect.platform.common.errors import ConflictError, ValidationError

SourceKind = Literal[
    "code_set",
    "coverage_policy",
    "required_list",
    "exclusion_list",
    "competitive_bidding",
    "device",
    "recall",
    "product_classification",
    "fee_schedule",
]
Access = Literal["public", "needs_authorized_access"]
ReleaseState = Literal["pending", "approved", "published", "superseded", "rejected", "rolled_back"]
ChangeKind = Literal["release", "rollback"]
ChangeState = Literal["pending", "approved", "published", "rejected", "rolled_back", "recorded"]

RELEASE_STATES: tuple[ReleaseState, ...] = (
    "pending",
    "approved",
    "published",
    "superseded",
    "rejected",
    "rolled_back",
)
RELEASE_STATE_LABELS: dict[str, str] = {
    "pending": "Waiting for approval",
    "approved": "Approved, not published",
    "published": "Published (in use)",
    "superseded": "Superseded",
    "rejected": "Rejected",
    "rolled_back": "Rolled back",
}

MAX_ITEMS = 200_000
"""The most rows one release keeps. A bigger file (the whole GUDID) is filtered first."""
MAX_LISTED_KEYS = 500
"""The most keys of each kind a change lists; the counts are always whole."""
MAX_NOTE = 1000
MAX_TEXT = 400_000

_CODE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_HCPCS = re.compile(r"^[A-Z][0-9]{4}$")


@dataclass(frozen=True, slots=True)
class SourceInfo:
    """One public dataset as the catalogue describes it (seeded by `pl_0009`)."""

    code: str
    name: str
    publisher: str
    kind: SourceKind
    access: Access
    cadence: str
    licence_note: str
    url: str = ""
    loader: str = ""
    """The parser that reads its file (`infrastructure/loaders`). Empty: a job records it."""
    recorded_by_job: str = ""
    """The scheduler job that already keeps this data in use, which records each release."""
    policy_text: bool = False
    """Whether its items hold policy text that policy search indexes."""
    owner: str = "Connect Answer knowledge staff"
    """Who at Connect Answer answers for this source: loads, checks and publishes it."""
    schema: str = ""
    """The shape of one row as the library keeps it."""
    visibility: str = "Every organization and Connect Answer staff (public reference data)"
    """Who may see its rows."""
    terms_required: bool = False
    """The publisher shows terms of use that a named staff member accepts, recorded in the
    library, before the source is fetched (the Medicare Coverage Database's licence screen)."""
    may_hold_cpt: bool = False
    """Its files may carry CPT codes and descriptions (AMA copyright): without a recorded
    CPT licence they are taken out before anything is kept."""


@dataclass(frozen=True, slots=True)
class Source:
    """A catalogue entry as kept in the platform database, with what staff changed."""

    code: str
    name: str
    publisher: str
    kind: str
    access: str
    url: str
    licence_note: str
    cadence: str
    active: bool
    auto_check: bool
    updated_at: datetime
    updated_by: str


_CMS_LICENCE = (
    "US government work, public domain. CPT codes and descriptions that appear in some CMS"
    " files are AMA copyright and need an AMA licence before use in a product."
)

CATALOGUE: tuple[SourceInfo, ...] = (
    SourceInfo(
        code="cms_hcpcs",
        name="HCPCS Level II codes",
        publisher="CMS",
        kind="code_set",
        access="public",
        cadence="quarterly",
        licence_note="US government work, public domain.",
        url="https://www.cms.gov/medicare/coding-billing/healthcare-common-procedure-system/quarterly-update",
        recorded_by_job="refresh-hcpcs-codes",
        schema="code, short description; body: long description, pricing indicator, added on",
    ),
    SourceInfo(
        code="cms_lcd",
        name="Local Coverage Determinations (LCDs)",
        publisher="CMS Medicare Coverage Database",
        kind="coverage_policy",
        access="public",
        cadence="weekly",
        licence_note=_CMS_LICENCE,
        url="https://downloads.cms.gov/medicare-coverage-database/downloads/exports/current_lcd.zip",
        loader="cms_lcd",
        recorded_by_job="refresh-medicare-lcds",
        policy_text=True,
        schema="LCD id, title, policy text, HCPCS codes, contractors, effective dates",
        terms_required=True,
        may_hold_cpt=True,
    ),
    SourceInfo(
        code="cms_ncd",
        name="National Coverage Determinations (NCDs)",
        publisher="CMS Medicare Coverage Database",
        kind="coverage_policy",
        access="public",
        cadence="weekly",
        licence_note=_CMS_LICENCE,
        url="https://downloads.cms.gov/medicare-coverage-database/downloads/exports/ncd.zip",
        loader="cms_ncd",
        policy_text=True,
        schema="NCD id, title, policy text, effective dates (national)",
        terms_required=True,
        may_hold_cpt=True,
    ),
    SourceInfo(
        code="cms_articles",
        name="LCD policy articles (billing and coding)",
        publisher="CMS Medicare Coverage Database",
        kind="coverage_policy",
        access="public",
        cadence="weekly",
        licence_note=_CMS_LICENCE,
        url="https://downloads.cms.gov/medicare-coverage-database/downloads/exports/current_article.zip",
        loader="cms_articles",
        policy_text=True,
        schema=(
            "article id, title, coding text, HCPCS codes, contractors, dates; body: related"
            " LCDs, covered ICD-10 codes"
        ),
        terms_required=True,
        may_hold_cpt=True,
    ),
    SourceInfo(
        code="cms_pa_list",
        name="DMEPOS Required Prior Authorization List",
        publisher="CMS",
        kind="required_list",
        access="public",
        cadence="as released",
        licence_note="US government work, public domain.",
        url="https://www.cms.gov/research-statistics-data-and-systems/monitoring-programs/medicare-ffs-compliance-programs/dmepos/prior-authorization-process-for-certain-durable-medical-equipment-prosthetic-orthotics-supplies-items",
        loader="cms_required_list",
    ),
    SourceInfo(
        code="cms_wopd_list",
        name="Written Order Prior to Delivery (WOPD) list",
        publisher="CMS",
        kind="required_list",
        access="public",
        cadence="as released",
        licence_note="US government work, public domain.",
        url="https://www.cms.gov/research-statistics-data-and-systems/monitoring-programs/medicare-ffs-compliance-programs/dmepos/prior-authorization-process-for-certain-durable-medical-equipment-prosthetic-orthotics-supplies-items",
        loader="cms_required_list",
    ),
    SourceInfo(
        code="oig_leie",
        name="List of Excluded Individuals and Entities (LEIE)",
        publisher="HHS Office of Inspector General",
        kind="exclusion_list",
        access="public",
        cadence="monthly",
        licence_note=(
            "US government work, public domain. Dates of birth and street addresses in the"
            " file are not kept."
        ),
        url="https://oig.hhs.gov/exclusions/downloadables/UPDATED.csv",
        loader="oig_leie",
    ),
    SourceInfo(
        code="dmepos_cbp",
        name="DMEPOS Competitive Bidding Program (product categories and areas)",
        publisher="CMS / Palmetto GBA (CBIC)",
        kind="competitive_bidding",
        access="public",
        cadence="per round",
        licence_note="US government work, public domain.",
        url="https://www.dmecompetitivebid.com/",
        loader="dmepos_cbp",
    ),
    SourceInfo(
        code="fda_gudid",
        name="AccessGUDID device identifiers",
        publisher="FDA / National Library of Medicine",
        kind="device",
        access="public",
        cadence="monthly",
        licence_note="Public domain (FDA). Filter the full release to the product codes needed.",
        url="https://accessgudid.nlm.nih.gov/download",
        loader="fda_gudid",
    ),
    SourceInfo(
        code="fda_recalls",
        name="FDA medical device recalls",
        publisher="FDA (openFDA)",
        kind="recall",
        access="public",
        cadence="weekly",
        licence_note="Public domain (openFDA). Not for clinical decisions on its own.",
        url="https://api.fda.gov/device/recall.json?limit=1000",
        loader="fda_recalls",
    ),
    SourceInfo(
        code="pdac_dmecs",
        name="PDAC DMECS product classification and code history",
        publisher="PDAC (Palmetto GBA)",
        kind="product_classification",
        access="needs_authorized_access",
        cadence="as released",
        licence_note=(
            "Needs authorized access and agreement to the PDAC/DMECS terms. Agreement screens"
            " are never bypassed and nothing is copied in bulk without that authorization."
        ),
        url="https://www4.palmettogba.com/pdac_dmecs/",
        loader="pdac_dmecs",
    ),
    SourceInfo(
        code="cms_dmepos_fee",
        name="DMEPOS fee schedule",
        publisher="CMS",
        kind="fee_schedule",
        access="public",
        cadence="quarterly",
        licence_note="US government work, public domain.",
        url="https://www.cms.gov/medicare/payment/fee-schedules/dmepos/dmepos-fee-schedule",
        loader="cms_dmepos",
        schema=(
            "HCPCS code with modifiers; body: category, jurisdiction, floor, ceiling and the"
            " non-rural and rural amount per state"
        ),
    ),
)

SOURCES: dict[str, SourceInfo] = {info.code: info for info in CATALOGUE}


def source_info(code: str) -> SourceInfo:
    found = SOURCES.get(code.strip())
    if found is None:
        raise ValidationError("there is no such source in the library")
    return found


@dataclass(frozen=True, slots=True)
class Item:
    """One row of a dataset in a normal form. `body` is the dataset's own fields."""

    key: str
    title: str = ""
    body: Mapping[str, Any] = field(default_factory=dict[str, Any])
    text: str = ""
    """Policy text, for policy search and the rule assistant. Empty for lists."""
    hcpcs: tuple[str, ...] = ()
    payer: str = ""
    jurisdiction: str = ""
    effective_from: date | None = None
    effective_to: date | None = None

    def fingerprint(self) -> str:
        return fingerprint(self)


def fingerprint(item: Item) -> str:
    """A checksum of everything an item says: two items with one fingerprint are the same."""
    payload = {
        "title": item.title,
        "body": item.body,
        "text": item.text,
        "hcpcs": list(item.hcpcs),
        "payer": item.payer,
        "jurisdiction": item.jurisdiction,
        "from": item.effective_from.isoformat() if item.effective_from else "",
        "to": item.effective_to.isoformat() if item.effective_to else "",
    }
    text = json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def clean_codes(values: Sequence[str]) -> tuple[str, ...]:
    """HCPCS codes in capitals, each once, in order; anything not shaped like one dropped."""
    found: list[str] = []
    for value in values:
        code = value.strip().upper()
        if _HCPCS.match(code) and code not in found:
            found.append(code)
    return tuple(found)


def clean_item(item: Item) -> Item:
    key = " ".join(item.key.split())[:200]
    if not key:
        raise ValidationError("every row needs its key")
    return replace(
        item,
        key=key,
        title=" ".join(item.title.split())[:1000],
        text=item.text.strip()[:MAX_TEXT],
        hcpcs=clean_codes(item.hcpcs),
        payer=item.payer.strip().lower()[:100],
        jurisdiction=" ".join(item.jurisdiction.split())[:1000],
    )


def clean_items(items: Sequence[Item]) -> tuple[Item, ...]:
    """Each key once (the last row for a key wins, as a file's later row corrects an
    earlier one), at most `MAX_ITEMS`."""
    if len(items) > MAX_ITEMS:
        raise ValidationError(
            f"the file has more than {MAX_ITEMS} rows; filter it to what is needed first"
        )
    kept: dict[str, Item] = {}
    for item in items:
        cleaned = clean_item(item)
        kept[cleaned.key] = cleaned
    return tuple(kept.values())


def items_checksum(items: Sequence[Item]) -> str:
    """The checksum of a whole release, by its items' keys and fingerprints."""
    digest = hashlib.sha256()
    for key, mark in sorted((i.key, i.fingerprint()) for i in items):
        digest.update(f"{key}\x1f{mark}\n".encode())
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class Diff:
    added: tuple[str, ...]
    removed: tuple[str, ...]
    changed: tuple[str, ...]
    added_count: int
    removed_count: int
    changed_count: int

    @property
    def empty(self) -> bool:
        return not (self.added_count or self.removed_count or self.changed_count)


def diff(previous: Mapping[str, str], current: Mapping[str, str]) -> Diff:
    """Compare two releases by key -> fingerprint. Keys are listed sorted, capped."""
    added = sorted(set(current) - set(previous))
    removed = sorted(set(previous) - set(current))
    changed = sorted(k for k in set(current) & set(previous) if current[k] != previous[k])
    return Diff(
        added=tuple(added[:MAX_LISTED_KEYS]),
        removed=tuple(removed[:MAX_LISTED_KEYS]),
        changed=tuple(changed[:MAX_LISTED_KEYS]),
        added_count=len(added),
        removed_count=len(removed),
        changed_count=len(changed),
    )


@dataclass(frozen=True, slots=True)
class Release:
    id: UUID
    source_code: str
    version: str
    retrieved_at: datetime
    sha256: str
    state: ReleaseState
    recorded_by: str
    effective_from: date | None = None
    effective_to: date | None = None
    file_name: str = ""
    snapshot_key: str = ""
    licence_note: str = ""
    item_count: int = 0
    previous_id: UUID | None = None
    approved_by: str = ""
    """Who approved it. Never the loader that read it, nor `job:` for a library release."""
    approved_at: datetime | None = None
    published_by: str = ""
    published_at: datetime | None = None
    decided_note: str = ""
    note: str = ""


@dataclass(frozen=True, slots=True)
class RuleHit:
    """A rule set that names a changed code or policy."""

    rule_set_id: UUID
    name: str
    kind: str
    why: str


@dataclass(frozen=True, slots=True)
class Touch:
    """Something of an organization a change touches: its id or key, name and why."""

    ref: str
    name: str
    why: str


@dataclass(frozen=True, slots=True)
class OrgImpact:
    """What one organization has that a change touches. Ids and counts only."""

    tenant_id: UUID
    rules: tuple[RuleHit, ...] = ()
    open_orders: int = 0
    order_ids: tuple[UUID, ...] = ()
    """Up to 20 of the open orders, to open from the staff screen."""
    order_types: tuple[Touch, ...] = ()
    """Order types whose default lines name a changed code."""
    checks: tuple[Touch, ...] = ()
    """Checks of the organization's catalog that read a changed list or policy."""
    workflows: tuple[Touch, ...] = ()
    """Workflows whose steps name a changed code or policy."""
    error: str = ""
    """Set when this organization's records could not be read."""


@dataclass(frozen=True, slots=True)
class Impact:
    assessed_at: datetime
    codes: tuple[str, ...]
    policies: tuple[str, ...]
    organizations: tuple[OrgImpact, ...]

    @property
    def rules(self) -> int:
        return sum(len(o.rules) for o in self.organizations)

    @property
    def open_orders(self) -> int:
        return sum(o.open_orders for o in self.organizations)

    @property
    def order_types(self) -> int:
        return sum(len(o.order_types) for o in self.organizations)

    @property
    def checks(self) -> int:
        return sum(len(o.checks) for o in self.organizations)

    @property
    def workflows(self) -> int:
        return sum(len(o.workflows) for o in self.organizations)


@dataclass(frozen=True, slots=True)
class Change:
    id: UUID
    source_code: str
    release_id: UUID
    kind: ChangeKind
    diff: Diff
    state: ChangeState
    created_at: datetime
    created_by: str
    previous_release_id: UUID | None = None
    impact: Impact | None = None
    decided_by: str = ""
    decided_at: datetime | None = None
    note: str = ""


def clean_note(value: str) -> str:
    text = " ".join(value.split())
    if len(text) > MAX_NOTE:
        raise ValidationError(f"a note can be at most {MAX_NOTE} characters")
    return text


def clean_version(value: str) -> str:
    text = " ".join(value.split())[:100]
    if not text:
        raise ValidationError("name the release's version (such as the file's date)")
    return text


def check_code(code: str) -> str:
    if not _CODE.match(code):
        raise ValidationError("that is not a source code")
    return code


def check_url(url: str) -> str:
    text = url.strip()
    if text and not text.startswith("https://"):
        raise ValidationError("a source's address must start with https://")
    if len(text) > 2000:
        raise ValidationError("that address is too long")
    return text


# ---- the release's life ---------------------------------------------------------------


def approve(release: Release, *, by: str, at: datetime, note: str) -> Release:
    if release.state != "pending":
        raise ConflictError("only a release waiting for approval can be approved")
    return replace(
        release, state="approved", approved_by=by, approved_at=at, decided_note=clean_note(note)
    )


def reject(release: Release, *, by: str, at: datetime, note: str) -> Release:
    if release.state not in ("pending", "approved"):
        raise ConflictError("only a release not yet published can be rejected")
    if not note.strip():
        raise ValidationError("say why the release is rejected")
    return replace(
        release, state="rejected", approved_by=by, approved_at=at, decided_note=clean_note(note)
    )


def publish(release: Release, *, by: str, at: datetime, effective_from: date | None) -> Release:
    """An approved release goes into use. A person approved it first: staff approve before
    publish, never the loader that read it."""
    if release.state != "approved":
        raise ConflictError("a release is approved before it is published")
    return replace(
        release,
        state="published",
        published_by=by,
        published_at=at,
        effective_from=effective_from or release.effective_from,
    )


def supersede(release: Release) -> Release:
    if release.state != "published":
        raise ConflictError("only the published release is superseded")
    return replace(release, state="superseded")


def roll_back(current: Release, previous: Release | None) -> tuple[Release, Release]:
    """The published release is rolled back and the one it replaced is published again."""
    if current.state != "published":
        raise ConflictError("only the published release can be rolled back")
    if previous is None or previous.state != "superseded":
        raise ConflictError("there is no earlier release to go back to")
    if previous.source_code != current.source_code:
        raise ConflictError("the earlier release is of another source")
    return replace(current, state="rolled_back"), replace(previous, state="published")


def affected_keys(change: Diff) -> tuple[str, ...]:
    return tuple(dict.fromkeys((*change.added, *change.removed, *change.changed)))


def codes_and_policies(
    items: Sequence[Item], keys: Sequence[str]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The HCPCS codes and the policy ids (item keys) a change touches, for its impact."""
    wanted = set(keys)
    codes: list[str] = []
    for item in items:
        if item.key in wanted:
            codes.extend(item.hcpcs)
            if _HCPCS.match(item.key):
                codes.append(item.key)
    return clean_codes(codes), tuple(sorted(wanted))
