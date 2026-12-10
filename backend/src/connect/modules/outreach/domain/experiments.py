"""Experiments, only when volume allows: an optional variant B of one campaign step.

- A variant changes only the subject or the opening paragraph. It is a new template
  version of the same email, approved through the Message checkpoint like any copy;
  locked copy stays exactly as written in both versions.
- Who gets which version is fixed per person in the campaign (their enrolment), so a
  person never sees both and a rerun picks the same.
- A result is shown only when each version has gone to at least the minimum number of
  people (100 by default). Before that the note says how far it has got.
- Sam never picks a winner. The client chooses which version to keep.

Pure: no database, no web framework.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

VariantKind = Literal["subject", "opening"]
Arm = Literal["A", "B"]
MAX_SUBJECT = 200
MAX_OPENING = 2000


@dataclass(frozen=True, slots=True)
class Variant:
    tenant_id: UUID
    campaign_id: UUID
    campaign_version: int
    position: int
    kind: VariantKind
    template_key: UUID
    template_version: int
    created_at: datetime
    created_by: UUID | None = None


def arm_for(enrolment_id: UUID) -> Arm:
    """A or B, the same every time for this person in this campaign."""
    return "B" if hashlib.sha256(enrolment_id.bytes).digest()[0] & 1 else "A"


def clean_kind(value: str) -> VariantKind:
    if value not in ("subject", "opening"):
        raise ValidationError("a variant changes the subject or the opening")
    return value  # type: ignore[return-value]


def opening_of(body: str) -> str:
    """The first paragraph after the greeting line, which is what a variant replaces.
    A body with one paragraph has that one as its opening."""
    paragraphs = body.replace("\r\n", "\n").split("\n\n")
    if len(paragraphs) > 1 and len(paragraphs[0].splitlines()) == 1 and len(paragraphs[0]) < 60:
        return paragraphs[1]
    return paragraphs[0]


def variant_copy(*, subject: str, body: str, kind: VariantKind, text: str) -> tuple[str, str]:
    """The variant's subject and body: the original with only one part changed."""
    cleaned = text.replace("\r\n", "\n").strip()
    if not cleaned:
        raise ValidationError("write the variant's text")
    if kind == "subject":
        line = " ".join(cleaned.split())
        if len(line) > MAX_SUBJECT:
            raise ValidationError(f"a subject is at most {MAX_SUBJECT} characters")
        if line == subject.strip():
            raise ValidationError("the variant's subject is the same as the original")
        return line, body
    if len(cleaned) > MAX_OPENING:
        raise ValidationError(f"an opening is at most {MAX_OPENING} characters")
    opening = opening_of(body)
    if cleaned == opening.strip():
        raise ValidationError("the variant's opening is the same as the original")
    return subject, body.replace(opening, cleaned, 1)


@dataclass(frozen=True, slots=True)
class ArmStats:
    position: int
    arm: Arm
    sends: int
    replies: int
    positive: int
    meetings: int = 0


@dataclass(frozen=True, slots=True)
class ArmResult:
    arm: Arm
    sends: int
    replies: int
    positive: int
    meetings: int
    reply_rate: float | None


@dataclass(frozen=True, slots=True)
class ExperimentResult:
    position: int
    kind: VariantKind
    a: ArmResult
    b: ArmResult
    # Whether both versions have reached the minimum and the numbers are shown.
    ready: bool
    note: str


def _arm(arm: Arm, stats: ArmStats | None) -> ArmResult:
    sends = stats.sends if stats else 0
    replies = stats.replies if stats else 0
    return ArmResult(
        arm=arm,
        sends=sends,
        replies=replies,
        positive=stats.positive if stats else 0,
        meetings=stats.meetings if stats else 0,
        reply_rate=round(100 * replies / sends, 1) if sends else None,
    )


def judge(
    variant: Variant, a: ArmStats | None, b: ArmStats | None, *, min_sends: int
) -> ExperimentResult:
    """The result of one step's experiment. Below the minimum it shows how far it has got
    and nothing else; above it, both versions' numbers side by side. Never a winner."""
    first, second = _arm("A", a), _arm("B", b)
    smallest = min(first.sends, second.sends)
    if smallest < min_sends:
        return ExperimentResult(
            position=variant.position,
            kind=variant.kind,
            a=ArmResult("A", first.sends, 0, 0, 0, None),
            b=ArmResult("B", second.sends, 0, 0, 0, None),
            ready=False,
            note=f"Not enough sends yet ({smallest} of {min_sends}).",
        )
    return ExperimentResult(
        position=variant.position,
        kind=variant.kind,
        a=first,
        b=second,
        ready=True,
        note=(
            f"Version A: {first.replies} replies from {first.sends} ({first.reply_rate}%). "
            f"Version B: {second.replies} replies from {second.sends} ({second.reply_rate}%). "
            "Small differences can be chance. You choose which to keep."
        ),
    )
