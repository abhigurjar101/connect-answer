"""The organization whose work is being done right now, for what is counted per organization.

`Databases.tenant` sets it for as long as a session on that organization's own database is
open, so code running inside (an AI employee's model call, in the same task or a thread
started from it) can say whose work it was without being told. It is never an authority:
access is checked against the principal, as always. Outside any tenant session it is None
(the public website, staff work).
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import UUID

_current: ContextVar[UUID | None] = ContextVar("connect_current_tenant", default=None)


def current_tenant() -> UUID | None:
    return _current.get()


@contextmanager
def working_for(tenant_id: UUID | None) -> Generator[None]:
    """Name the organization for the work inside the block."""
    token = _current.set(tenant_id)
    try:
        yield
    finally:
        try:
            _current.reset(token)
        except ValueError:
            # Left from another context (a generator closed elsewhere): nothing to undo.
            _current.set(None)
