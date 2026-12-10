"""The product master (t_0107): product families on top of inventory items and HCPCS codes,
how products and codes relate, and the documents each needs.

A family groups the items and codes that are billed and documented alike (CPAP devices, CPAP
supplies, oxygen concentrators). It names its HCPCS codes and the documents an order of it
needs. An item belongs to at most one family and may need documents of its own beyond its
family's. A relationship joins two products, codes or families: an accessory of, replaces,
a resupply of, bundled with, requires.

The starter families and relationships are a draft from Connect Answer, each marked "needs
your review": a DME billing expert at the organization confirms them. Nothing here is a
patient's: it is the organization's catalogue.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

RefKind = Literal["item", "hcpcs", "family"]
REF_KINDS: tuple[RefKind, ...] = get_args(RefKind)
RelationKind = Literal["accessory_of", "replaces", "resupply_of", "bundled_with", "requires"]
RELATION_KINDS: tuple[RelationKind, ...] = get_args(RelationKind)
RELATION_LABEL: dict[str, str] = {
    "accessory_of": "Accessory of",
    "replaces": "Replaces",
    "resupply_of": "Resupply of",
    "bundled_with": "Bundled with",
    "requires": "Requires",
}
MAX_CODES = 100
MAX_DOCUMENTS = 30
MAX_DOCUMENT = 120
_FAMILY_CODE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{0,39}$")
_HCPCS = re.compile(r"^[A-Z][0-9]{4}$")


@dataclass(frozen=True, slots=True)
class ProductFamily:
    id: UUID
    tenant_id: UUID
    code: str
    name: str
    created_at: datetime
    updated_at: datetime
    hcpcs: tuple[str, ...] = ()
    required_documents: tuple[str, ...] = ()
    needs_review: bool = False
    """A starter row from Connect Answer that nobody at the organization has confirmed."""
    active: bool = True
    note: str = ""
    created_by: UUID | None = None
    updated_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class FamilyMember:
    tenant_id: UUID
    item_id: UUID
    family_id: UUID
    updated_at: datetime
    required_documents: tuple[str, ...] = ()
    updated_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class ProductRef:
    kind: RefKind
    ref: str


@dataclass(frozen=True, slots=True)
class Relationship:
    id: UUID
    tenant_id: UUID
    source: ProductRef
    kind: RelationKind
    target: ProductRef
    created_at: datetime
    note: str = ""
    needs_review: bool = False
    created_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class FamilyDraft:
    code: str
    name: str
    hcpcs: Sequence[str] = ()
    required_documents: Sequence[str] = ()
    active: bool = True
    note: str = ""


def clean_family_code(value: str) -> str:
    code = "".join(value.split()).upper()
    if not _FAMILY_CODE.match(code):
        raise ValidationError("give the family a code of up to 40 letters, digits, - or _")
    return code


def clean_hcpcs(value: str) -> str:
    code = value.strip().upper()
    if not _HCPCS.match(code):
        raise ValidationError(f"{value.strip()[:10]} is not a HCPCS code (such as E0601)")
    return code


def clean_hcpcs_list(values: Sequence[str]) -> tuple[str, ...]:
    kept = tuple(dict.fromkeys(clean_hcpcs(v) for v in values if v.strip()))
    if len(kept) > MAX_CODES:
        raise ValidationError(f"a family has at most {MAX_CODES} codes")
    return kept


def clean_documents(values: Sequence[str]) -> tuple[str, ...]:
    kept: list[str] = []
    for value in values:
        text = " ".join(value.split())
        if not text:
            continue
        if len(text) > MAX_DOCUMENT:
            raise ValidationError(f"keep each document name under {MAX_DOCUMENT} characters")
        if text.casefold() not in {k.casefold() for k in kept}:
            kept.append(text)
    if len(kept) > MAX_DOCUMENTS:
        raise ValidationError(f"at most {MAX_DOCUMENTS} required documents")
    return tuple(kept)


def clean_family(draft: FamilyDraft) -> FamilyDraft:
    name = " ".join(draft.name.split())[:120]
    if not name:
        raise ValidationError("give the family a name")
    return FamilyDraft(
        code=clean_family_code(draft.code),
        name=name,
        hcpcs=clean_hcpcs_list(draft.hcpcs),
        required_documents=clean_documents(draft.required_documents),
        active=draft.active,
        note=" ".join(draft.note.split())[:1000],
    )


def ref_kind(value: str) -> RefKind:
    if value not in REF_KINDS:
        raise ValidationError("a product is an item, a HCPCS code or a family")
    return value  # type: ignore[return-value]


def relation_kind(value: str) -> RelationKind:
    if value not in RELATION_KINDS:
        raise ValidationError("that is not a kind of relationship")
    return value  # type: ignore[return-value]


def documents_for(family: ProductFamily | None, member: FamilyMember | None) -> tuple[str, ...]:
    """What an order of an item needs: its family's documents, then its own."""
    return clean_documents(
        [
            *(family.required_documents if family else ()),
            *(member.required_documents if member else ()),
        ]
    )


@dataclass(frozen=True, slots=True)
class StarterFamily:
    code: str
    name: str
    hcpcs: tuple[str, ...]
    documents: tuple[str, ...]


STARTER_FAMILIES: tuple[StarterFamily, ...] = (
    StarterFamily(
        "CPAP",
        "CPAP and bi-level devices",
        ("E0601", "E0470", "E0471"),
        ("Written order", "Face-to-face visit note", "Sleep study"),
    ),
    StarterFamily(
        "CPAP_SUPPLIES",
        "CPAP masks and supplies",
        ("A7030", "A7031", "A7032", "A7033", "A7034", "A7035", "A7037", "A7038", "A7039"),
        ("Written order", "Proof of continued use"),
    ),
    StarterFamily(
        "OXYGEN",
        "Oxygen equipment",
        ("E1390", "E0431", "E0439"),
        ("Written order", "Face-to-face visit note", "Qualifying oxygen test"),
    ),
    StarterFamily(
        "HOSPITAL_BED",
        "Hospital beds",
        ("E0260", "E0261"),
        ("Written order", "Face-to-face visit note"),
    ),
)
"""A starter draft, each family marked "needs your review". Needs DME billing review."""

STARTER_RELATIONSHIPS: tuple[tuple[ProductRef, RelationKind, ProductRef], ...] = (
    (ProductRef("family", "CPAP_SUPPLIES"), "resupply_of", ProductRef("family", "CPAP")),
    (ProductRef("hcpcs", "E0562"), "accessory_of", ProductRef("hcpcs", "E0601")),
)
"""Starter relationships, each marked "needs your review"."""
