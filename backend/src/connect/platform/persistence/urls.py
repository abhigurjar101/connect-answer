"""Database addresses for the async driver (blueprint 02 §2.2, 17 §4.1).

Settings keep libpq-style `postgresql+psycopg://` URLs, which migrations (Alembic, sync)
use as they are. Running hosts use asyncpg: same address, `postgresql+asyncpg://`, with the
psycopg-only query options turned into asyncpg connect arguments.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from sqlalchemy.engine import URL, make_url

# Options psycopg reads from the URL that asyncpg does not take there.
_DROPPED = ("connect_timeout", "options", "application_name")


def async_url(url: str) -> tuple[URL, dict[str, Any]]:
    """The asyncpg URL and the connect arguments for it."""
    found = make_url(url)
    query = dict(found.query)
    connect_args: dict[str, Any] = {
        # Session time zone; asyncpg sets it as a server setting at connect.
        "server_settings": {"timezone": "utc"},
        # Behind PgBouncer in transaction mode prepared statements need unique names
        # (blueprint 17 §4.1); harmless on a direct connection.
        "prepared_statement_name_func": lambda: f"__ng_{uuid4().hex}__",
        "command_timeout": 20,
    }
    timeout = query.get("connect_timeout")
    if isinstance(timeout, str) and timeout.isdigit():
        connect_args["timeout"] = int(timeout)
    sslmode = query.get("sslmode")
    if isinstance(sslmode, str) and sslmode not in ("disable", "allow", "prefer"):
        connect_args["ssl"] = "verify-full" if sslmode == "verify-full" else "require"
    for name in (*_DROPPED, "sslmode"):
        query.pop(name, None)
    return found.set(drivername="postgresql+asyncpg", query=query), connect_args
