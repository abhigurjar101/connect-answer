"""A contact's language and how they prefer to be reached are kept as chosen from the
organization's lists (feature audit 2026-12-07, wave 3 verification: the catalog's
"language preference" and "communication preferences" items). Invented data only."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from connect.modules.contacts.domain.lists import DEFAULT_LISTS
from connect.modules.contacts.domain.people import Person, clean_person
from connect.modules.reference.domain.lists import ListDef, options_from
from connect.platform.common.errors import ValidationError

NOW = datetime(2026, 12, 7, tzinfo=UTC)
TODAY = date(2026, 12, 7)
LISTS = (
    *DEFAULT_LISTS,
    ListDef("intake", "address_type", "Address type", "Patient", options_from("P=Primary")),
    ListDef("intake", "language", "Language", "Patient", options_from("EN=English; ES=Spanish")),
    ListDef(
        "intake", "contact_method", "Method", "Patient", options_from("TEXT=Text; EMAIL=Email")
    ),
)


def _person(**changes: object) -> Person:
    person = Person(UUID(int=1), UUID(int=2), "Testa", "Sampleton", NOW, NOW, dob="1950-01-02")
    return replace(person, **changes)  # pyright: ignore[reportArgumentType]


def test_the_language_and_the_ways_to_reach_are_kept_as_chosen() -> None:
    kept = clean_person(
        _person(
            language="ES",
            contact_methods=("EMAIL", "TEXT", "EMAIL"),
            mobile="5550100199",
            email="testa@example.test",
        ),
        LISTS,
        TODAY,
    )
    assert kept.language == "ES"
    assert kept.contact_methods == ("EMAIL", "TEXT")


def test_a_language_or_a_way_off_the_list_is_refused() -> None:
    with pytest.raises(ValidationError, match="the language"):
        clean_person(_person(language="XX"), LISTS, TODAY)
    with pytest.raises(ValidationError, match="the contact method"):
        clean_person(_person(contact_methods=("PIGEON",)), LISTS, TODAY)
