"""A corrected order turned into an anonymised test case for the reading evaluation.

Only the text is kept: the lines of each page, where each sits, and the values a person
settled. The page images are not kept. Blacking out words on a scan safely needs every
word's box to be right, and handwriting or a stamp the reader missed would leak; a text
case can be checked completely, an image cannot.

Each patient identifier is replaced by an invented one in the same shape (letters for
letters, digits for digits, separators kept), every date is moved by the same number of
days, every other long run of digits is replaced, and email addresses are replaced. The
labels and the layout stay, because that is what the readers learn from. After replacing,
code checks that no original identifier is left anywhere; if one is, nothing is kept.
"""

from __future__ import annotations

import random
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.fields import BY_NAME, dates_in, normalise
from connect.platform.common.errors import ValidationError

NAME_FIELDS = ("patient_first_name", "patient_last_name")
SHAPE_FIELDS = ("member_id", "group_number", "patient_zip", "patient_phone")
"""Identifiers replaced character by character in the same shape."""
TEXT_FIELDS = ("patient_address", "patient_city")
DATE_FIELDS = frozenset(name for name, spec in BY_NAME.items() if spec.kind == "date")
IDENTIFIERS = (*NAME_FIELDS, *SHAPE_FIELDS, *TEXT_FIELDS, "patient_dob")

_FIRST = ("Testa", "Jordan", "Riley", "Casey", "Devon", "Morgan", "Avery", "Quinn")
_LAST = ("Sampleton", "Mockwell", "Fixture", "Specimen", "Tryout", "Exampleton", "Dummyfield")
_CITIES = ("Faketown", "Mocksville", "Sampleburg", "Testford")
_STREETS = ("Example Street", "Placeholder Ave", "Sample Road", "Mock Lane")

_MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
_NUMERIC = re.compile(r"(?<!\d)(\d{1,2})([/\-.])(\d{1,2})\2(\d{4}|\d{2})(?!\d)")
_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")
_WORDS = re.compile(r"\b([A-Za-z]{3,9})(\.?\s+)(\d{1,2})((?:st|nd|rd|th)?,?\s+)(\d{4})\b")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_LONG_DIGITS = re.compile(r"\d{6,}")
_SEPARATORS = r"[\s\-().#]{0,2}"


@dataclass(frozen=True, slots=True)
class TextLine:
    text: str
    box: tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class TextPage:
    number: int
    lines: tuple[TextLine, ...]


class _Faker:
    """Invented values, the same for the same case."""

    def __init__(self, seed: str) -> None:
        self._random = random.Random(seed)
        self.days = self._random.randint(40, 300)
        self._names: dict[str, str] = {}
        self._shapes: dict[str, str] = {}

    def name(self, original: str, first: bool) -> str:
        key = original.casefold()
        if key not in self._names:
            pool = [name for name in (_FIRST if first else _LAST) if name.casefold() != key]
            self._names[key] = self._random.choice(pool)
        return self._names[key]

    def shape(self, original: str) -> str:
        """Same shape: a letter for each letter, a digit for each digit."""
        if original not in self._shapes:
            made: list[str] = []
            for char in original:
                if char.isdigit():
                    made.append(str(self._random.randint(0, 9)))
                elif char.isalpha():
                    made.append(chr(ord("A") + self._random.randint(0, 25)))
                else:
                    made.append(char)
            self._shapes[original] = "".join(made)
        return self._shapes[original]

    def phone(self, original: str) -> str:
        if original not in self._shapes:
            self._shapes[original] = "555010" + "".join(
                str(self._random.randint(0, 9)) for _ in range(4)
            )
        return self._shapes[original]

    def digits(self, length: int) -> str:
        return "".join(str(self._random.randint(0, 9)) for _ in range(length))

    def pick(self, options: Sequence[str], original: str = "") -> str:
        """One of the options, never the original itself."""
        return self._random.choice(
            [option for option in options if option.casefold() not in original.casefold()]
        )


def _shift(when: date, days: int) -> date:
    return when + timedelta(days=days)


def _dates(text: str, days: int) -> str:
    def iso(match: re.Match[str]) -> str:
        try:
            moved = _shift(date(int(match[1]), int(match[2]), int(match[3])), days)
        except ValueError:
            return match[0]
        return moved.isoformat()

    def numeric(match: re.Match[str]) -> str:
        year = int(match[4])
        short = len(match[4]) == 2
        try:
            moved = _shift(date(1900 + year if short else year, int(match[1]), int(match[3])), days)
        except ValueError:
            return match[0]
        shown = f"{moved.year % 100:02d}" if short else str(moved.year)
        sep = match[2]
        month = f"{moved.month:02d}" if len(match[1]) == 2 else str(moved.month)
        day = f"{moved.day:02d}" if len(match[3]) == 2 else str(moved.day)
        return f"{month}{sep}{day}{sep}{shown}"

    def words(match: re.Match[str]) -> str:
        month = next(
            (
                number
                for number, name in enumerate(_MONTH_NAMES, start=1)
                if name.casefold().startswith(match[1].casefold()[:3])
            ),
            None,
        )
        if month is None:
            return match[0]
        try:
            moved = _shift(date(int(match[5]), month, int(match[3])), days)
        except ValueError:
            return match[0]
        name = _MONTH_NAMES[moved.month - 1]
        shown = name[:3] if len(match[1]) <= 4 else name
        return f"{shown}{match[2]}{moved.day}{match[4]}{moved.year}"

    text = _ISO.sub(iso, text)
    text = _NUMERIC.sub(numeric, text)
    return _WORDS.sub(words, text)


def _shaped(text: str, original: str, made: str) -> str:
    """Replace each written form of an identifier (with or without separators) by the
    invented one, character by character, keeping the separators as written."""
    wanted = re.sub(r"[^A-Z0-9]", "", original.upper())
    if len(wanted) < 3:
        return text
    plain = re.sub(r"[^A-Z0-9]", "", made.upper())
    pattern = re.compile(
        r"(?<![A-Za-z0-9])"
        + _SEPARATORS.join(re.escape(char) for char in wanted)
        + r"(?![A-Za-z0-9])",
        re.IGNORECASE,
    )

    def swap(match: re.Match[str]) -> str:
        out: list[str] = []
        at = 0
        for char in match[0]:
            if char.isalnum() and at < len(plain):
                out.append(plain[at])
                at += 1
            else:
                out.append(char)
        return "".join(out)

    return pattern.sub(swap, text)


def _word(text: str, original: str, made: str) -> str:
    if len(original) < 2:
        return text
    pattern = re.compile(r"(?<![A-Za-z])" + re.escape(original) + r"(?![A-Za-z])", re.IGNORECASE)

    def swap(match: re.Match[str]) -> str:
        return made.upper() if match[0].isupper() and len(match[0]) > 1 else made

    return pattern.sub(swap, text)


def _final(case: Case) -> dict[str, list[tuple[str, str]]]:
    """Each field's settled values, as (written, normalised): a person's where they set
    one, else the AI's."""
    found: dict[str, list[tuple[str, str]]] = {}
    people = {item.name for item in case.values if item.source == "person"}
    for item in case.values:
        if item.name in people and item.source != "person":
            continue
        found.setdefault(item.name, []).append((item.raw or item.value, item.value))
    return found


@dataclass(frozen=True, slots=True)
class Anonymised:
    name: str
    pages: tuple[TextPage, ...]
    expected: Mapping[str, tuple[str, ...]]


def anonymise(case: Case, pages: Sequence[TextPage], npis: Iterable[str] = ()) -> Anonymised:
    """The case's pages and settled values with every patient identifier replaced.
    Raises when an identifier would be left, so nothing unsafe is kept."""
    faker = _Faker(str(case.id))
    final = _final(case)
    keep_digits = {re.sub(r"\D", "", npi) for npi in npis if npi}
    keep_digits |= {
        value
        for name in ("physician_npi", "facility_npi", "pcp_npi")
        for _w, value in final.get(name, [])
    }
    swaps: list[tuple[str, str, str]] = []  # (how, original, made)
    expected: dict[str, tuple[str, ...]] = {}
    for name, values in final.items():
        made_values: list[str] = []
        for written, value in values:
            if name in NAME_FIELDS:
                tokens = [token for token in re.split(r"[\s,]+", written) if token]
                made = " ".join(faker.name(token, name == NAME_FIELDS[0]) for token in tokens)
                for token, new in zip(tokens, made.split(" "), strict=True):
                    swaps.append(("word", token, new))
                made_values.append(made)
            elif name == "patient_phone":
                made = faker.phone(value)
                swaps.append(("shape", value, made))
                made_values.append(made)
            elif name in SHAPE_FIELDS:
                made = faker.shape(value)
                swaps.append(("shape", written, faker.shape(written)))
                swaps.append(("shape", value, made))
                made_values.append(made)
            elif name == "patient_address":
                made = f"{faker.digits(3)} {faker.pick(_STREETS, written)}"
                swaps.append(("text", written, made))
                made_values.append(made)
            elif name == "patient_city":
                made = faker.pick(_CITIES, written)
                swaps.append(("text", written, made))
                made_values.append(made)
            elif name in DATE_FIELDS:
                try:
                    moved = _shift(date.fromisoformat(value), faker.days)
                except ValueError:
                    continue
                made_values.append(moved.isoformat())
            else:
                made_values.append(written)
        if made_values:
            expected[name] = tuple(made_values)
    # Longer originals first, so "Main Street 12" goes before "12".
    swaps.sort(key=lambda swap: len(swap[1]), reverse=True)

    def clean(text: str) -> str:
        for how, original, made in swaps:
            if how == "word":
                text = _word(text, original, made)
            elif how == "shape":
                text = _shaped(text, original, made)
            elif original.strip():
                text = re.compile(re.escape(original.strip()), re.IGNORECASE).sub(made, text)
        text = _dates(text, faker.days)
        text = _EMAIL.sub("person@example.test", text)
        return _LONG_DIGITS.sub(
            lambda match: match[0] if match[0] in keep_digits else faker.digits(len(match[0])),
            text,
        )

    cleaned = tuple(
        TextPage(page.number, tuple(TextLine(clean(line.text), line.box) for line in page.lines))
        for page in pages
    )
    left = leftovers(case, cleaned)
    if left:
        raise ValidationError(
            "This order could not be made anonymous safely: "
            f"{', '.join(sorted(left))} would still be on the page. Nothing was kept."
        )
    return Anonymised(name=f"from-{case.number.lower()}", pages=cleaned, expected=expected)


def leftovers(case: Case, pages: Iterable[TextPage]) -> set[str]:
    """The patient identifier fields whose original value is still somewhere on the pages."""
    text = "\n".join(line.text for page in pages for line in page.lines)
    alnum = re.sub(r"[^A-Z0-9]", "", text.upper())
    words = set(re.findall(r"[a-z]+", text.casefold()))
    found: set[str] = set()
    for item in case.values:
        if item.name not in IDENTIFIERS:
            continue
        for value in {item.value, item.raw}:
            if not value:
                continue
            if item.name in NAME_FIELDS:
                if any(len(t) > 1 and t in words for t in re.findall(r"[a-z]+", value.casefold())):
                    found.add(item.name)
            elif item.name == "patient_dob":
                if normalise("date", value) and normalise("date", value) in _iso_dates(text):
                    found.add(item.name)
            else:
                plain = re.sub(r"[^A-Z0-9]", "", value.upper())
                if len(plain) >= 4 and plain in alnum:
                    found.add(item.name)
    return found


def _iso_dates(text: str) -> set[str]:
    return set(dates_in(text))


def stored(anonymised: Anonymised) -> dict[str, Any]:
    """The test case as kept, in the shape the evaluation harness loads
    (`connect.ai.evaluations.intake_golden.from_stored`)."""
    return {
        "name": anonymised.name,
        "text_only": True,
        "pages": [
            {"n": page.number, "l": [[line.text, *line.box] for line in page.lines]}
            for page in anonymised.pages
        ],
        "expected": {name: list(values) for name, values in anonymised.expected.items()},
    }
