"""The integration log as adapters see it: `outside_call(vendor, operation)` around a call
to an outside service records what was called, how it went, how long it took and the
error's type, through the process's `CallRecorder`.

The host sets the recorder once (`use_recorder`); until then calls are not recorded. The
organization is the one whose tenant session is open (`current_tenant`), and the
correlation id is the request id the API bound for logging. Nothing of the call's payload,
its address or its answer is ever recorded, and recording never raises into the adapter.
"""

from __future__ import annotations

import time
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import UUID, uuid4

import httpx
import structlog

from connect.integrations.ports import CallOutcome, CallRecorder, MailboxAuthError, OutsideCall
from connect.platform.common.errors import IntegrationNotConfigured
from connect.platform.common.time import utcnow

_log = structlog.get_logger()
_recorder: CallRecorder | None = None


def use_recorder(recorder: CallRecorder | None) -> None:
    """Set (or clear) the process's recorder."""
    global _recorder
    _recorder = recorder


def recorder() -> CallRecorder | None:
    return _recorder


@dataclass
class CallNote:
    """What the adapter may add while the call runs: the HTTP status."""

    status_code: int | None = None


def _tenant() -> UUID | None:
    # Imported here: the tenancy package imports persistence, which adapters must not
    # pull in when they are loaded on their own.
    from connect.platform.tenancy.scope import current_tenant

    return current_tenant()


def _correlation() -> str:
    bound = structlog.contextvars.get_contextvars()
    value = bound.get("request_id", "")
    return str(value)[:100] if value else ""


def _outcome(error: BaseException | None, status: int | None) -> CallOutcome:
    if isinstance(error, IntegrationNotConfigured):
        return "not_set_up"
    if isinstance(error, MailboxAuthError) or status in (401, 403):
        return "refused"
    if error is not None or (status is not None and status >= 400):
        return "failed"
    return "ok"


def _status(error: BaseException | None) -> int | None:
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code
    return None


@contextmanager
def outside_call(vendor: str, operation: str) -> Generator[CallNote]:
    """Record the call made inside the block. An error passes through unchanged."""
    note = CallNote()
    started = time.perf_counter()
    failure: BaseException | None = None
    try:
        yield note
    except BaseException as error:
        failure = error
        raise
    finally:
        sink = _recorder
        if sink is not None:
            try:
                status = note.status_code or _status(failure)
                sink.record(
                    OutsideCall(
                        id=uuid4(),
                        called_at=utcnow(),
                        vendor=vendor[:40],
                        operation=operation[:60],
                        outcome=_outcome(failure, status),
                        duration_ms=max(0, round((time.perf_counter() - started) * 1000)),
                        tenant_id=_tenant(),
                        correlation_id=_correlation(),
                        status_code=status,
                        error_kind=type(failure).__name__[:80] if failure is not None else "",
                    )
                )
            except Exception:
                _log.warning("integration_log.record_failed")
