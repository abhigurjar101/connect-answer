"""Running the three Alembic lines: control_plane, platform and tenant (blueprint 03 §2).

Alembic is configured in memory, so the location of `database/` comes from
`CONNECT_MIGRATIONS_ROOT` or the repository layout, and a `%` in the path (which breaks the
`.ini` interpolation) does not matter. Migrations never run on host start.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, pool

Line = Literal["control_plane", "platform", "tenant"]
LINES: tuple[Line, ...] = ("control_plane", "platform", "tenant")


def database_root() -> Path:
    configured = os.environ.get("CONNECT_MIGRATIONS_ROOT", "")
    if configured:
        return Path(configured)
    # backend/src/connect/platform/persistence/migrations.py → the repository root.
    return Path(__file__).resolve().parents[5] / "database"


def _escaped(value: str) -> str:
    return value.replace("%", "%%")


def config_for(line: Line, url: str) -> Config:
    config = Config()
    config.set_main_option("script_location", _escaped(str(database_root() / line / "migrations")))
    config.set_main_option("sqlalchemy.url", _escaped(url))
    return config


def upgrade(line: Line, url: str, revision: str = "head") -> None:
    command.upgrade(config_for(line, url), revision)


def head(line: Line) -> str:
    script = ScriptDirectory.from_config(config_for(line, "postgresql+psycopg://unused/unused"))
    found = script.get_current_head()
    if found is None:
        raise RuntimeError(f"the {line} line has no revisions")
    return found


def current(url: str) -> str:
    """The revision a database is at, or "" when it has none."""
    engine = create_engine(url, poolclass=pool.NullPool)
    try:
        with engine.connect() as connection:
            return MigrationContext.configure(connection).get_current_revision() or ""
    finally:
        engine.dispose()
