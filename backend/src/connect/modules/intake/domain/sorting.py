"""Checking how a fax's pages were sorted, and splitting it by patient identity.

A sorter (a model, or keywords) proposes what each page is. Code then checks the answer:
every page once, page numbers in range, a kind it knows. A second sorter may cross-check
the first. A fax is split into patients by who each page names (the name and the birth
date, normalised), never by a line of text alone. Anything code is not sure of goes to a
person before an order is made; nothing is ever split or merged silently.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from connect.modules.intake.domain.fields import dates_in, words
from connect.modules.intake.domain.pages import page_list

_NAME_LABEL = re.compile(
    r"^\s*(?:patient(?:'s)?\s*(?:full\s*)?name|patient|name)\s*:\s*(.+?)(?:\s{2,}|$)", re.I
)
_DOB_LABEL = re.compile(
    r"(?:^|\s{2,})(?:dob|d\.o\.b\.?|date\s+of\s+birth|birth\s*date)\s*:\s*(.+?)(?:\s{2,}|$)",
    re.I,
)
_TITLES = frozenset({"mr", "mrs", "ms", "miss", "dr", "jr", "sr"})


@dataclass(frozen=True, slots=True)
class PageIdentity:
    """Who one page names. Either part may be empty."""

    name: str = ""
    """The name as one key: lower case, without titles, its words in order of the
    alphabet, so "Sampleton, Testa" and "Testa Sampleton" are the same."""
    birth_date: str = ""
    """ISO date."""

    @property
    def full(self) -> bool:
        return bool(self.name and self.birth_date)

    @property
    def empty(self) -> bool:
        return not self.name and not self.birth_date


def name_key(name: str) -> str:
    tokens = [t for t in words(name.replace(",", " ")).split() if t not in _TITLES]
    return " ".join(sorted(tokens))


def identity_of(name: str, birth_date: str, page_text: str) -> PageIdentity:
    """What a sorter said a page names, kept only where the page proves it: every word of
    the name is on the page, and the birth date is a date written on it."""
    text_words = set(words(page_text.replace(",", " ")).split())
    key = name_key(name)
    kept_name = key if key and all(word in text_words for word in key.split()) else ""
    found = dates_in(birth_date)
    day = found[0] if len(found) == 1 else ""
    kept_day = day if day and day in dates_in(page_text) else ""
    return PageIdentity(kept_name, kept_day)


def identity_from_lines(lines: Sequence[str]) -> PageIdentity:
    """Who a page names, from labelled lines such as "Patient: ..." and "DOB: ...". Both
    parts are normalised; a page with two different names or birth dates names no one."""
    names: set[str] = set()
    days: set[str] = set()
    for line in lines:
        named = _NAME_LABEL.match(line)
        if named:
            key = name_key(named[1])
            if key:
                names.add(key)
        for born in _DOB_LABEL.finditer(line):
            found = dates_in(born[1])
            if len(found) == 1:
                days.add(found[0])
    return PageIdentity(
        next(iter(names)) if len(names) == 1 else "",
        next(iter(days)) if len(days) == 1 else "",
    )


def check_pages(
    pages: Sequence[tuple[int, str]], page_count: int, kinds: Sequence[str]
) -> tuple[str, ...]:
    """What is wrong with a sorter's answer: a page out of range, a page missing or named
    twice, a kind that is not known. Empty when the answer is sound."""
    problems: list[str] = []
    numbers = [page for page, _kind in pages]
    outside = sorted({page for page in numbers if not 1 <= page <= page_count})
    if outside:
        problems.append(f"The sorter named {page_list(outside)}, which the fax does not have.")
    twice = sorted({page for page in numbers if numbers.count(page) > 1 and page >= 1})
    if twice:
        problems.append(f"The sorter gave {page_list(twice)} more than once.")
    missing = sorted(set(range(1, page_count + 1)) - set(numbers))
    if missing:
        problems.append(f"The sorter left out {page_list(missing)}.")
    unknown = sorted({page for page, kind in pages if kind not in kinds})
    if unknown:
        problems.append(
            f"The sorter gave {page_list(unknown)} a kind of document it does not know."
        )
    return tuple(problems)


def disagreements(
    first: Sequence[tuple[int, str]], second: Sequence[tuple[int, str, bool]]
) -> tuple[str, ...]:
    """Pages the cross-check sorted as another kind, where it was sure (by the page's
    heading). Where the cross-check was not sure, it does not count against the first."""
    by_page = {page: kind for page, kind in first}
    differ = sorted(
        page for page, kind, sure in second if sure and page in by_page and by_page[page] != kind
    )
    if not differ:
        return ()
    return (f"The two ways of sorting disagree on {page_list(differ)}.",)


@dataclass(frozen=True, slots=True)
class Split:
    patients: tuple[int, ...]
    """For each page in order, the patient it goes with: 1 for the first, and so on."""
    doubts: tuple[str, ...]
    """Why a person must check the split. Empty when code is sure."""


def split_by_identity(identities: Sequence[PageIdentity], kinds: Sequence[str]) -> Split:
    """The patient of each page, by who the pages name.

    A page that names a patient by name and birth date goes with that patient. A page with
    only a name or only a birth date goes with the one patient it matches. A page that
    names no one goes with the page before it; a cover sheet with the first patient. When
    the fax names more than one patient, every page that could go either way is a doubt,
    and so are one name with two birth dates and one birth date with two names."""
    people: list[PageIdentity] = []
    for identity in identities:
        if identity.full and identity not in people:
            people.append(identity)
    if not people:
        # No page names a patient in full: group by name alone, or treat as one patient.
        names: list[str] = []
        for identity in identities:
            if identity.name and identity.name not in names:
                names.append(identity.name)
        people = [PageIdentity(name, "") for name in names]
    doubts: list[str] = []
    by_name: dict[str, list[int]] = {}
    by_day: dict[str, list[int]] = {}
    for at, person in enumerate(people):
        by_name.setdefault(person.name, []).append(at)
        if person.birth_date:
            by_day.setdefault(person.birth_date, []).append(at)
    if any(len(found) > 1 for found in by_name.values()):
        doubts.append("One name appears with two different birth dates.")
    if any(len(found) > 1 for found in by_day.values()):
        doubts.append("One birth date appears with two different names.")
    many = len(people) > 1
    patients: list[int] = []
    unplaced: list[int] = []
    previous = 1
    for number, (identity, kind) in enumerate(zip(identities, kinds, strict=True), start=1):
        if kind == "cover_sheet":
            patients.append(1)
            continue
        chosen: int | None = None
        if identity in people:
            chosen = people.index(identity) + 1
        elif identity.name and len(by_name.get(identity.name, [])) == 1:
            chosen = by_name[identity.name][0] + 1
        elif identity.birth_date and len(by_day.get(identity.birth_date, [])) == 1:
            chosen = by_day[identity.birth_date][0] + 1
        if chosen is None:
            chosen = previous
            if many:
                unplaced.append(number)
        patients.append(chosen)
        previous = chosen
    if unplaced:
        doubts.append(
            f"The fax names {len(people)} patients and {page_list(unplaced)} could belong to "
            "either. Each was put with the page before it."
        )
    return Split(tuple(patients), tuple(doubts))
