"""Business events an owner module tells Connect Intelligence about, through its outbox.

An owner module (Intake, orders, messaging, Alex, Scribe) calls `emit` where a fact happens,
on the same tenant session as the change: the event is one more row in the tenant's outbox,
committed with the change or not at all, and the outbox worker hands it to the intelligence
handler afterwards (`contracts.INTELLIGENCE_EVENTS`). Nothing is sent, read or awaited here,
so the owner's transaction is never slowed.

Ids and codes only, never a patient's details: every value that is not a plain code, an id,
a number or a yes/no is dropped here, before it reaches the outbox (and again by the
intelligence handler). Emitting never raises: a payload that could not be built is logged by
its event type and skipped, and the owner's change goes on.

This module imports no SQLAlchemy, so an application layer may name the port.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

import structlog

from connect.platform.common.time import utcnow
from connect.platform.messaging.contracts import EventContract
from connect.platform.messaging.ports import OutboxWriter

log = structlog.get_logger(__name__)

ActorKind = Literal["person", "employee", "system", "timer"]

_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/\-]{0,79}$")
_MAX_ATTRIBUTES = 20
_MAX_LIST = 20


def _code(value: object) -> str:
    if isinstance(value, UUID):
        return str(value)
    return value if isinstance(value, str) and bool(_CODE.match(value)) else ""


def _attributes(raw: Mapping[str, object] | None) -> dict[str, object]:
    kept: dict[str, object] = {}
    for key, value in (raw or {}).items():
        if len(kept) >= _MAX_ATTRIBUTES:
            break
        if not _code(key):
            continue
        if isinstance(value, bool | int | float):
            kept[key] = value
        elif isinstance(value, str | UUID) and _code(value):
            kept[key] = _code(value)
        elif isinstance(value, list | tuple):
            items = [_code(item) for item in value]  # pyright: ignore[reportUnknownVariableType]
            kept[key] = [item for item in items if item][:_MAX_LIST]
    return kept


def _versions(raw: Mapping[str, object] | None) -> dict[str, str]:
    kept: dict[str, str] = {}
    for key, value in (raw or {}).items():
        if _code(key) and not isinstance(value, bool):
            text = str(value) if isinstance(value, int) else _code(value)
            if text:
                kept[key] = text
    return kept


def business_payload(
    *,
    record_type: str,
    record_id: UUID | None,
    actor_kind: ActorKind = "system",
    actor_ref: str | UUID | None = None,
    subject: str = "",
    code: str = "",
    outcome: str = "",
    attributes: Mapping[str, object] | None = None,
    versions: Mapping[str, object] | None = None,
    dedupe_key: str = "",
) -> dict[str, object]:
    """The outbox payload in the shape the intelligence handler keeps, codes only."""
    payload: dict[str, object] = {
        "actor_kind": actor_kind,
        "actor_ref": _code(actor_ref) if actor_ref is not None else "",
        "record_type": _code(record_type),
        "record_id": str(record_id) if record_id is not None else "",
        "subject": _code(subject),
        "code": _code(code),
        "outcome": _code(outcome),
        "attributes": _attributes(attributes),
        "versions": _versions(versions),
    }
    key = _code(dedupe_key)
    if key:
        # The same key a backfill source gives the same fact, so it is kept once.
        payload["dedupe_key"] = key
    return payload


class BusinessEvents(Protocol):
    """Tell Connect Intelligence a fact happened. Never raises, never waits."""

    def emit(
        self,
        tenant_id: UUID,
        event: EventContract,
        *,
        record_type: str,
        record_id: UUID | None,
        actor_kind: ActorKind = "system",
        actor_ref: str | UUID | None = None,
        subject: str = "",
        code: str = "",
        outcome: str = "",
        attributes: Mapping[str, object] | None = None,
        versions: Mapping[str, object] | None = None,
        dedupe_key: str = "",
    ) -> None: ...


class OutboxBusinessEvents:
    """Implements `BusinessEvents` with the tenant's outbox, on the owner's own session."""

    def __init__(self, outbox: OutboxWriter, *, now: Callable[[], datetime] = utcnow) -> None:
        self._outbox = outbox
        self._now = now

    def emit(
        self,
        tenant_id: UUID,
        event: EventContract,
        *,
        record_type: str,
        record_id: UUID | None,
        actor_kind: ActorKind = "system",
        actor_ref: str | UUID | None = None,
        subject: str = "",
        code: str = "",
        outcome: str = "",
        attributes: Mapping[str, object] | None = None,
        versions: Mapping[str, object] | None = None,
        dedupe_key: str = "",
    ) -> None:
        try:
            payload = business_payload(
                record_type=record_type,
                record_id=record_id,
                actor_kind=actor_kind,
                actor_ref=actor_ref,
                subject=subject,
                code=code,
                outcome=outcome,
                attributes=attributes,
                versions=versions,
                dedupe_key=dedupe_key,
            )
            self._outbox.append(
                tenant_id=tenant_id,
                event_type=event.type,
                payload=payload,
                occurred_at=self._now(),
            )
        except Exception:
            # An event must never break the owner's change.
            log.warning("business_event.not_written", event_type=event.type)


def actor_of(by: UUID | None, employee: str = "") -> tuple[ActorKind, str | UUID | None]:
    """Who acted: a person by id, else an AI employee by key, else the system."""
    if by is not None:
        return "person", by
    if employee:
        return "employee", employee
    return "system", None
