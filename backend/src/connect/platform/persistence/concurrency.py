"""Optimistic concurrency for mutable roots (platform base (b)).

A `Versioned` row carries `concurrency_token`, a new UUID on every write. SQLAlchemy adds
`WHERE concurrency_token = :old` to each UPDATE and DELETE, so a row another session changed
first fails with StaleDataError (the API answers 409). Routes call `expect_token` with the token
the browser read, so a user editing an old copy gets 409 before anything is written.

Only ORM writes are checked: an UPDATE written as raw SQL must compare and set the token itself.
"""

from typing import Any
from uuid import UUID

from sqlalchemy import Uuid
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from connect.platform.common.errors import ConflictError
from connect.platform.common.ids import new_id


class Versioned:
    concurrency_token: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)

    @declared_attr.directive
    def __mapper_args__(cls) -> dict[str, Any]:
        return {
            "version_id_col": cls.concurrency_token,
            "version_id_generator": lambda _old: new_id(),
        }


def expect_token(row: Versioned, token: UUID) -> None:
    if token != row.concurrency_token:
        raise ConflictError("someone else changed this; reload it and try again")
