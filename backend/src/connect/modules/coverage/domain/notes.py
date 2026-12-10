"""Payer notes into flags, by a small, versioned table of fixed patterns.

A payer writes rules into free-text notes ("AFTER DEDUCTIBLE", "AUTHORIZATION REQUIRED VIA
<vendor>", "NOT COVERED ..."). Code reads them with the patterns below; an organization can
add its own (setting `note_rules`), never take the defaults away. The note's own words are
always kept and shown beside the flags. A note no pattern reads is shown as a note and
changes nothing by itself. No model reads a note.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, get_args

from connect.platform.common.errors import ValidationError

NoteFlag = Literal[
    "after_deductible",
    "deductible_waived",
    "authorization_required",
    "authorization_vendor",
    "authorization_not_required",
    "referral_required",
    "waived",
    "not_covered",
    "participating",
    "not_participating",
    "participation_unknown",
    "no_other_coverage",
]
NOTE_FLAGS: tuple[NoteFlag, ...] = get_args(NoteFlag)
NOTE_RULES_VERSION = 1
"""Raise when the default patterns change; a stored reading says which version read it."""
MAX_CLIENT_RULES = 50

_I = re.IGNORECASE


@dataclass(frozen=True, slots=True)
class NoteRule:
    flag: NoteFlag
    pattern: str
    own: bool = False
    """True for a rule the organization added."""


DEFAULT_NOTE_RULES: tuple[NoteRule, ...] = (
    NoteRule("after_deductible", r"\bAFTER\s+(?:THE\s+)?DEDUCTIBLE\b|\bDEDUCTIBLE\s+APPLIES\b"),
    NoteRule(
        "deductible_waived",
        r"\bDEDUCTIBLE\s+(?:IS\s+)?(?:WAIVED|DOES\s+NOT\s+APPLY|NOT\s+APPLICABLE)\b"
        r"|\bNO\s+DEDUCTIBLE\b",
    ),
    NoteRule(
        "authorization_not_required",
        r"\bNO\s+(?:PRIOR\s+)?AUTH(?:ORIZATION)?S?\s+(?:IS\s+)?REQUIRED\b"
        r"|\b(?:PRIOR\s+)?AUTH(?:ORIZATION)?\s+(?:IS\s+)?NOT\s+REQUIRED\b",
    ),
    NoteRule(
        "authorization_vendor",
        r"\b(?:PRIOR\s+)?AUTH(?:ORIZATION)?S?\s+(?:IS\s+|ARE\s+)?REQUIRED\s+"
        r"(?:VIA|THROUGH|THRU|BY|WITH|FROM)\s+(?P<detail>[A-Z0-9][A-Z0-9&.,'/ -]{1,60}?)"
        r"(?=\s+AT\b|\s+\(|\s+-\s|\s+PHONE\b|\s+CALL\b|[.;:]|$)",
    ),
    NoteRule(
        "authorization_required",
        r"\b(?:PRIOR\s+)?AUTH(?:ORIZATION)?S?\s+(?:IS\s+|ARE\s+)?REQUIRED\b"
        r"|\bPRE-?CERT(?:IFICATION)?\s+(?:IS\s+)?REQUIRED\b"
        r"|\bREQUIRES?\s+(?:PRIOR\s+)?AUTH(?:ORIZATION)?\b",
    ),
    NoteRule("referral_required", r"\bREFERRAL\s+(?:IS\s+)?REQUIRED\b"),
    NoteRule(
        "waived",
        r"\b(?:CO-?PAY(?:MENT)?|CO-?INSURANCE|COST\s+SHARE)S?\s+(?:IS\s+|ARE\s+)?WAIVED\b"
        r"(?:\s+(?P<detail>(?:IF|WHEN|FOR|WITH)\b.{1,120}?))?(?=[.;]|$)",
    ),
    NoteRule(
        "not_covered",
        r"\bNOT\s+(?:A\s+)?COVERED\b(?:\s+(?P<detail>.{1,120}?))?(?=[.;]|$)"
        r"|\bNON-?COVERED\b|\bEXCLUDED\b|\bEXCLUSION\b",
    ),
    NoteRule(
        "not_participating",
        r"\bNOT\s+(?:A\s+)?PARTICIPATING\b|\bNON-?PARTICIPATING\b|\bNOT\s+IN[- ]NETWORK\b"
        r"|\bOUT[- ]OF[- ]NETWORK\s+PROVIDER\b",
    ),
    NoteRule(
        "participation_unknown",
        r"\bUNABLE\s+TO\s+DETERMINE\b.{0,60}\bPARTICIPATION\b"
        r"|\bPARTICIPATION\s+(?:STATUS\s+)?(?:IS\s+|CANNOT\s+BE\s+)?(?:UNKNOWN|DETERMINED)\b",
    ),
    NoteRule(
        "participating",
        r"\bPROVIDER\s+IS\s+PARTICIPATING\b|\bPROVIDER\s+IS\s+IN[- ]NETWORK\b"
        r"|\bIS\s+PARTICIPATING\s+IN\s+TH(?:IS|E)\s+NETWORK\b",
    ),
    NoteRule(
        "no_other_coverage",
        r"\bNO\s+OTHER\s+(?:INSURANCE|COVERAGE|PAYERS?)\b"
        r"|\b(?:DOES\s+NOT|DOESN'T)\s+HAVE\s+(?:ANY\s+)?OTHER\s+(?:INSURANCE|COVERAGE)\b"
        r"|\bCONFIRMED\s+(?:THERE\s+IS\s+)?NO\s+OTHER\b",
    ),
)

_SUPPRESSES: dict[NoteFlag, tuple[NoteFlag, ...]] = {
    "authorization_not_required": ("authorization_required", "authorization_vendor"),
    "not_participating": ("participating",),
    "participation_unknown": ("participating", "not_participating"),
}
"""A note that says "no authorization required" also matches "authorization required"; the
narrower reading wins."""


@dataclass(frozen=True, slots=True)
class NoteReading:
    """One payer note: its own words, where it was read, and the flags code read in it."""

    text: str
    where: str
    flags: tuple[NoteFlag, ...] = ()
    details: tuple[tuple[NoteFlag, str], ...] = ()
    """What a flag names (the vendor for `authorization_vendor`, the condition for `waived`,
    what is not covered for `not_covered`), in the note's words."""

    def has(self, flag: NoteFlag) -> bool:
        return flag in self.flags

    def detail(self, flag: NoteFlag) -> str:
        return next((d for f, d in self.details if f == flag), "")


def note_flag(value: object) -> NoteFlag:
    for flag in NOTE_FLAGS:
        if flag == value:
            return flag
    raise ValidationError(f"{value} is not a note flag")


def clean_rules(rules: Sequence[NoteRule]) -> tuple[NoteRule, ...]:
    """An organization's own rules: a known flag, a pattern that compiles, at most 50."""
    if len(rules) > MAX_CLIENT_RULES:
        raise ValidationError(f"at most {MAX_CLIENT_RULES} note rules of your own")
    found: list[NoteRule] = []
    for rule in rules:
        pattern = rule.pattern.strip()
        if not pattern or len(pattern) > 300:
            raise ValidationError("a note pattern is 1 to 300 characters")
        try:
            re.compile(pattern, _I)
        except re.error:
            raise ValidationError(f"the note pattern {pattern[:40]} is not valid") from None
        found.append(NoteRule(note_flag(rule.flag), pattern, own=True))
    return tuple(found)


def read_note(text: str, where: str, own: Sequence[NoteRule] = ()) -> NoteReading:
    """The flags in one note, by the default rules and the organization's own."""
    flags: list[NoteFlag] = []
    details: list[tuple[NoteFlag, str]] = []
    for rule in (*DEFAULT_NOTE_RULES, *own):
        try:
            match = re.search(rule.pattern, text, _I)
        except re.error:
            continue
        if match is None:
            continue
        if rule.flag not in flags:
            flags.append(rule.flag)
        detail = (match.groupdict().get("detail") or "").strip(" ,.-")
        if detail and rule.flag not in dict(details):
            details.append((rule.flag, " ".join(detail.split())[:120]))
        if rule.flag == "authorization_vendor" and "authorization_required" not in flags:
            flags.append("authorization_required")
    for narrow, wide in _SUPPRESSES.items():
        if narrow in flags:
            flags = [f for f in flags if f not in wide]
            details = [(f, d) for f, d in details if f not in wide]
    return NoteReading(text=text, where=where, flags=tuple(flags), details=tuple(details))
