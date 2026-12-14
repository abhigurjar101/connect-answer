"""Invariant: no lost update (platform base (b)).

Rule: a `Versioned` row carries a UUID `concurrency_token` that changes on every UPDATE. A save
with a stale token is rejected: `expect_token` raises ConflictError, and a flush of a row another
session already changed raises StaleDataError. Needs CONNECT_TEST_DATABASE_URL.
"""

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import String
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.orm.exc import StaleDataError

from connect.platform.common.errors import ConflictError
from connect.platform.common.ids import new_id
from connect.platform.persistence.concurrency import Versioned, expect_token


class _Base(DeclarativeBase):
    pass


class _Widget(Versioned, _Base):
    __tablename__ = "zz_concurrency_widget"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(40))


@pytest.fixture
def widget_id(admin_engine: Engine) -> Iterator[uuid.UUID]:
    _Base.metadata.create_all(admin_engine)
    try:
        with Session(admin_engine) as s:
            row = _Widget(name="first")
            s.add(row)
            s.commit()
            yield row.id
    finally:
        _Base.metadata.drop_all(admin_engine)


def _save(engine: Engine, widget_id: uuid.UUID, token: uuid.UUID, name: str) -> None:
    with Session(engine) as s:
        row = s.get_one(_Widget, widget_id)
        expect_token(row, token)
        row.name = name
        s.commit()


def test_save_with_current_token_changes_it_and_stale_token_is_rejected(
    admin_engine: Engine, widget_id: uuid.UUID
):
    with Session(admin_engine) as s:
        old = s.get_one(_Widget, widget_id).concurrency_token
    assert old.version == 7

    _save(admin_engine, widget_id, old, "second")
    with Session(admin_engine) as s:
        row = s.get_one(_Widget, widget_id)
        assert row.name == "second"
        assert row.concurrency_token != old

    with pytest.raises(ConflictError):
        _save(admin_engine, widget_id, old, "third")
    with Session(admin_engine) as s:
        assert s.get_one(_Widget, widget_id).name == "second"


def test_two_sessions_updating_the_same_row_raise_stale_data_error(
    admin_engine: Engine, widget_id: uuid.UUID
):
    with Session(admin_engine) as one, Session(admin_engine) as two:
        a = one.get_one(_Widget, widget_id)
        b = two.get_one(_Widget, widget_id)
        a.name = "from one"
        one.commit()
        b.name = "from two"
        with pytest.raises(StaleDataError):
            two.flush()
    with Session(admin_engine) as s:
        assert s.get_one(_Widget, widget_id).name == "from one"
