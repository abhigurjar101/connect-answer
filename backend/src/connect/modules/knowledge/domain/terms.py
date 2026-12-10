"""Terms of use and licences of the library's sources.

Some publishers show terms before a download (the Medicare Coverage Database shows a licence
screen). Agreement screens are never bypassed: a named Connect Answer staff member accepts
the terms in the library, and the acceptance is recorded with who and when, before the source
is fetched. Withdrawing the acceptance stops the next fetch.

CPT codes and their descriptions are AMA copyright. They are licensed-only: without a recorded
CPT licence (`ama_cpt`), the CPT lines and fields of a CMS file are taken out before a release
is kept, so no CPT text is stored or shown. Whether a licence is held is a fact a person
records; nothing here decides it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from connect.modules.knowledge.domain.library import SOURCES, Item
from connect.platform.common.errors import ConflictError, ValidationError

TermsKind = Literal["terms", "licence"]

CPT_LICENCE = "ama_cpt"
"""The licence code under which a held AMA CPT licence is recorded."""

LICENCES: dict[str, str] = {CPT_LICENCE: "AMA CPT licence"}
"""Licences recorded beside the sources (not sources themselves)."""

_CPT_LINE = re.compile(r"^\s*(?:\d{5}|\d{4}[FTU])\b(?!\s*[-/]\s*\d)")
"""A line that starts with a CPT code (99213, 0001F) followed by its descriptor; ZIP-code
ranges and dates are left alone."""


@dataclass(frozen=True, slots=True)
class TermsAcceptance:
    id: UUID
    source_code: str
    kind: TermsKind
    accepted_by: UUID
    accepted_by_name: str
    accepted_at: datetime
    terms_note: str = ""
    withdrawn_by: UUID | None = None
    withdrawn_by_name: str = ""
    withdrawn_at: datetime | None = None
    withdrawn_note: str = ""

    @property
    def current(self) -> bool:
        return self.withdrawn_at is None


def terms_kind(code: str) -> TermsKind:
    """`licence` for a licence held (CPT), `terms` for a source whose terms are accepted."""
    if code in LICENCES:
        return "licence"
    info = SOURCES.get(code)
    if info is None:
        raise ValidationError("there is no such source or licence")
    if not info.terms_required:
        raise ValidationError("this source has no terms to accept")
    return "terms"


def accept(
    code: str,
    *,
    new_id: UUID,
    by: UUID,
    by_name: str,
    at: datetime,
    note: str,
    current: TermsAcceptance | None,
) -> TermsAcceptance:
    kind = terms_kind(code)
    name = " ".join(by_name.split())[:200]
    if not name:
        raise ValidationError("the acceptance names the person who accepts")
    if current is not None and current.current:
        raise ConflictError("these terms are already accepted; withdraw them first")
    text = " ".join(note.split())
    if kind == "licence" and not text:
        raise ValidationError("say which licence is held (its number or agreement)")
    return TermsAcceptance(
        id=new_id,
        source_code=code,
        kind=kind,
        accepted_by=by,
        accepted_by_name=name,
        accepted_at=at,
        terms_note=text[:1000],
    )


def withdraw(
    acceptance: TermsAcceptance, *, by: UUID, by_name: str, at: datetime, note: str
) -> TermsAcceptance:
    if not acceptance.current:
        raise ConflictError("this acceptance was already withdrawn")
    if not note.strip():
        raise ValidationError("say why the acceptance is withdrawn")
    return replace(
        acceptance,
        withdrawn_by=by,
        withdrawn_by_name=" ".join(by_name.split())[:200],
        withdrawn_at=at,
        withdrawn_note=" ".join(note.split())[:1000],
    )


def may_fetch(code: str, acceptance: TermsAcceptance | None) -> None:
    """Refuses to fetch a source whose terms must be accepted and were not."""
    info = SOURCES.get(code)
    if info is None or not info.terms_required:
        return
    if acceptance is None or not acceptance.current:
        raise ConflictError(
            f"{info.publisher} shows terms of use before this download. A named staff member"
            " accepts them in the library before the source is fetched."
        )


def _without_cpt_body(body: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in body.items() if "cpt" not in k.lower()}


def strip_cpt(items: Sequence[Item]) -> tuple[tuple[Item, ...], int]:
    """The items with CPT lines and fields taken out, and how many lines were taken."""
    kept: list[Item] = []
    taken = 0
    for item in items:
        lines = item.text.split("\n")
        clean = [line for line in lines if not _CPT_LINE.match(line)]
        taken += len(lines) - len(clean)
        body = _without_cpt_body(item.body)
        taken += len(item.body) - len(body)
        kept.append(replace(item, text="\n".join(clean), body=body))
    return tuple(kept), taken
