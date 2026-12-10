"""Living lists: every upload is a batch, and a revised file is compared with what Sam
already has before anything changes.

The comparison puts each row in one group:

- new: a person Sam does not have yet;
- changed: details that differ (an empty cell never erases a detail);
- now eligible: a person held in a campaign whose reason the file now fixes (the
  certainty went up, the notes no longer say to check first, the row is now ready);
- conflict: the same person with a different job title or organization, or a new address
  for someone Sam is already emailing (that one cannot be applied: Sam keeps writing to
  the address it started with);
- stays stopped: unsubscribed, bounced, replied or do not contact, or at an organization
  or domain marked do not contact. Never revived;
- not in this file: people the last file from the same source had. Never deleted.

Applying never restarts a sequence, never changes a lead's status, never deletes, and
never adds a second lead for one address, so nobody gets a first email twice.

Saved column mappings ("mapping profiles") are kept per source: its name, and a signature
of its header row. The next file from that source uses the saved mapping; a file whose
columns changed is flagged for review.

Pure: no database, no web framework.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.modules.outreach.domain.eligibility import Candidate, first_failure
from connect.modules.outreach.domain.intake import FIELDS, Table, guess_mapping
from connect.modules.outreach.domain.lead import Lead
from connect.modules.outreach.domain.materials import Columns, Person, find_columns
from connect.modules.outreach.domain.orgs import (
    OrgKey,
    moved_reason,
    name_key,
    notes_say_moved,
    org_key,
    person_key,
)
from connect.platform.common.errors import ValidationError

BatchOrigin = Literal["leads", "campaigns", "imports"]
BatchState = Literal["preview", "applied"]
DiffKind = Literal["new", "changed", "now_eligible", "conflict", "stopped", "missing", "unchanged"]

DIFF_KINDS: tuple[DiffKind, ...] = (
    "new",
    "changed",
    "now_eligible",
    "conflict",
    "stopped",
    "missing",
    "unchanged",
)
DIFF_NAMES: dict[str, str] = {
    "new": "New people",
    "changed": "Changed details",
    "now_eligible": "Now ready to email",
    "conflict": "Needs your decision",
    "stopped": "Stays stopped",
    "missing": "Not in this file",
    "unchanged": "No change",
}
# Groups that can be applied. The others are shown so nothing happens silently.
APPLICABLE: frozenset[str] = frozenset({"new", "changed", "now_eligible", "conflict"})

# What a column can hold in an import: a lead detail, or what the file says about the
# row (how sure the address is, whether it is ready, its group, a backup contact).
IMPORT_FIELDS: tuple[str, ...] = (*FIELDS, "how_sure", "file_status", "audience", "backup")
# Fields a column may repeat in: several notes columns are joined.
_REPEATABLE = frozenset({"notes", "backup"})

# Lead details compared and kept, in the order shown.
DETAILS: tuple[str, ...] = (
    "first_name",
    "last_name",
    "company",
    "title",
    "phone",
    "website",
    "city",
    "industry",
    "notes",
    "certainty",
)
DETAIL_NAMES: dict[str, str] = {
    "email": "Email",
    "first_name": "First name",
    "last_name": "Last name",
    "company": "Organization",
    "title": "Job title",
    "phone": "Phone",
    "website": "Website",
    "city": "City",
    "industry": "Industry",
    "notes": "Notes",
    "certainty": "How sure",
}
# The lead fields an import may change. Never the status.
IMPORTED_DETAILS: frozenset[str] = frozenset({"email", *DETAILS, "moved"})
# A held reason a file can fix.
ROW_RULES: frozenset[str] = frozenset(
    {"has_email", "valid_email", "certainty", "file_ready", "notes"}
)


@dataclass(frozen=True, slots=True)
class Change:
    field: str
    before: str
    after: str


@dataclass(frozen=True, slots=True)
class DiffItem:
    """One row of the comparison, or one person missing from the file."""

    key: str
    kind: DiffKind
    email: str
    name: str
    # The organization shown: Sam's for an existing person, the file's for a new one.
    org: str
    # Why it is in this group, in plain words.
    reason: str
    can_apply: bool
    lead_id: UUID | None = None
    # The file's line number, 0 for someone missing from the file.
    row: int = 0
    changes: tuple[Change, ...] = ()
    # Why the person may have moved, or "".
    moved: str = ""
    # The row as read: what a new lead is made from, and the sources kept.
    values: dict[str, str] = field(default_factory=lambda: {})
    # Held enrolments the file's values release (for "now eligible").
    release: tuple[UUID, ...] = ()
    applied: bool = False


@dataclass(frozen=True, slots=True)
class ImportBatch:
    id: UUID
    tenant_id: UUID
    origin: BatchOrigin
    filename: str
    state: BatchState
    created_at: datetime
    created_by: UUID | None
    counts: dict[str, int]
    source_name: str = ""
    signature: str = ""
    profile_id: UUID | None = None
    campaign_id: UUID | None = None
    headers: tuple[str, ...] = ()
    mapping: tuple[str, ...] = ()
    # Why the mapping needs a look (the columns changed since the last file), or "".
    structure_note: str = ""
    diff: tuple[DiffItem, ...] = ()
    applied_by: UUID | None = None
    applied_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class FieldSource:
    """Where one detail of a lead came from: the file's value, the value Sam kept, and
    how sure the file was of the address."""

    lead_id: UUID
    batch_id: UUID
    field: str
    source_value: str
    normalised_value: str
    certainty: str = ""


@dataclass(frozen=True, slots=True)
class MappingProfile:
    id: UUID
    tenant_id: UUID
    name: str
    signature: str
    headers: tuple[str, ...]
    mapping: tuple[str, ...]
    created_at: datetime
    updated_at: datetime
    approved_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class Held:
    """One campaign holding a person, and the lowest certainty it accepts."""

    enrolment_id: UUID
    rule: str
    minimum: str


@dataclass(frozen=True, slots=True)
class Current:
    """What Sam has for a person already: the lead, its organization, and whether it is
    being emailed."""

    lead: Lead
    org_name: str = ""
    # Sam has sent this person a real email (any sequence).
    emailed: bool = False
    # The campaign this person is active in, or "".
    active_in: str = ""
    held: tuple[Held, ...] = ()
    # Why the person's organization or domain may not be contacted, or "".
    blocked: str = ""


# Column mapping and profiles


def _header_key(header: str) -> str:
    return " ".join(header.replace("_", " ").replace("-", " ").strip().lower().split())


def header_signature(headers: tuple[str, ...]) -> str:
    """A short fingerprint of a file's header row: same columns in the same order, same
    signature."""
    joined = "|".join(_header_key(header) for header in headers)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


def guess_import_mapping(table: Table) -> list[str]:
    """Sam's first reading of each column, including how sure, ready, group and backup
    columns."""
    columns = find_columns(table)
    mapping = list(guess_mapping(table.headers, table.rows))
    for index in range(len(mapping)):
        if mapping[index] in ("notes",):
            mapping[index] = ""
    roles = (
        ("how_sure", columns.certainty),
        ("file_status", columns.status),
        ("audience", columns.audience),
        ("company", columns.company),
        ("email", columns.email),
    )
    for name, index in roles:
        if index >= 0:
            mapping = ["" if item == name else item for item in mapping]
            mapping[index] = name
    for index in columns.notes:
        mapping[index] = "notes"
    for index in columns.backups:
        mapping[index] = "backup"
    return mapping


def clean_import_mapping(mapping: list[str], width: int) -> list[str]:
    if len(mapping) != width:
        raise ValidationError("choose what each column holds")
    chosen = [name.strip() for name in mapping]
    used = [name for name in chosen if name]
    if any(name not in IMPORT_FIELDS for name in used):
        raise ValidationError("choose what each column holds from the list")
    single = [name for name in used if name not in _REPEATABLE]
    if len(single) != len(set(single)):
        raise ValidationError("each detail can come from one column only")
    if "email" not in used:
        raise ValidationError("choose the column that holds the email address")
    return chosen


def columns_from(mapping: list[str]) -> Columns:
    def one(name: str) -> int:
        return mapping.index(name) if name in mapping else -1

    return Columns(
        email=one("email"),
        first_name=one("first_name"),
        last_name=one("last_name"),
        full_name=one("full_name"),
        company=one("company"),
        title=one("title"),
        phone=one("phone"),
        website=one("website"),
        city=one("city"),
        industry=one("industry"),
        audience=one("audience"),
        certainty=one("how_sure"),
        status=one("file_status"),
        backups=tuple(index for index, name in enumerate(mapping) if name == "backup"),
        notes=tuple(index for index, name in enumerate(mapping) if name == "notes"),
    )


def mapping_for(table: Table, profile: MappingProfile | None) -> tuple[list[str], str]:
    """The mapping to use for a file, and a note when it needs review. A saved profile
    with the same columns is used as it is; when the columns changed, columns it knew keep
    their saved meaning, new ones are guessed, and the change is described."""
    guessed = guess_import_mapping(table)
    if profile is None:
        return guessed, ""
    if header_signature(table.headers) == profile.signature:
        return list(profile.mapping), ""
    saved = {
        _header_key(header): name
        for header, name in zip(profile.headers, profile.mapping, strict=False)
    }
    mapping: list[str] = []
    for index, header in enumerate(table.headers):
        key = _header_key(header)
        mapping.append(saved[key] if key in saved else guessed[index])
    seen: set[str] = set()
    for index, name in enumerate(mapping):
        if name and name not in _REPEATABLE:
            if name in seen:
                mapping[index] = ""
            seen.add(name)
    now = {_header_key(header) for header in table.headers}
    added = [header for header in table.headers if _header_key(header) not in saved]
    gone = [header for header in profile.headers if _header_key(header) not in now]
    parts: list[str] = []
    if added:
        parts.append("new columns " + ", ".join(f'"{item}"' for item in added[:5]))
    if gone:
        parts.append("missing columns " + ", ".join(f'"{item}"' for item in gone[:5]))
    if not parts:
        parts.append("the columns are in a different order")
    note = (
        f'The columns changed since the last file from "{profile.name}" ('
        + "; ".join(parts)
        + "). Check what each column holds before applying."
    )
    return mapping, note


# The comparison


def _same(first: str, second: str) -> bool:
    return " ".join(first.split()).lower() == " ".join(second.split()).lower()


def person_values(person: Person) -> dict[str, str]:
    return {
        "email": person.email,
        "first_name": person.first_name,
        "last_name": person.last_name,
        "company": person.company,
        "title": person.title,
        "phone": person.phone,
        "website": person.website,
        "city": person.city,
        "industry": person.industry,
        "notes": person.notes,
        "how_sure": person.how_sure,
        "certainty": person.certainty,
        "file_status": person.file_status,
        "file_ready": "yes" if person.file_ready else "no",
        "audience": person.audience,
    }


def _name(first: str, last: str, email: str) -> str:
    return f"{first} {last}".strip() or email


_STOPPED = {
    "unsubscribed": "Unsubscribed. Sam never writes to them again.",
    "bounced": "Their address bounced. Sam never writes to it again.",
    "do_not_contact": "Marked do not contact. Being in a file does not change that.",
    "replied": "Already replied: a person is talking with them. Nothing is changed.",
}


@dataclass(frozen=True, slots=True)
class Comparison:
    items: tuple[DiffItem, ...]
    counts: dict[str, int]


def _same_org(current: Current, key: OrgKey) -> bool:
    lead = current.lead
    if key.domain and key.domain == lead.email.rpartition("@")[2].lower():
        return True
    if key.name_key and key.name_key == name_key(lead.company):
        return True
    return bool(key.name_key) and key.name_key == name_key(current.org_name)


def _org_conflict(current: Current, key: OrgKey, company: str) -> bool:
    """The file puts the person at a different organization than Sam has."""
    lead = current.lead
    if not company or not lead.company:
        return False
    return name_key(company) != name_key(lead.company) and not (
        key.domain and current.org_name and key.name_key == name_key(current.org_name)
    )


def compare(
    people: list[Person],
    *,
    by_email: dict[str, Current],
    by_name: dict[str, list[Current]],
    previous: list[Current],
    blocked: dict[str, str],
    mapped: frozenset[str],
) -> Comparison:
    """Put every row of a revised file in its group. `by_name` holds people Sam has, by
    `person_key`; `previous` the people the last file from this source had; `blocked`
    the do-not-contact reason by organization key (`OrgKey.key`) or `domain:` key."""
    counts: dict[str, int] = {name: 0 for name in (*DIFF_KINDS, "repeated", "invalid", "rows")}
    items: list[DiffItem] = []
    seen_emails: set[str] = set()
    matched: set[UUID] = set()
    # Where each person shows in this file, to spot one person at two organizations.
    places: dict[str, list[str]] = {}
    for person in people:
        who = person_key(person.first_name, person.last_name)
        company = person.company or org_key(person.email, "").name
        if who and company and company not in places.setdefault(who, []):
            places[who].append(company)
    for person in people:
        counts["rows"] += 1
        if not person.email:
            counts["invalid"] += 1
            continue
        email = person.email.lower()
        if email in seen_emails:
            counts["repeated"] += 1
            continue
        seen_emails.add(email)
        key = org_key(email, person.company)
        values = person_values(person)
        who = person_key(person.first_name, person.last_name)
        stop = blocked.get(key.key, "") or blocked.get(f"domain:{key.domain}", "")
        current = by_email.get(email)
        new_address = False
        if current is None and who:
            same = [item for item in by_name.get(who, []) if _same_org(item, key)]
            if same and same[0].lead.id not in matched:
                current, new_address = same[0], True
        elsewhere = places.get(who, []) if who else []
        if current is None:
            others = [
                item.org_name or item.lead.company
                for item in by_name.get(who, [])
                if not _same_org(item, key)
            ]
            moved = moved_reason(
                notes=person.notes,
                elsewhere=tuple([*others, key.name] if others else elsewhere),
            )
            if stop:
                kind: DiffKind = "stopped"
                reason, can = stop, False
            else:
                kind, reason, can = "new", "Not in Sam's list yet.", True
            counts[kind] += 1
            items.append(
                DiffItem(
                    key=f"row:{person.row}",
                    kind=kind,
                    email=email,
                    name=_name(person.first_name, person.last_name, email),
                    org=key.name,
                    reason=reason,
                    can_apply=can,
                    row=person.row,
                    moved=moved,
                    values=values,
                )
            )
            continue
        lead = current.lead
        matched.add(lead.id)
        name = _name(lead.first_name, lead.last_name, lead.email)
        shown_org = current.org_name or lead.company
        if lead.status != "active" or current.blocked or stop:
            reason = (
                _STOPPED.get(lead.status, "Stopped.")
                if lead.status != "active"
                else current.blocked or stop
            )
            counts["stopped"] += 1
            items.append(
                DiffItem(
                    key=f"row:{person.row}",
                    kind="stopped",
                    email=lead.email,
                    name=name,
                    org=shown_org,
                    reason=reason,
                    can_apply=False,
                    lead_id=lead.id,
                    row=person.row,
                    values=values,
                )
            )
            continue
        changes: list[Change] = []
        conflicts: list[str] = []
        can = True
        if new_address:
            if current.emailed or current.active_in:
                conflicts.append(
                    f"The file has a new address ({email}) for someone Sam is already "
                    f"emailing at {lead.email}. Sam keeps the address it started with; "
                    "check with the person before changing it."
                )
                can = False
            else:
                changes.append(Change("email", lead.email, email))
        for name_ in DETAILS:
            after = values[name_]
            before = getattr(lead, name_)
            if not after and not (name_ == "notes" and "notes" in mapped):
                continue
            if _same(before, after):
                continue
            changes.append(Change(name_, before, after))
            if name_ == "title" and before and after:
                conflicts.append(f'Job title is "{after}" in the file; Sam has "{before}".')
        org_moved = _org_conflict(current, key, person.company)
        if org_moved:
            conflicts.append(f'Listed at "{person.company}" in the file; Sam has "{shown_org}".')
        moved = moved_reason(
            notes=person.notes,
            elsewhere=(shown_org, person.company) if org_moved else tuple(elsewhere),
        )
        if not moved and notes_say_moved(person.notes):
            moved = "The notes say this person moved or left."
        release = _released(current, person, changes)
        if conflicts:
            kind = "conflict"
            reason = " ".join(conflicts)
        elif release:
            kind, reason = "now_eligible", "The file now answers why this person was held."
        elif changes:
            kind, reason = "changed", "Some details differ from Sam's."
        else:
            kind, reason, can = "unchanged", "Same as Sam's.", False
        counts[kind] += 1
        items.append(
            DiffItem(
                key=f"row:{person.row}",
                kind=kind,
                email=lead.email,
                name=name,
                org=shown_org,
                reason=reason,
                can_apply=can,
                lead_id=lead.id,
                row=person.row,
                changes=tuple(changes),
                moved=moved,
                values=values,
                release=release,
            )
        )
    for current in previous:
        lead = current.lead
        if lead.id in matched or lead.email in seen_emails:
            continue
        matched.add(lead.id)
        counts["missing"] += 1
        items.append(
            DiffItem(
                key=f"lead:{lead.id}",
                kind="missing",
                email=lead.email,
                name=_name(lead.first_name, lead.last_name, lead.email),
                org=current.org_name or lead.company,
                reason=(
                    "In the last file from this source but not in this one. Sam keeps them "
                    "as they are: nothing is deleted or stopped."
                ),
                can_apply=False,
                lead_id=lead.id,
            )
        )
    order = {kind: index for index, kind in enumerate(DIFF_KINDS)}
    items.sort(key=lambda item: (order[item.kind], item.row))
    return Comparison(items=tuple(items), counts=counts)


def _released(current: Current, person: Person, changes: list[Change]) -> tuple[UUID, ...]:
    """The held enrolments this row's values would release: held for a reason the file
    can fix, and passing those rules with the file's values."""
    if not current.held:
        return ()
    after = {change.field: change.after for change in changes}
    lead = current.lead
    found: list[UUID] = []
    for held in current.held:
        if held.rule not in ROW_RULES:
            continue
        candidate = Candidate(
            key=held.enrolment_id,
            email=after.get("email", lead.email),
            certainty=after.get("certainty", lead.certainty),
            notes=after.get("notes", lead.notes),
            file_ready=person.file_ready,
            file_status=person.file_status,
        )
        rule, _ = first_failure(candidate, held.minimum)
        if held.rule == "file_ready" and not person.file_ready:
            continue
        if rule not in ROW_RULES:
            found.append(held.enrolment_id)
    return tuple(found)


def applied_counts(items: tuple[DiffItem, ...]) -> dict[str, int]:
    found = dict.fromkeys(APPLICABLE, 0)
    for item in items:
        if item.applied:
            found[item.kind] = found.get(item.kind, 0) + 1
    return found


def choose(
    items: tuple[DiffItem, ...], *, groups: list[str], keys: list[str]
) -> tuple[DiffItem, ...]:
    """The items a person accepted: whole groups, and single rows. Items that cannot be
    applied are never chosen."""
    wanted_groups = {group for group in groups if group in APPLICABLE}
    wanted_keys = set(keys)
    return tuple(
        item
        for item in items
        if item.can_apply
        and not item.applied
        and item.kind in APPLICABLE
        and (item.kind in wanted_groups or item.key in wanted_keys)
    )


def mark_applied(items: tuple[DiffItem, ...], done: set[str]) -> tuple[DiffItem, ...]:
    return tuple(replace(item, applied=True) if item.key in done else item for item in items)


def sources_for(
    lead_id: UUID, batch_id: UUID, values: dict[str, str], kept: dict[str, str]
) -> list[FieldSource]:
    """One source row per detail the file gave a value for: what the file said, and what
    Sam kept."""
    certainty = values.get("certainty", "")
    found: list[FieldSource] = []
    for name in ("email", *DETAILS, "how_sure", "file_status"):
        raw = values.get(name, "")
        if not raw:
            continue
        found.append(
            FieldSource(
                lead_id=lead_id,
                batch_id=batch_id,
                field=name,
                source_value=raw[:2000],
                normalised_value=kept.get(name, raw)[:2000],
                certainty=certainty,
            )
        )
    return found
