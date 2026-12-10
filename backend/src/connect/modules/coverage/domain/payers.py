"""A client's payers: who they are, how to reach them, and how the payer written on a
document is matched to one.

Moved from Intake in wave 1, step 4; the rules are unchanged. A payer is keyed by its payer
id, the id the client's eligibility and claims systems know it by, which is unique in the
client's list.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from difflib import SequenceMatcher
from typing import Any
from uuid import UUID

from connect.modules.coverage.domain.payer_class import clean_payer_class
from connect.modules.coverage.domain.payer_details import clean_payer_details
from connect.platform.common.errors import ConflictError, ValidationError

ROUTES = frozenset({"", "availity", "portal", "fax", "call"})
"""How a payer takes prior authorization. Empty when not known."""

ROUTE_KINDS: tuple[str, ...] = ("claims", "authorizations", "remittance")
"""The routes a payer may know itself by another id than `payer_id` on (eligibility has
its own field, `eligibility_payer_id`)."""
MAX_BRANCHES = 200
MAX_FORMATS = 10


@dataclass(frozen=True, slots=True)
class EligibilityIdentity:
    """Who an eligibility request to this payer names as the provider, when it is not the
    branch's own billing identity: some payers know a client only by one NPI or tax id."""

    npi: str = ""
    name: str = ""
    tax_id: str = ""

    @property
    def given(self) -> bool:
        return bool(self.npi or self.name or self.tax_id)


_PAYER_SPACE = UUID("6f1b8e2a-4c3d-5e7f-9a0b-1c2d3e4f5a6b")


def payer_record_id(payer_id: str) -> UUID:
    """The payer's fixed UUID, made from its id: documents kept on a payer are owned by
    (`coverage_payer`, this id)."""
    return uuid.uuid5(_PAYER_SPACE, payer_id.strip())


MIN_PAYER_SCORE = 0.6
PAYER_TRIES = 3

_URL = re.compile(r"^https?://[^\s/]+\.[^\s]+$", re.I)
_NOT_WORD = re.compile(r"[^a-z0-9 ]")
_SPACES = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class Payer:
    payer_id: str
    name: str
    aliases: tuple[str, ...] = ()
    route: str = ""
    """How this payer takes prior authorization: availity, portal, fax or call."""
    medicare: bool = False
    phone: str = ""
    fax: str = ""
    claims_address: str = ""
    """Where claims are sent, as written on an envelope."""
    website: str = ""
    """The payer's website or provider portal."""
    notes: str = ""
    active: bool = True
    """An inactive payer is kept for old orders but no longer matched to a fax."""
    auth_fax: str = ""
    """The fax number this payer takes authorization requests and appeals on."""
    appeal_days: int = 60
    """Days after a denial this payer accepts an appeal."""
    source: str = "person"
    """Who added the payer: `person`. A loader of the existing product's payers will say
    so here."""
    legacy_id: str | None = None
    """The payer's id in the existing product, for loading its records later. Never shown
    in a browser."""
    eligibility_payer_id: str = ""
    """The eligibility provider's own id for this payer, when it is not `payer_id`. Set on
    coverage's eligibility payer route; saving a payer or the whole list keeps it."""
    states: tuple[str, ...] = ()
    """The two-letter states the payer covers members in. Empty: not said. A signal when
    matching the payer written on a document, never a rule."""
    member_prefixes: tuple[str, ...] = ()
    """The letters a member ID of this payer starts with, such as "XQB" for a Blue plan.
    Empty: not said. A signal when matching, never a rule."""
    branch_ids: tuple[UUID, ...] = ()
    """The branches that use this payer. Empty: every branch."""
    route_ids: tuple[tuple[str, str], ...] = ()
    """The payer's own id on a route (`claims`, `authorizations`, `remittance`) when it is
    not `payer_id`, as (route, id) pairs."""
    eligibility_identity: EligibilityIdentity = field(default_factory=EligibilityIdentity)
    member_id_formats: tuple[str, ...] = ()
    """The shapes a member id of this payer takes: `#` a digit, `@` a letter, `?` either,
    `*` anything after, any other character itself. Empty: not checked. A Medicare payer's
    member id is checked as an MBI whatever is listed here."""
    details: Mapping[str, Any] = field(default_factory=dict[str, Any], hash=False)
    """The payer's other details, kept as written (`payer_details.PAYER_DETAILS`)."""
    end_date: date | None = None
    """The day the payer stops being used, as the old Insurance Provider editor kept it
    (t_0107). Informational: matching and what is offered do not change."""
    payer_class: str = ""
    """The payer's class (GF1): a code of coverage's `payer_class` list. Empty: none of its
    own; rules then read the default `payer_class.derived_class` gives, if any."""

    @property
    def record_id(self) -> UUID:
        """A fixed UUID for the payer, for records keyed by one (its documents)."""
        return payer_record_id(self.payer_id)

    @property
    def source_payer_id(self) -> str:
        """The id an eligibility request names the payer by."""
        return self.eligibility_payer_id or self.payer_id

    def id_for(self, route: str) -> str:
        """The id the payer is known by on a route: its own for that route, else
        `payer_id`."""
        if route == "eligibility":
            return self.source_payer_id
        return dict(self.route_ids).get(route, "") or self.payer_id

    def offered_at(self, branch_id: UUID | None) -> bool:
        """Whether the payer is used at a branch. A payer limited to no branch is used at
        every one; with no branch named, every payer is."""
        return branch_id is None or not self.branch_ids or branch_id in self.branch_ids


@dataclass(frozen=True, slots=True)
class PayerGuess:
    payer: Payer
    score: float
    reasons: tuple[str, ...] = ()
    """What the score rests on, in plain words: "name", "state", "member ID prefix XQB"."""

    @property
    def reason_words(self) -> str:
        """ "Name + state + member ID prefix XQB"."""
        text = " + ".join(self.reasons)
        return text[:1].upper() + text[1:]


STATE_WEIGHT = 0.1
PREFIX_WEIGHT = 0.15
"""How much the patient's state and the member ID's letters move a name's score, up when
the payer lists them and down when it lists others. A payer that lists none is not moved."""
MIN_NAME_WITH_PREFIX = 0.4
"""A weaker name still counts when the member ID's letters are the payer's own."""

_STATE = re.compile(r"^[A-Z]{2}$")
_PREFIX = re.compile(r"^[A-Z0-9]{2,4}$")
_LEADING_LETTERS = re.compile(r"^([A-Z]{2,4})")


def member_prefix(member_id: str) -> str:
    """The letters a member ID starts with, such as "XQB" in "XQB123456789". Empty when it
    starts with fewer than 2 letters. At most 4 letters are read."""
    text = re.sub(r"[^A-Za-z0-9]", "", member_id).upper()
    found = _LEADING_LETTERS.match(text)
    return found.group(1) if found else ""


def words(text: str) -> str:
    """Lower case, punctuation removed, single spaces."""
    return _SPACES.sub(" ", _NOT_WORD.sub(" ", text.casefold())).strip()


def _phone(value: str, what: str) -> str:
    """A phone or fax number as 10 digits, a leading 1 dropped, or empty."""
    if not value.strip():
        return ""
    digits = re.sub(r"\D", "", value)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        raise ValidationError(f"{what} needs a 10-digit number")
    return digits


def _website(value: str) -> str:
    text = value.strip()
    if text and (len(text) > 300 or not _URL.match(text)):
        raise ValidationError("a website starts with https:// or http://")
    return text


def check_days(days: int) -> int:
    """Days to appeal a denial: 1 to 365."""
    if not 1 <= days <= 365:
        raise ValidationError("days to appeal must be between 1 and 365")
    return days


def clean_payer(payer: Payer) -> Payer:
    """A payer as it is kept: trimmed, numbers as digits, the route one Connect Answer
    knows, the days to appeal in range."""
    payer_id, name = payer.payer_id.strip(), payer.name.strip()
    if not payer_id or not name:
        raise ValidationError("each payer needs an ID and a name")
    if payer.route not in ROUTES:
        raise ValidationError(f"unknown authorization route for {name}")
    return replace(
        payer,
        payer_id=payer_id,
        name=name,
        aliases=tuple(alias.strip() for alias in payer.aliases if alias.strip()),
        phone=_phone(payer.phone, f"the phone for {name}"),
        fax=_phone(payer.fax, f"the fax for {name}"),
        claims_address=payer.claims_address.strip()[:500],
        website=_website(payer.website),
        notes=payer.notes.strip()[:2000],
        auth_fax=_phone(payer.auth_fax, f"the authorization fax for {name}"),
        appeal_days=check_days(payer.appeal_days),
        states=_codes(payer.states, _STATE, f"a state for {name} is two letters, like TX"),
        member_prefixes=_codes(
            payer.member_prefixes,
            _PREFIX,
            f"a member ID prefix for {name} is 2 to 4 letters or digits, like XQB",
        ),
        branch_ids=_branches(payer.branch_ids),
        route_ids=_route_ids(payer.route_ids, name),
        eligibility_identity=_identity(payer.eligibility_identity, name),
        member_id_formats=_formats(payer.member_id_formats, name),
        details=clean_payer_details(payer.details, name),
        payer_class=clean_payer_class(payer.payer_class),
    )


def _branches(values: Sequence[UUID]) -> tuple[UUID, ...]:
    found = tuple(dict.fromkeys(values))
    if len(found) > MAX_BRANCHES:
        raise ValidationError(f"choose at most {MAX_BRANCHES} branches for one payer")
    return found


def _route_ids(pairs: Sequence[tuple[str, str]], name: str) -> tuple[tuple[str, str], ...]:
    found: dict[str, str] = {}
    for route, value in pairs:
        if route not in ROUTE_KINDS:
            raise ValidationError(f"unknown route {route} for {name}")
        text = value.strip()
        if len(text) > 80 or any(character.isspace() for character in text):
            raise ValidationError(f"the {route} id for {name} is at most 80 characters, no spaces")
        if text:
            found[route] = text
    return tuple((route, found[route]) for route in ROUTE_KINDS if route in found)


def _identity(identity: EligibilityIdentity, name: str) -> EligibilityIdentity:
    npi = re.sub(r"\D", "", identity.npi)
    if identity.npi.strip() and len(npi) != 10:
        raise ValidationError(f"the eligibility NPI for {name} is 10 digits")
    tax_id = re.sub(r"\D", "", identity.tax_id)
    if identity.tax_id.strip() and len(tax_id) != 9:
        raise ValidationError(f"the eligibility tax id for {name} is 9 digits")
    return EligibilityIdentity(npi=npi, name=" ".join(identity.name.split())[:200], tax_id=tax_id)


_FORMAT = re.compile(r"^[A-Z0-9#@?*\- ]{1,45}$")


def _formats(values: Sequence[str], name: str) -> tuple[str, ...]:
    found: list[str] = []
    for value in values:
        text = value.strip().upper()
        if not text:
            continue
        if not _FORMAT.match(text) or "*" in text[:-1]:
            raise ValidationError(
                f"a member id format for {name} uses # for a digit, @ for a letter, ? for "
                "either and * only at the end, like XQB#########"
            )
        found.append(text)
    if len(found) > MAX_FORMATS:
        raise ValidationError(f"list at most {MAX_FORMATS} member id formats for one payer")
    return tuple(dict.fromkeys(found))


def _codes(values: Sequence[str], shape: re.Pattern[str], problem: str) -> tuple[str, ...]:
    found: list[str] = []
    for value in values:
        text = value.strip().upper()
        if not text:
            continue
        if not shape.match(text):
            raise ValidationError(problem)
        found.append(text)
    if len(found) > 60:
        raise ValidationError("list at most 60 states or prefixes for one payer")
    return tuple(dict.fromkeys(found))


def clean_payers(payers: Sequence[Payer]) -> list[Payer]:
    """A whole payer list as it is kept. A payer id listed twice is refused."""
    cleaned: list[Payer] = []
    seen: set[str] = set()
    for payer in payers:
        payer_id, name = payer.payer_id.strip(), payer.name.strip()
        if not payer_id or not name:
            raise ValidationError("each payer needs an ID and a name")
        if payer_id in seen:
            raise ValidationError(f"payer ID {payer_id} is listed twice")
        seen.add(payer_id)
        cleaned.append(clean_payer(payer))
    return cleaned


def payer_duplicate(payer: Payer, others: Sequence[Payer]) -> None:
    """A payer added or changed one at a time: its id, or its name written the same way,
    may not be another payer's already (inactive payers included)."""
    name = words(payer.name)
    for other in others:
        if other.payer_id == payer.payer_id:
            continue
        if words(other.name) == name:
            raise ConflictError(f"{other.name} is already in your payers as {other.payer_id}")


def payer_matches(payer: Payer, query: str) -> bool:
    """Whether each word searched for is in the payer's id, name or other names."""
    searched = words(" ".join((payer.payer_id, payer.name, *payer.aliases)))
    return all(part in searched for part in words(query).split())


def _similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    one, two = set(a.split()), set(b.split())
    overlap = len(one & two) / len(one | two)
    return max(overlap, SequenceMatcher(None, a, b).ratio())


def match_payers(
    written: str,
    payers: Sequence[Payer],
    limit: int = PAYER_TRIES,
    *,
    state: str = "",
    member_id: str = "",
) -> tuple[PayerGuess, ...]:
    """The best payers for the name written on the fax, at most `limit`, best first. An
    inactive payer is not matched. The patient's state and the letters the member ID starts
    with move the name's score when the payer lists its states or prefixes
    (`match_signals`); a name below 0.6 still counts at 0.4 when the prefix is the payer's."""
    wanted = words(written)
    guesses: list[PayerGuess] = []
    for payer in payers:
        if not payer.active:
            continue
        named = max(_similarity(wanted, words(name)) for name in (payer.name, *payer.aliases))
        moved, reasons, prefix_hit = match_signals(payer, state=state, member_id=member_id)
        if named < MIN_PAYER_SCORE and not (prefix_hit and named >= MIN_NAME_WITH_PREFIX):
            continue
        score = min(max(named + moved, 0.0), 1.0)
        guesses.append(PayerGuess(payer, round(score, 3), ("name", *reasons)))
    guesses.sort(key=lambda guess: (-guess.score, guess.payer.name))
    return tuple(guesses[: max(limit, 1)])


def match_signals(
    payer: Payer, *, state: str = "", member_id: str = ""
) -> tuple[float, tuple[str, ...], bool]:
    """How much the patient's state and the member ID's letters move a payer's score, the
    words for the signals that agreed, and whether the prefix agreed. A signal the payer
    does not list, or that the document does not give, does not move it."""
    moved = 0.0
    reasons: list[str] = []
    where = state.strip().upper()
    if where and payer.states:
        if where in payer.states:
            moved += STATE_WEIGHT
            reasons.append("state")
        else:
            moved -= STATE_WEIGHT
    prefix = member_prefix(member_id)
    hit = False
    if prefix and payer.member_prefixes:
        hit = any(prefix.startswith(own) or own.startswith(prefix) for own in payer.member_prefixes)
        if hit:
            moved += PREFIX_WEIGHT
            reasons.append(f"member ID prefix {prefix}")
        else:
            moved -= PREFIX_WEIGHT
    return moved, tuple(reasons), hit
