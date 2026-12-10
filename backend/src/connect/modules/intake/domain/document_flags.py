"""What Intake notices on a fax as it is read, beside sorting it (master prompt v4, stage 1
of the check catalog): urgency, handwriting, the document's language, missing pages and
who referred it.

Every flag here is a warning for a person. None of them blocks an order, sends anything or
changes what Intake does next, unless the organization switched that on (`options.py`).
Pure: the words come in as plain text, each line with the reader's score when it gave one.
No patient detail is kept in a flag: only words such as "STAT", page numbers, a language
code and the referring doctor's directory id and name.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

# ---- urgency ----------------------------------------------------------------------------

URGENT_WORDS: tuple[str, ...] = (
    "stat",
    "urgent",
    "asap",
    "rush",
    "expedite",
    "expedited",
    "same day",
    "emergency",
    "priority",
)
"""Words that mark a referral urgent. "Stat" and "ASAP" are matched as whole words only."""

_URGENT = re.compile(
    r"\b(" + "|".join(re.escape(word).replace(r"\ ", r"\s+") for word in URGENT_WORDS) + r")\b",
    re.IGNORECASE,
)
_NOT_URGENT = re.compile(r"\b(not|non)[\s-]+(urgent|stat|emergency)\b", re.IGNORECASE)
_URGENT_NO = re.compile(
    r"\b(urgent|stat|asap|rush|emergency)\s*[?:=\-]\s*(no|n|none|false)\b", re.IGNORECASE
)
"""A cover sheet's answered field: "URGENT: no", "Stat? N"."""
_PRIORITY_LOW = re.compile(r"\bpriority\s*[:\-]?\s*(low|normal|routine|standard)\b", re.IGNORECASE)


def urgency(pages: Sequence[str]) -> tuple[str, ...]:
    """The urgent words on the fax, each once, in the order first seen. Empty: not urgent.

    "Not urgent", "non-emergency", "URGENT: no" and "Priority: routine" do not count."""
    found: list[str] = []
    for text in pages:
        cleaned = _PRIORITY_LOW.sub(" ", _URGENT_NO.sub(" ", _NOT_URGENT.sub(" ", text)))
        for match in _URGENT.finditer(cleaned):
            word = " ".join(match.group(1).lower().split())
            if word not in found:
                found.append(word)
    return tuple(found)


# ---- handwriting --------------------------------------------------------------------------

HANDWRITING_SCORE = 0.6
"""A line the reader scored below this is read as possibly handwritten."""
HANDWRITING_SHARE = 0.3
"""The share of scored lines below `HANDWRITING_SCORE` that flags the fax."""
HANDWRITING_MIN_LINES = 5
"""Fewer scored lines than this say nothing either way."""


def handwriting(scores: Iterable[float | None]) -> tuple[bool, float]:
    """Whether the fax looks handwritten, and the share of weak lines (0 to 1).

    A heuristic from the reader's own line scores: printed text reads with high scores,
    handwriting with low ones. It is a flag for a person to confirm the values, never a
    judgment of the values themselves."""
    scored = [score for score in scores if score is not None]
    if len(scored) < HANDWRITING_MIN_LINES:
        return False, 0.0
    weak = sum(1 for score in scored if score < HANDWRITING_SCORE)
    share = round(weak / len(scored), 2)
    return share >= HANDWRITING_SHARE, share


# ---- language -----------------------------------------------------------------------------

_STOP_WORDS: dict[str, frozenset[str]] = {
    "en": frozenset(
        [
            "the",
            "and",
            "of",
            "to",
            "for",
            "with",
            "patient",
            "is",
            "on",
            "in",
            "by",
            "date",
            "please",
            "this",
            "that",
            "from",
            "are",
            "be",
        ]
    ),
    "es": frozenset(
        [
            "el",
            "la",
            "los",
            "las",
            "de",
            "del",
            "y",
            "para",
            "con",
            "paciente",
            "por",
            "fecha",
            "favor",
            "este",
            "esta",
            "que",
            "en",
            "es",
            "una",
        ]
    ),
    "fr": frozenset(
        [
            "le",
            "la",
            "les",
            "des",
            "et",
            "pour",
            "avec",
            "patient",
            "du",
            "une",
            "est",
            "sur",
            "par",
            "date",
            "cette",
        ]
    ),
    "pt": frozenset(
        [
            "o",
            "a",
            "os",
            "as",
            "de",
            "do",
            "da",
            "e",
            "para",
            "com",
            "paciente",
            "por",
            "data",
            "favor",
            "este",
            "esta",
            "uma",
        ]
    ),
}
LANGUAGE_LABEL: dict[str, str] = {
    "en": "English",
    "es": "Spanish",
    "fr": "French",
    "pt": "Portuguese",
    "zh": "Chinese",
    "ru": "Russian",
    "ar": "Arabic",
    "vi": "Vietnamese",
    "": "Not known",
}
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
_VIETNAMESE = re.compile(r"[ăâđêôơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]")
MIN_WORDS = 12
"""Fewer words than this: the language is not known."""


def language(pages: Sequence[str]) -> str:
    """The language most of the words are in, as a code of `LANGUAGE_LABEL`; empty when
    there are too few words to tell. By common short words and by alphabet only."""
    text = " ".join(pages)
    words = [word.lower() for word in _WORD.findall(text)]
    if len(words) < MIN_WORDS:
        return ""
    letters = "".join(words)
    if letters:
        cjk = sum(1 for ch in letters if "一" <= ch <= "鿿")
        cyrillic = sum(1 for ch in letters if "Ѐ" <= ch <= "ӿ")
        arabic = sum(1 for ch in letters if "؀" <= ch <= "ۿ")
        for code, count in (("zh", cjk), ("ru", cyrillic), ("ar", arabic)):
            if count * 3 >= len(letters):
                return code
    if len(_VIETNAMESE.findall(text.lower())) >= 5:
        return "vi"
    counts = {code: sum(1 for word in words if word in stop) for code, stop in _STOP_WORDS.items()}
    best = max(counts, key=lambda code: (counts[code], code == "en"))
    if counts[best] < 3:
        return "en" if counts["en"] else ""
    return best


# ---- missing pages ------------------------------------------------------------------------

_PAGE_OF = re.compile(r"\bp(?:a?ge?)?\.?\s*(\d{1,3})\s*(?:of|/)\s*(\d{1,3})\b", re.IGNORECASE)
_COVER_COUNT = re.compile(
    r"\b(?:number\s+of\s+pages|total\s+pages|pages|no\.?\s+of\s+pages)"
    r"(?:\s*\(?\s*including\s+(?:this\s+)?cover(?:\s+sheet)?\s*\)?)?\s*[:#]?\s*(\d{1,3})\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class PageGap:
    """Pages a fax says it has but did not bring."""

    received: int
    declared: int | None
    """The page count the fax gives (a cover sheet's count, or "page 2 of 5"). None: it
    gives none."""
    missing: tuple[int, ...]
    """Page numbers named by the numbering that did not arrive. Empty when the numbering
    shows no gap, or there is none."""
    why: str = ""

    @property
    def gap(self) -> bool:
        return bool(self.missing) or (self.declared is not None and self.declared > self.received)


def missing_pages(pages: Sequence[str]) -> PageGap:
    """A gap in a fax's pages: the cover sheet's count or a "page X of Y" numbering says
    more pages than arrived, or a number in the numbering is not there.

    Several numberings on one fax (a fax machine's header beside the document's own) are
    read as one: each "of Y" is its own run, and a run counts only when two or more of its
    pages arrived or its total is above what arrived."""
    received = len(pages)
    runs: dict[int, set[int]] = {}
    for text in pages:
        for match in _PAGE_OF.finditer(text):
            number, total = int(match.group(1)), int(match.group(2))
            if 1 <= number <= total <= 500:
                runs.setdefault(total, set()).add(number)
    declared: int | None = None
    missing: set[int] = set()
    reasons: list[str] = []
    for total, seen in sorted(runs.items()):
        declared = max(declared or 0, total)
        if total > received:
            reasons.append(f"The pages are numbered up to {total}, but {received} arrived.")
        gaps = sorted(set(range(1, total + 1)) - seen)
        if gaps and (len(seen) > 1 or total > received):
            missing.update(gaps)
    if pages:
        match = _COVER_COUNT.search(pages[0])
        if match is not None:
            count = int(match.group(1))
            if 1 <= count <= 500:
                declared = max(declared or 0, count)
                if count > received:
                    reasons.append(f"The cover sheet says {count} pages, but {received} arrived.")
    if missing and not reasons:
        reasons.append(
            f"Page{'s' if len(missing) != 1 else ''} {', '.join(str(n) for n in sorted(missing))}"
            " of the numbering did not arrive."
        )
    gap = PageGap(received, declared, tuple(sorted(missing)), " ".join(reasons))
    return gap if gap.gap else PageGap(received, declared, ())


# ---- referral source ----------------------------------------------------------------------

_DIGITS = re.compile(r"\d")


def phone_digits(text: str) -> str:
    """The last ten digits of a number written any way: "+1 (555) 010-2000" is 5550102000.
    Empty when there are fewer than ten digits."""
    digits = "".join(_DIGITS.findall(text))
    return digits[-10:] if len(digits) >= 10 else ""


@dataclass(frozen=True, slots=True)
class KnownSender:
    """A doctor or facility in the client's directory, as a referral source."""

    id: UUID
    label: str
    kind: Literal["doctor", "facility"]
    fax: str = ""
    phone: str = ""


@dataclass(frozen=True, slots=True)
class ReferralSource:
    id: UUID | None
    label: str
    kind: str
    """`doctor` or `facility`; empty when the sender is not in the directory."""
    matched_by: Literal["fax", "phone", ""]
    sender: str
    """The sending number or address as the fax gave it."""

    @property
    def known(self) -> bool:
        return self.id is not None


def referral_source(sender: str, directory: Sequence[KnownSender]) -> ReferralSource:
    """Who sent the referral: the directory's doctor or facility whose fax number (first)
    or phone number is the sender's number. Two that both match say nothing: a person
    picks. A sender that is not a number (an email address) is kept as it came."""
    number = phone_digits(sender)
    kept = " ".join(sender.split())[:320]
    if number:
        for by in ("fax", "phone"):
            found = [
                entry
                for entry in directory
                if phone_digits(entry.fax if by == "fax" else entry.phone) == number
            ]
            if len({entry.id for entry in found}) == 1:
                entry = found[0]
                return ReferralSource(entry.id, entry.label, entry.kind, by, kept)  # type: ignore[arg-type]
            if found:
                break
    return ReferralSource(None, "", "", "", kept)


# ---- native text layer --------------------------------------------------------------------

NATIVE_MIN_CHARS = 40
"""A page's text layer with fewer letters than this is not reliable (likely a scan)."""
NATIVE_WORD_SHARE = 0.7
"""The share of tokens that must look like words for the layer to be reliable."""
_TOKEN = re.compile(r"\S+")
_LOOKS_LIKE_WORD = re.compile(
    r"^[\W_]*[A-Za-z][A-Za-z'\-]*[\W_]*$|^[\W_]*[\d][\d/\-.,:$%()]*[\W_]*$"
)


def native_text_reliable(pages: Sequence[str], page_count: int) -> tuple[bool, str]:
    """Whether a PDF's own text layer can stand in for reading the page pictures: a layer
    for every page, each with enough letters, mostly real words and numbers (not the
    broken glyphs a bad layer gives). The reason, in plain words."""
    if not pages or len(pages) != page_count:
        return False, "The file has no text layer for every page."
    for number, text in enumerate(pages, start=1):
        letters = sum(1 for ch in text if ch.isalpha())
        if letters < NATIVE_MIN_CHARS:
            return False, f"Page {number} has no usable text layer (a scan)."
        tokens = _TOKEN.findall(text)
        good = sum(1 for token in tokens if _LOOKS_LIKE_WORD.match(token))
        if not tokens or good / len(tokens) < NATIVE_WORD_SHARE:
            return False, f"Page {number}'s text layer is mostly not words."
        if "�" in text:
            return False, f"Page {number}'s text layer has characters that did not decode."
    return True, "Every page has a clean text layer."


# ---- the flags of one fax ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DocumentFlags:
    """What Intake noticed on one fax. Kept beside the fax (`intake_fax_flags`)."""

    fax_id: UUID
    urgent_words: tuple[str, ...] = ()
    handwriting: bool = False
    handwriting_share: float = 0.0
    language: str = ""
    pages: PageGap = field(default_factory=lambda: PageGap(0, None, ()))
    referral: ReferralSource | None = None
    native_text: bool = False
    """The PDF's own text layer was used instead of reading the page pictures."""
    cleanup: str = ""
    """What the image clean-up did before the reading, in plain words; empty: nothing."""
    unreadable: str = ""
    """Why the fax could not be read, when it could not."""

    @property
    def urgent(self) -> bool:
        return bool(self.urgent_words)

    @property
    def foreign(self) -> bool:
        """Not in English, when the language is known."""
        return bool(self.language) and self.language != "en"

    def warnings(self) -> tuple[str, ...]:
        """Each flag a person should see, in plain words."""
        found: list[str] = []
        if self.unreadable:
            found.append(f"Could not be read: {self.unreadable}")
        if self.urgent:
            found.append(f"Marked urgent ({', '.join(self.urgent_words)}).")
        if self.pages.gap:
            found.append(self.pages.why or "Pages may be missing.")
        if self.handwriting:
            found.append(
                f"Looks handwritten ({round(self.handwriting_share * 100)}% of lines read "
                "with a low score): confirm the values."
            )
        if self.foreign:
            found.append(f"Not in English: {LANGUAGE_LABEL.get(self.language, self.language)}.")
        if self.referral is not None and not self.referral.known and self.referral.sender:
            found.append("The sender is not in your directory.")
        return tuple(found)


def flags_json(flags: DocumentFlags) -> dict[str, Any]:
    referral = flags.referral
    return {
        "urgent_words": list(flags.urgent_words),
        "handwriting": flags.handwriting,
        "handwriting_share": flags.handwriting_share,
        "language": flags.language,
        "received": flags.pages.received,
        "declared": flags.pages.declared,
        "missing": list(flags.pages.missing),
        "pages_why": flags.pages.why,
        "referral": (
            {
                "id": str(referral.id) if referral.id else None,
                "label": referral.label,
                "kind": referral.kind,
                "matched_by": referral.matched_by,
                "sender": referral.sender,
            }
            if referral is not None
            else None
        ),
        "native_text": flags.native_text,
        "cleanup": flags.cleanup,
        "unreadable": flags.unreadable,
    }


def flags_of(fax_id: UUID, data: Mapping[str, Any]) -> DocumentFlags:
    referral = data.get("referral")
    source: ReferralSource | None = None
    if isinstance(referral, Mapping):
        found: Mapping[str, Any] = referral  # pyright: ignore[reportUnknownVariableType]
        raw_id = found.get("id")
        by = str(found.get("matched_by") or "")
        source = ReferralSource(
            UUID(str(raw_id)) if raw_id else None,
            str(found.get("label") or ""),
            str(found.get("kind") or ""),
            by if by in ("fax", "phone") else "",  # type: ignore[arg-type]
            str(found.get("sender") or ""),
        )
    declared = data.get("declared")
    return DocumentFlags(
        fax_id=fax_id,
        urgent_words=tuple(str(word) for word in data.get("urgent_words") or ()),
        handwriting=data.get("handwriting") is True,
        handwriting_share=float(data.get("handwriting_share") or 0.0),
        language=str(data.get("language") or ""),
        pages=PageGap(
            int(data.get("received") or 0),
            int(declared) if isinstance(declared, int) else None,
            tuple(int(n) for n in data.get("missing") or ()),
            str(data.get("pages_why") or ""),
        ),
        referral=source,
        native_text=data.get("native_text") is True,
        cleanup=str(data.get("cleanup") or ""),
        unreadable=str(data.get("unreadable") or ""),
    )


def read_flags(
    fax_id: UUID,
    pages: Sequence[Sequence[tuple[str, float | None]]],
    *,
    sender: str,
    directory: Sequence[KnownSender],
    native_text: bool = False,
    cleanup: str = "",
) -> DocumentFlags:
    """Every flag of a fax from its pages' lines (text and the reader's score)."""
    texts = ["\n".join(text for text, _score in page) for page in pages]
    shown, share = handwriting(score for page in pages for _text, score in page)
    return DocumentFlags(
        fax_id=fax_id,
        urgent_words=urgency(texts),
        handwriting=shown,
        handwriting_share=share,
        language=language(texts),
        pages=missing_pages(texts),
        referral=referral_source(sender, directory),
        native_text=native_text,
        cleanup=cleanup,
    )
