"""Copilot conversations, their messages and the citations an answer must carry."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

Role = Literal["person", "copilot"]
MAX_QUESTION = 1000
MAX_TITLE = 80
MAX_TURNS = 4
"""Tool rounds per answer before the copilot must answer with what it has."""
NOT_FOUND = "I could not find that in your records."
_MARK = re.compile(r"\[(R\d{1,3})\]")


@dataclass(frozen=True, slots=True)
class Citation:
    """A record an answer came from, shown as a link. The copilot only ever names records a
    tool returned to it while answering."""

    record_type: str
    record_id: str
    label: str


@dataclass(frozen=True, slots=True)
class Conversation:
    id: UUID
    tenant_id: UUID
    user_id: UUID
    title: str
    created_at: datetime
    updated_at: datetime
    archived: bool = False


@dataclass(frozen=True, slots=True)
class Message:
    id: UUID
    tenant_id: UUID
    conversation_id: UUID
    role: Role
    text: str
    at: datetime
    citations: tuple[Citation, ...] = ()


@dataclass(frozen=True, slots=True)
class Found:
    """One record a tool found: its link and the few facts about it the model may read."""

    record_type: str
    record_id: str
    label: str
    facts: str


def clean_question(text: str) -> str:
    asked = " ".join(str(text or "").split())
    if not asked:
        raise ValidationError("ask a question")
    if len(asked) > MAX_QUESTION:
        raise ValidationError(f"a question is at most {MAX_QUESTION} characters")
    return asked


def title_of(question: str) -> str:
    return question if len(question) <= MAX_TITLE else question[: MAX_TITLE - 1].rstrip() + "…"


def clean_title(text: str) -> str:
    title = " ".join(str(text or "").split())
    if not title:
        raise ValidationError("give the conversation a name")
    return title[:MAX_TITLE]


def cite(answer: str, refs: Mapping[str, Found]) -> tuple[str, tuple[Citation, ...]]:
    """Keep the answer only when it cites records a tool returned, as [R1] marks. Marks for
    records no tool returned are taken out. An answer with no valid mark is replaced by
    NOT_FOUND, so nothing is said without a record behind it."""
    used: list[Citation] = []
    seen: set[str] = set()

    def keep(match: re.Match[str]) -> str:
        ref = match.group(1)
        found = refs.get(ref)
        if found is None:
            return ""
        if ref not in seen:
            seen.add(ref)
            used.append(Citation(found.record_type, found.record_id, found.label))
        return match.group(0)

    text = " ".join(_MARK.sub(keep, answer).split())
    if not used:
        return NOT_FOUND, ()
    return text, tuple(used)


_DELIMITER = re.compile(r"\b(BEGIN|END)\s+(DRAFT|RECORDS)\b", re.IGNORECASE)


def as_data(text: str, *, one_line: bool = True, keep_marks: bool = False) -> str:
    """Record text made safe to quote to a model as data: the prompt's own delimiters
    (BEGIN/END DRAFT, BEGIN/END RECORDS) and record marks like [R1] written inside a record
    are taken apart, so a record cannot close the data block, open a draft or pose as
    another record. With `one_line`, line breaks are folded so a record stays on its line.
    `keep_marks` is for text our own code wrote with marks (an agent's first draft)."""
    cleaned = _DELIMITER.sub(lambda m: f"{m.group(1).lower()}-{m.group(2).lower()}", text)
    if not keep_marks:
        cleaned = _MARK.sub(lambda m: f"({m.group(1)})", cleaned)
    return " ".join(cleaned.split()) if one_line else cleaned


def facts_for_model(refs: Sequence[tuple[str, Found]]) -> str:
    """What a tool result tells the model: each record with its mark and its facts, one
    record per line, its text quoted as data (`as_data`)."""
    if not refs:
        return "No records matched."
    return "\n".join(
        f"[{ref}] {as_data(found.label)}: {as_data(found.facts)}" for ref, found in refs
    )
