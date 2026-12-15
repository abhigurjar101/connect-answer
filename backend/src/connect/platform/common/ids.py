"""Identifier helpers."""

from uuid import UUID, uuid7


def new_id() -> UUID:
    # Version 7: time-ordered, so new rows land at the end of the primary key index.
    return uuid7()
