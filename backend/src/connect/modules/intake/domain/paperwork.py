"""The documents a patient signs on the secure link, and the record of each signature.

The wording of each document is a client template (see `templates.py`). What the patient
signs is the wording filled in at that moment. Its version is a hash of that exact text,
so the record proves what was shown. A signed document is never changed: a new wording
asks for a new signature only on a new order.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from connect.modules.intake.domain.images import drawn_signature
from connect.modules.intake.domain.templates import KIND_LABEL, PAPER_KINDS, PaperKind, render
from connect.platform.common.errors import ValidationError

PAPER_TITLE: dict[PaperKind, str] = {kind: KIND_LABEL[kind] for kind in PAPER_KINDS}
MAX_NAME = 120


def version_hash(text: str) -> str:
    """The version of a document: SHA-256 of the exact text shown, in hex. Line endings
    are made the same first, so the same words always give the same version."""
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def paper_text(kind: PaperKind, template: str, *, practice: str, callback_phone: str) -> str:
    """The document's words as the patient sees them."""
    return render(kind, template, {"client_name": practice, "client_phone": callback_phone})


def typed_name(text: str) -> str:
    """The full name the patient typed to sign, tidied. It needs at least two letters."""
    name = " ".join(text.split())
    if sum(1 for character in name if character.isalpha()) < 2:
        raise ValidationError("type your full name to sign")
    if len(name) > MAX_NAME:
        raise ValidationError(f"keep your name under {MAX_NAME} characters")
    return name


@dataclass(frozen=True, slots=True)
class Signature:
    """One document a patient signed. Everything but the document, its version and the time
    is sealed when stored."""

    id: UUID
    tenant_id: UUID
    case_id: UUID
    document: PaperKind
    version_hash: str
    template_version: int
    """The client's wording version, 0 for the built-in."""
    signed_at: datetime
    text: str
    """The exact words shown."""
    name: str
    """The full name the patient typed."""
    drawing: bytes = b""
    """The drawn signature as a PNG, or empty when the patient only typed."""
    ip: str = ""
    user_agent: str = ""


def new_signature(
    *,
    id: UUID,
    tenant_id: UUID,
    case_id: UUID,
    document: PaperKind,
    text: str,
    template_version: int,
    shown_version: str,
    name: str,
    drawing: bytes,
    ip: str,
    user_agent: str,
    at: datetime,
) -> Signature:
    """A signature, checked. The version the page showed must be the version of the text
    now: if the wording changed while the page was open, the patient reads it again."""
    version = version_hash(text)
    if shown_version != version:
        raise ValidationError("the wording of this document changed; please read it again")
    return Signature(
        id=id,
        tenant_id=tenant_id,
        case_id=case_id,
        document=document,
        version_hash=version,
        template_version=template_version,
        signed_at=at,
        text=text,
        name=typed_name(name),
        drawing=drawn_signature(drawing),
        ip=ip.strip()[:64],
        user_agent=user_agent.strip()[:400],
    )
