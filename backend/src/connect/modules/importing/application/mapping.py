"""3-tier semantic column mapping: multilingual alias dict -> saved profile -> selective AI."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from connect.modules.importing.application.ports import SemanticMapperPort
from connect.modules.importing.domain.analyzer import ParsedTable, profile_columns
from connect.modules.importing.domain.matching import (
    header_signature,
    jaccard_similarity,
    normalize_header_token,
)
from connect.modules.importing.domain.models import (
    ColumnMappingEntry,
    CustomFieldProposal,
    FieldDefinition,
    MappingProfile,
)
from connect.modules.importing.domain.security import sanitize_field_key

# Multilingual deterministic alias map covering EN/ES/FR/DE common CRM/lead headers (FR 14).
_MULTILINGUAL_ALIASES: dict[str, tuple[str, ...]] = {
    "email": (
        "email",
        "e mail",
        "email address",
        "work email",
        "mail",
        "emails",
        "correo",
        "correo electronico",
        "courriel",
        "adresse email",
        "e mail adresse",
    ),
    "first_name": (
        "first name",
        "firstname",
        "first",
        "given name",
        "forename",
        "fname",
        "nombre",
        "primer nombre",
        "prenom",
        "vorname",
    ),
    "last_name": (
        "last name",
        "lastname",
        "last",
        "surname",
        "family name",
        "lname",
        "apellido",
        "nom",
        "nom de famille",
        "nachname",
    ),
    "full_name": (
        "name",
        "full name",
        "contact",
        "contact name",
        "person",
        "fn",
        "nombre completo",
        "nom complet",
    ),
    "company": (
        "company",
        "company name",
        "organization",
        "organisation",
        "business",
        "account",
        "account name",
        "practice",
        "employer",
        "org",
        "empresa",
        "organizacion",
        "entreprise",
        "societe",
        "firma",
        "unternehmen",
    ),
    "title": (
        "title",
        "job title",
        "position",
        "role",
        "job",
        "designation",
        "cargo",
        "puesto",
        "poste",
        "fonction",
    ),
    "phone": (
        "phone",
        "phone number",
        "telephone",
        "tel",
        "mobile",
        "cell",
        "work phone",
        "telefono",
        "celular",
        "numero de telephone",
        "telefon",
        "handy",
    ),
    "website": (
        "website",
        "web site",
        "url",
        "web",
        "domain",
        "site",
        "homepage",
        "sitio web",
        "site web",
        "webseite",
    ),
    "city": ("city", "town", "location", "locality", "ciudad", "ville", "stadt"),
    "industry": ("industry", "sector", "vertical", "specialty", "speciality", "category"),
    "notes": ("notes", "note", "comments", "comment", "description", "notas", "remarques"),
    "how_sure": ("how sure", "certainty", "confidence", "verified", "verification"),
    "file_status": ("file status", "ready", "status", "send status"),
    "audience": ("group", "audience", "segment", "list"),
    "backup": ("backup", "backup contact", "alternate"),
    "external_id": ("external id", "ext id", "crm id", "lead id", "record id", "source id"),
}


@dataclass(frozen=True, slots=True)
class MappingResolution:
    entries: tuple[ColumnMappingEntry, ...]
    proposed_custom_fields: tuple[CustomFieldProposal, ...]
    matched_profile_id: UUID | None
    header_sig: str


def _build_alias_lookup(fields: Sequence[FieldDefinition]) -> dict[str, str]:
    lookup: dict[str, str] = {}
    for canonical, aliases in _MULTILINGUAL_ALIASES.items():
        for alias in aliases:
            lookup[normalize_header_token(alias)] = canonical
    for field in fields:
        lookup[normalize_header_token(field.key)] = field.key
        lookup[normalize_header_token(field.label)] = field.key
        for alias in field.aliases:
            lookup[normalize_header_token(alias)] = field.key
    return lookup


def _select_best_profile(
    headers: Sequence[str],
    profiles: Sequence[MappingProfile],
    *,
    source_name: str,
) -> MappingProfile | None:
    sig = header_signature(headers)
    exact = [p for p in profiles if p.header_signature == sig]
    if exact:
        named = [p for p in exact if source_name and p.name.lower() == source_name.lower()]
        return named[0] if named else max(exact, key=lambda p: p.usage_count)

    best: MappingProfile | None = None
    best_score = 0.0
    for profile in profiles:
        score = jaccard_similarity(headers, profile.headers)
        if source_name and profile.name.lower() == source_name.lower():
            score += 0.1
        if score >= 0.80 and score > best_score:
            best_score = score
            best = profile
    return best


def _profile_mapping_by_header(profile: MappingProfile) -> dict[str, str]:
    raw_map = profile.mapping
    resolved: dict[str, str] = {}
    for key, val in raw_map.items():
        if isinstance(val, str) and val:
            resolved[normalize_header_token(str(key))] = val
    return resolved


async def resolve_3_tier_mapping(
    *,
    entity_type: str,
    table: ParsedTable,
    available_fields: Sequence[FieldDefinition],
    saved_profiles: Sequence[MappingProfile],
    source_name: str = "",
    semantic_mapper: SemanticMapperPort | None = None,
    auto_propose_custom_fields: bool = True,
) -> MappingResolution:
    """Resolve column mappings deterministically first, then selectively with AI."""
    profiles = profile_columns(table)
    sig = header_signature(table.headers)
    alias_lookup = _build_alias_lookup(available_fields)
    allowed_keys = {f.key for f in available_fields}
    matched_profile = _select_best_profile(table.headers, saved_profiles, source_name=source_name)
    profile_map = _profile_mapping_by_header(matched_profile) if matched_profile else {}

    entries: list[ColumnMappingEntry | None] = [None] * len(profiles)
    used_targets: set[str] = set()
    repeatable = {"notes", "backup"}

    # Tier 1 + Tier 2: Profile memory and deterministic multilingual alias lookup.
    for col in profiles:
        norm_hdr = normalize_header_token(col.header)
        if norm_hdr in profile_map:
            target = profile_map[norm_hdr]
            if target in allowed_keys and (target not in used_targets or target in repeatable):
                entries[col.index] = ColumnMappingEntry(
                    column_index=col.index,
                    source_header=col.header,
                    target_field=target,
                    confidence=0.98,
                    method="profile",
                    reason="matched confirmed mapping profile",
                )
                used_targets.add(target)
                continue

        if norm_hdr in alias_lookup:
            target = alias_lookup[norm_hdr]
            if target in allowed_keys and (target not in used_targets or target in repeatable):
                method = "exact" if norm_hdr == normalize_header_token(target) else "alias"
                entries[col.index] = ColumnMappingEntry(
                    column_index=col.index,
                    source_header=col.header,
                    target_field=target,
                    confidence=1.0 if method == "exact" else 0.93,
                    method=method,
                    reason="matched header name",
                )
                used_targets.add(target)

    # Value-based email/phone fallback when headers are missing or generic (e.g. Column 1).
    if "email" in allowed_keys and "email" not in used_targets:
        for col in profiles:
            if entries[col.index] is None and col.inferred_type == "email" and col.non_empty_count:
                entries[col.index] = ColumnMappingEntry(
                    column_index=col.index,
                    source_header=col.header,
                    target_field="email",
                    confidence=0.90,
                    method="alias",
                    reason="detected email values in column",
                )
                used_targets.add("email")
                break

    # Tier 3: Selective AI semantic mapper only for remaining unresolved columns.
    unresolved = [col for col in profiles if entries[col.index] is None]
    if unresolved and semantic_mapper is not None:
        remaining_fields = [
            f for f in available_fields if f.key not in used_targets or f.key in repeatable
        ]
        ai_suggestions = await semantic_mapper.map_columns(
            entity_type=entity_type,
            profiles=unresolved,
            available_fields=remaining_fields,
        )
        by_idx = {item.column_index: item for item in ai_suggestions}
        for col in unresolved:
            suggestion = by_idx.get(col.index)
            if suggestion is None:
                continue
            target = suggestion.target_field
            if target in allowed_keys and (target not in used_targets or target in repeatable):
                entries[col.index] = suggestion
                used_targets.add(target)
            elif suggestion.proposed_custom_field is not None:
                entries[col.index] = suggestion

    # Meaningful unmapped columns become proposed tenant custom fields (FR 4).
    proposals: list[CustomFieldProposal] = []
    seen_custom_keys: set[str] = {k.removeprefix("custom.") for k in allowed_keys}
    final_entries: list[ColumnMappingEntry] = []

    for col in profiles:
        existing = entries[col.index]
        if existing is not None:
            if existing.proposed_custom_field is not None:
                proposals.append(existing.proposed_custom_field)
            final_entries.append(existing)
            continue

        if auto_propose_custom_fields and col.non_empty_count > 0 and not table.made_up_headers:
            base_slug = sanitize_field_key(col.header)
            slug = base_slug
            suffix = 2
            while slug in seen_custom_keys:
                slug = f"{base_slug[:58]}_{suffix}"
                suffix += 1
            seen_custom_keys.add(slug)
            proposal = CustomFieldProposal(
                field_key=slug,
                display_label=col.header[:80],
                data_type=col.inferred_type,
                source_header=col.header,
                sample_values=col.samples,
                approved=True,
            )
            proposals.append(proposal)
            final_entries.append(
                ColumnMappingEntry(
                    column_index=col.index,
                    source_header=col.header,
                    target_field=f"custom.{slug}",
                    confidence=0.80,
                    method="custom",
                    reason="proposed new tenant custom field",
                    proposed_custom_field=proposal,
                )
            )
        else:
            final_entries.append(
                ColumnMappingEntry(
                    column_index=col.index,
                    source_header=col.header,
                    target_field="",
                    confidence=0.0,
                    method="ignored",
                    reason="unmapped column",
                )
            )

    return MappingResolution(
        entries=tuple(final_entries),
        proposed_custom_fields=tuple(proposals),
        matched_profile_id=matched_profile.id if matched_profile else None,
        header_sig=sig,
    )
