"""Sam's Brain: the facts about a business that Sam is allowed to say.

Emails, drafts and answers use only these facts. Whatever a model returns is treated as
text to check, never as something to trust: facts are cut to length, kinds are checked,
and an email draft goes through the same rules as one a person writes.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.modules.outreach.domain.template import MERGE_FIELDS, EmailTemplate, clean_template
from connect.platform.common.errors import ValidationError

FactKind = Literal[
    "about", "offer", "proof", "objection", "faq", "how", "audience", "team", "contact", "other"
]
FACT_KINDS: tuple[str, ...] = (
    "about",
    "offer",
    "proof",
    "objection",
    "faq",
    "how",
    "audience",
    "team",
    "contact",
    "other",
)
SourceKind = Literal["typed", "website", "document"]

# The Brain keeps growing as Sam reads more; this is the most it stores.
BRAIN_BUDGET = 200_000
# Only the facts that matter to a question or an email go into one prompt.
PROMPT_BUDGET = 14_000
MAX_FACT = 600
MAX_FACTS_PER_RUN = 40
MAX_SOURCE_TEXT = 30_000
MAX_QUESTION = 500
MAX_GOAL = 300
MAX_STYLE = 1_500
MAX_SAMPLES = 8_000
# Five facts is the least that lets Sam write something about the business.
ENOUGH_FACTS = 5

DONT_KNOW = "I don't know yet."

# Per organization, per calendar month, so a mistake or a script cannot run up a bill.
LIMITS: dict[str, int] = {"draft": 10, "ask": 300, "learn": 40, "style": 10, "crawl": 8}


@dataclass(frozen=True, slots=True)
class Fact:
    id: UUID
    tenant_id: UUID
    kind: FactKind
    text: str
    source_id: UUID | None
    pinned: bool
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Source:
    id: UUID
    tenant_id: UUID
    kind: SourceKind
    label: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Draft:
    subject: str
    body: str


def clean_kind(kind: str) -> FactKind:
    cleaned = kind.strip().lower()
    return cleaned if cleaned in FACT_KINDS else "other"  # type: ignore[return-value]


def clean_fact(text: str) -> str:
    cleaned = " ".join(text.split())
    if not cleaned:
        raise ValidationError("write the fact first")
    if len(cleaned) > MAX_FACT:
        raise ValidationError(f"a fact is at most {MAX_FACT} characters. Split it in two")
    return cleaned


_BOILERPLATE = re.compile(
    r"(?i)javascript|scripts? did not run|enable cookies|cookie|privacy policy|"
    r"terms of (use|service)|"
    r"all rights reserved|skip to (main )?content|sign (in|up)|log ?in|subscribe to|newsletter|"
    r"toggle (menu|navigation)|copyright|©|traceback \(most recent|^notice:"
)


def looks_like_boilerplate(text: str) -> bool:
    """Navigation, cookie notices, legal footers and script warnings: not facts about the
    business."""
    return bool(_BOILERPLATE.search(text)) or len(set(text.split())) < 4


def paragraphs(text: str) -> list[str]:
    """A plain way to split text into facts, used when no model is available: one fact
    per paragraph, long ones cut at a sentence."""
    found: list[str] = []
    for block in re.split(r"\n\s*\n|\r\n\s*\r\n", text.strip()):
        line = " ".join(block.split())
        while len(line) > MAX_FACT:
            cut = line.rfind(". ", 0, MAX_FACT)
            cut = cut + 1 if cut > 100 else MAX_FACT
            found.append(line[:cut].strip())
            line = line[cut:].strip()
        if len(line) >= 20 and not looks_like_boilerplate(line):
            found.append(line)
    return found[:MAX_FACTS_PER_RUN]


def _json_block(raw: str, opener: str, closer: str) -> object:
    start, end = raw.find(opener), raw.rfind(closer)
    if start < 0 or end <= start:
        raise ValidationError("Sam could not read the answer. Try again.")
    try:
        return json.loads(raw[start : end + 1])
    except ValueError as exc:
        raise ValidationError("Sam could not read the answer. Try again.") from exc


def parse_facts(raw: str, *, hint: str = "") -> list[tuple[FactKind, str]]:
    """Facts from a model's JSON list of {"kind", "text"}. Bad items are dropped."""
    data = _json_block(raw, "[", "]")
    found: list[tuple[FactKind, str]] = []
    if not isinstance(data, list):
        return found
    for item in data:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        kind = item.get("kind")
        if not isinstance(text, str):
            continue
        cleaned = " ".join(text.split())
        if len(cleaned) < 10:
            continue
        found.append((clean_kind(kind if isinstance(kind, str) else hint), cleaned[:MAX_FACT]))
    return found[:MAX_FACTS_PER_RUN]


def parse_rules(raw: str) -> str:
    """Writing rules, one per line, from a model's answer."""
    lines = []
    for line in raw.splitlines():
        cleaned = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line).strip()
        if 5 <= len(cleaned) <= 200:
            lines.append(cleaned)
    if len(lines) < 2 or re.match(
        r"(?i)^(i can(no|')t|i'm (sorry|unable)|sorry|unfortunately|as an ai)", lines[0]
    ):
        # One line, or a refusal, is not a description of how someone writes.
        return ""
    return "\n".join(lines[:10])[:MAX_STYLE]


def clean_rules(text: str) -> str:
    lines = [" ".join(line.split()) for line in text.splitlines()]
    kept = "\n".join(line for line in lines if line)
    if len(kept) > MAX_STYLE:
        raise ValidationError(f"the writing rules are at most {MAX_STYLE} characters")
    return kept


def parse_draft(raw: str) -> EmailTemplate:
    """A draft email from a model's JSON, checked by the same rules as one typed by hand.
    A draft that uses a blank we do not have is refused, not repaired."""
    data = _json_block(raw, "{", "}")
    if not isinstance(data, dict):
        raise ValidationError("Sam could not write a draft this time. Try again.")
    subject = data.get("subject")
    body = data.get("body")
    if not isinstance(subject, str) or not isinstance(body, str):
        raise ValidationError("Sam could not write a draft this time. Try again.")
    try:
        return clean_template(subject=subject, body=body)
    except ValidationError as error:
        raise ValidationError(
            f"Sam's draft was not usable ({error.message}). Try again."
        ) from error


_WORD = re.compile(r"[a-z0-9]{3,}")
_COMMON = frozenset(
    {
        "the",
        "and",
        "for",
        "you",
        "your",
        "are",
        "with",
        "that",
        "this",
        "what",
        "how",
        "our",
        "from",
        "have",
        "can",
        "does",
        "who",
        "when",
        "why",
    }
)


def select_facts(facts: list[Fact], query: str = "", budget: int = PROMPT_BUDGET) -> list[Fact]:
    """The facts that best fit a question or an email, within the prompt budget: pinned
    ones first, then the ones sharing the most words with the query, then the basics
    about the business, then the newest."""
    wanted = {word for word in _WORD.findall(query.lower()) if word not in _COMMON}
    basics = {"about": 3, "offer": 3, "team": 2, "contact": 2, "proof": 2, "audience": 1}

    def score(fact: Fact) -> tuple[int, int, int, float]:
        shared = len(wanted & set(_WORD.findall(fact.text.lower())))
        return (int(fact.pinned), shared, basics.get(fact.kind, 0), fact.created_at.timestamp())

    chosen: list[Fact] = []
    used_chars = 0
    for fact in sorted(facts, key=score, reverse=True):
        if used_chars + len(fact.text) > budget:
            continue
        chosen.append(fact)
        used_chars += len(fact.text)
    return chosen


def facts_text(facts: list[Fact], query: str = "") -> str:
    """The Brain as a prompt shows it: the facts that fit, pinned ones first."""
    chosen = select_facts(facts, query)
    ordered = sorted(chosen, key=lambda fact: (not fact.pinned, fact.created_at))
    return "\n".join(f"- [{fact.kind}] {fact.text}" for fact in ordered)


def used(facts: list[Fact]) -> int:
    return sum(len(fact.text) for fact in facts)


FIELDS_HELP = ", ".join("{{" + name + "}}" for name in MERGE_FIELDS)
