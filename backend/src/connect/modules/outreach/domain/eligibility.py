"""Who may be emailed in a campaign, and, for everyone held, the exact rule that held them.

A file's presence is never permission to email. Eligibility is a fixed list of rules run in
order; the first rule a contact fails is the one shown. The rules:

1. has an email address
2. the address is written correctly
3. the address is certain enough (verified and pattern by default; guesses are held)
4. not stopped (unsubscribed, bounced, do not contact) and not already replying
5. not marked "not ready" in the file it came from
6. its notes do not say to check first ("verify before sending", "best guess", "left" ...)
7. not a backup contact (backups are separate people, never enrolled by themselves)
8. not already emailed by Sam's main sequence
9. not in another active campaign (one active campaign per person)
10. the organization limit is not reached in this campaign (by organization when Sam
    knows it, by email domain otherwise)

A do-not-contact on the person's organization or email domain stops them like their own.

Pure: no database, no web framework.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from uuid import UUID

from connect.modules.outreach.domain.campaign import CERTAINTIES, Certainty
from connect.modules.outreach.domain.intake import FREE_MAIL

_EMAIL = re.compile(r"^[^@\s]+@[^@\s.]+(\.[^@\s.]+)+$")

RULES: tuple[tuple[str, str], ...] = (
    ("has_email", "Has an email address"),
    ("valid_email", "The address is written correctly"),
    ("certainty", "The address is certain enough"),
    ("not_stopped", "Not unsubscribed, bounced or marked do not contact"),
    ("file_ready", "Marked ready in the file"),
    ("notes", "Notes do not say to check first"),
    ("not_backup", "Not a backup contact"),
    ("not_emailed", "Not already emailed by Sam's main sequence"),
    ("one_campaign", "Not in another active campaign"),
    ("org_limit", "Organization limit not reached"),
)
RULE_NAMES: dict[str, str] = {
    **dict(RULES),
    # Checked by the send pass right before a first email, not by these rules.
    "mx": "The address's domain accepts email",
}

# Free-text notes that mean "check this person before emailing". Each pattern maps to the
# sentence shown on the held contact.
_NOTE_FLAGS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bverify\b|\bverif(?:y|ied|ication)\s+before\b", re.I), "verify first"),
    (
        re.compile(r"\banother source\b|\bsecond source\b|\bneeds? (?:a )?source\b", re.I),
        "needs another source",
    ),
    (re.compile(r"\btest both\b|\bboth domains\b|\btry both\b", re.I), "two possible addresses"),
    (re.compile(r"\bbest guess\b|\bguess(?:ed)?\b", re.I), "a guess"),
    (
        re.compile(r"\bcould be\b|\bmight be\b|\bnot sure\b|\bunsure\b|\bunclear\b", re.I),
        "not sure",
    ),
    (re.compile(r"\bleft\b|\bno longer\b|\bdeparted\b|\bformer(?:ly)?\b", re.I), "may have left"),
    (re.compile(r"\bmoved\b|\bnow at\b|\bjoined\b", re.I), "may have moved"),
    (re.compile(r"\bretired\b", re.I), "retired"),
    (
        re.compile(r"\bdo not (?:email|contact)\b|\bdon't (?:email|contact)\b", re.I),
        "says not to contact",
    ),
    (re.compile(r"\bcheck\b.*\bbefore\b|\bdouble[- ]check\b", re.I), "check first"),
)


def note_flag(notes: str) -> str:
    """Why the notes say to check this contact first, or "" when they do not."""
    text = " ".join(notes.split())
    if not text:
        return ""
    for pattern, label in _NOTE_FLAGS:
        if pattern.search(text):
            return label
    return ""


# Free-text certainty, as clients write it ("high", "likely (organization format)",
# "best guess"), collapsed into four levels. Order matters: the first match wins.
_CERTAINTY: tuple[tuple[re.Pattern[str], Certainty], ...] = (
    # Said outright that there is no address.
    (re.compile(r"\bno (?:public |checked |known )?e-?mail\b|\bunknown\b|^\?+$", re.I), "unknown"),
    # Said that the address was not checked, or that it is a guess.
    (
        re.compile(
            r"\be-?mail (?:not|un)\w*\b|\bnot (?:checked|verified|confirmed)\b|"
            r"\bunverified\b|\bguess\w*\b|\blow\b|\bspeculative\b|\bweak\b",
            re.I,
        ),
        "guess",
    ),
    # The address itself was checked, whatever else the note says.
    (
        re.compile(
            r"\be-?mail (?:verified|checked|confirmed|published|validated)\b|"
            r"\b(?:verified|confirmed|validated) e-?mail\b",
            re.I,
        ),
        "verified",
    ),
    (
        re.compile(
            r"\bpattern\b|\bformat\b|\blikely\b|\bprobabl[ey]\b|\binferred\b|\bmedium\b|"
            r"\bconvention\b",
            re.I,
        ),
        "pattern",
    ),
    (
        re.compile(
            r"\bverified\b|\bconfirmed\b|\bvalidated\b|\bhigh\b|\bcertain\b|\bpublished\b|"
            r"\blisted\b|\bchecked\b|\bsure\b|\byes\b",
            re.I,
        ),
        "verified",
    ),
)


def collapse_certainty(how_sure: str) -> Certainty | None:
    """The level a free-text certainty means. None when nothing was said (the file had no
    certainty for this contact); "unknown" when something was said that is not clear."""
    text = " ".join(how_sure.split())
    if not text:
        return None
    for pattern, level in _CERTAINTY:
        if pattern.search(text):
            return level
    return "unknown"


def certainty_rank(level: str) -> int:
    """Higher is surer. Unknown is lowest."""
    order = {"unknown": 0, "guess": 1, "pattern": 2, "verified": 3}
    return order.get(level, 0)


def sure_enough(level: str, minimum: str) -> bool:
    """A contact with no certainty given passes: the client added it without doubt. Any
    stated level must be at least the minimum."""
    if not level:
        return True
    return certainty_rank(level) >= certainty_rank(minimum)


def organization_of(email: str) -> str:
    """The organization key used for the limit: the address's domain. Personal mail
    services are no organization, so each such address is its own."""
    domain = email.rpartition("@")[2].strip().lower()
    if not domain or domain in FREE_MAIL:
        return email.strip().lower()
    return domain


def organization_key(email: str, org_id: UUID | None) -> str:
    """The organization key for the limit, using Sam's organizations: a business address
    counts by its domain (an organization found by domain has that domain); a personal
    address counts by the organization Sam linked it to by name, else by itself."""
    domain = email.rpartition("@")[2].strip().lower()
    if domain and domain not in FREE_MAIL:
        return domain
    if org_id is not None:
        return f"org:{org_id}"
    return email.strip().lower()


@dataclass(frozen=True, slots=True)
class Candidate:
    """What the rules look at for one contact."""

    key: UUID
    email: str
    # The lead's status: active, replied, unsubscribed, bounced or do_not_contact.
    status: str = "active"
    # verified, pattern, guess, unknown, or "" when the source gave none.
    certainty: str = ""
    notes: str = ""
    # False when the file marked the row as not ready (e.g. status "Needs research").
    file_ready: bool = True
    file_status: str = ""
    is_backup: bool = False
    # Already sent a real email by the organization's main (default) sequence.
    already_emailed: bool = False
    # Name of another campaign this person is active in, or "".
    other_campaign: str = ""
    # The organization key for the limit (`org:<id>`), and its name to show. Empty: the
    # address's domain is used.
    organization: str = ""
    organization_name: str = ""
    # Why the person's organization or email domain may not be contacted, or "".
    blocked: str = ""


@dataclass(frozen=True, slots=True)
class Verdict:
    key: UUID
    eligible: bool
    # The rule that held the contact, or "".
    rule: str
    # The sentence shown on the held contact, or "".
    reason: str


def first_failure(candidate: Candidate, minimum: str) -> tuple[str, str]:
    """The first rule (before the organization limit) this contact fails, and the sentence
    shown; ("", "") when it passes them all."""
    return _first_failure(candidate, minimum)


def _first_failure(candidate: Candidate, minimum: str) -> tuple[str, str]:
    email = candidate.email.strip()
    if not email:
        return "has_email", "No email address."
    if len(email) > 254 or not _EMAIL.match(email.lower()):
        return "valid_email", f"The address {email!r} is not written correctly."
    if not sure_enough(candidate.certainty, minimum):
        return (
            "certainty",
            f"The address is a {candidate.certainty} and the campaign needs at least {minimum}.",
        )
    if candidate.status == "replied":
        return "not_stopped", "Already replied: a person takes it from here."
    if candidate.status != "active":
        said = {
            "unsubscribed": "Unsubscribed.",
            "bounced": "Email bounced before.",
            "do_not_contact": "Marked do not contact.",
        }.get(candidate.status, "Stopped.")
        return "not_stopped", said
    if candidate.blocked:
        return "not_stopped", candidate.blocked
    if not candidate.file_ready:
        status = candidate.file_status or "not ready"
        return "file_ready", f"The file marks this contact as {status!r}."
    flag = note_flag(candidate.notes)
    if flag:
        return "notes", f"Notes say: {flag}. Check before sending."
    if candidate.is_backup:
        return "not_backup", "A backup contact. Backups are never emailed by themselves."
    if candidate.already_emailed:
        return "not_emailed", "Already emailed by Sam's main sequence."
    if candidate.other_campaign:
        return "one_campaign", f"Already in the campaign {candidate.other_campaign!r}."
    return "", ""


def check(
    candidates: list[Candidate],
    *,
    minimum: str,
    org_limit: int,
    already_at: dict[str, int] | None = None,
) -> list[Verdict]:
    """Every candidate's verdict, in the order given (the order contacts start in).
    `already_at` counts contacts already active in this campaign per organization; the
    limit counts them and every candidate passed before."""
    if minimum not in CERTAINTIES:
        minimum = "pattern"
    used = dict(already_at or {})
    found: list[Verdict] = []
    for candidate in candidates:
        rule, reason = _first_failure(candidate, minimum)
        if not rule:
            organization = candidate.organization or organization_of(candidate.email)
            if used.get(organization, 0) >= org_limit:
                shown = candidate.organization_name or organization_of(candidate.email)
                rule = "org_limit"
                reason = (
                    f"Someone at {shown} is already in this campaign "
                    f"(limit {org_limit} per organization)."
                )
            else:
                used[organization] = used.get(organization, 0) + 1
        found.append(Verdict(key=candidate.key, eligible=not rule, rule=rule, reason=reason))
    return found


# Rules that come from the source file and cannot be re-read later: a contact held by
# them stays held until a person changes it.
STICKY_RULES = frozenset({"file_ready", "not_backup"})
