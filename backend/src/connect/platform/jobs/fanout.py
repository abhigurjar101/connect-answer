"""One job's pass over organizations, and what its run is recorded as.

A recurring job that works in each organization's own database goes through
`each_tenant`: one organization failing is logged and counted, and the others go on. The
pass comes back as a `TenantPass`, and the scheduler records the run from it:

- every organization done (or none to do): `succeeded`;
- some failed: `partial`;
- every organization tried failed: `failed`.

Each failed organization is kept as its id and the error's type name (and its cause's)
only, never the message (it can carry a patient's details). A failed organization is
simply tried again on the job's next pass; nothing else remembers it.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Generator, Iterable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

import structlog

log = structlog.get_logger()

RunState = Literal["succeeded", "partial", "failed"]


@dataclass(frozen=True, slots=True)
class PassScope:
    """Which organizations a run may work in: staff switched the job off for `skip`, and a
    run started by a person for one organization has `only` that one."""

    skip: frozenset[UUID] = frozenset()
    only: frozenset[UUID] | None = None

    def allows(self, tenant_id: UUID) -> bool:
        if tenant_id in self.skip:
            return False
        return self.only is None or tenant_id in self.only


_scope: ContextVar[PassScope | None] = ContextVar("connect_job_pass_scope", default=None)


@contextmanager
def pass_scope(scope: PassScope) -> Generator[None]:
    """The scheduler sets this around a run; `each_tenant` follows it."""
    token = _scope.set(scope)
    try:
        yield
    finally:
        _scope.reset(token)


def run_state(*, tried: int, failed: int) -> RunState:
    """The recorded outcome of a run that tried `tried` organizations, `failed` of them
    without success."""
    if failed <= 0:
        return "succeeded"
    if failed >= tried:
        return "failed"
    return "partial"


@dataclass(frozen=True, slots=True)
class OrganizationFailure:
    """An organization a pass could not finish: its id, the error's type name and, when
    the error was raised from another, that one's type name (a database that cannot be
    reached is a `TenantStateError` from an `OperationalError`). Never a message."""

    tenant_id: UUID
    error_type: str
    error_cause: str = ""

    @classmethod
    def of(cls, tenant_id: UUID, error: BaseException) -> OrganizationFailure:
        cause = error.__cause__
        return cls(tenant_id, type(error).__name__, type(cause).__name__ if cause else "")

    def summary(self) -> dict[str, str]:
        kept = {"tenant_id": str(self.tenant_id), "error_type": self.error_type}
        if self.error_cause:
            kept["error_cause"] = self.error_cause
        return kept


@dataclass(slots=True)
class TenantPass:
    """How many organizations a pass tried, which failed and with what type of error, and
    the job's own count of what it did (emails sent, papers changed, ...)."""

    tried: int = 0
    failures: list[OrganizationFailure] = field(default_factory=lambda: [])
    handled: int = 0

    @property
    def failed(self) -> int:
        return len(self.failures)

    @property
    def done(self) -> int:
        return self.tried - self.failed

    @property
    def state(self) -> RunState:
        return run_state(tried=self.tried, failed=self.failed)

    def failure(self, tenant_id: UUID, error: BaseException) -> None:
        self.failures.append(OrganizationFailure.of(tenant_id, error))

    def summary(self) -> dict[str, Any]:
        """What the job store keeps about the organizations: counts, and per failed one its
        id and error type."""
        return {
            "tried": self.tried,
            "done": self.done,
            "failed": self.failed,
            "failures": [item.summary() for item in self.failures],
        }


class ItemsFailed(Exception):
    """One organization's work went to the end and kept what it did, but `failed` of its
    items could not be done and are recorded nowhere else (they are simply tried again on
    the next pass). The organization then counts as failed for this pass, and `handled`
    still counts. Raise it `from` the first item's error, so its type is kept as the
    cause; the message names a count only."""

    def __init__(self, *, handled: int, failed: int) -> None:
        super().__init__(f"{failed} item(s) could not be done")
        self.handled = handled
        self.failed = failed


async def each_tenant(
    tenants: Iterable[UUID],
    work: Callable[[UUID], Awaitable[int | None]],
    *,
    event: str,
    **fields: object,
) -> TenantPass:
    """Run `work` for each organization in turn and add up what it returns. An organization
    whose `work` raises is logged as `event` (with its id and the error's type, through
    the logging processors) and counted as failed; the rest go on. One that raises
    `ItemsFailed` is counted as failed too, with what it did added to the count."""
    outcome = TenantPass()
    scope = _scope.get() or PassScope()
    for tenant_id in tenants:
        if not scope.allows(tenant_id):
            continue
        outcome.tried += 1
        try:
            outcome.handled += (await work(tenant_id)) or 0
        except ItemsFailed as error:
            outcome.handled += error.handled
            outcome.failure(tenant_id, error)
            log.exception(event, tenant_id=str(tenant_id), items_failed=error.failed, **fields)
        except Exception as error:
            outcome.failure(tenant_id, error)
            log.exception(event, tenant_id=str(tenant_id), **fields)
    return outcome
