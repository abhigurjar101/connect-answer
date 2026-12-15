"""The organization's audit log (t_0004, t_0116): what an entry is, and how the old chain's
hash is made.

Entries live in the organization's own database, insert-only. Since t_0116 they are no
longer chained per row, so writing one takes no lock; sealing them in batches comes in step
2 of the audit design. The entries written before then stay in `audit_entry_v1`, frozen,
with the hash chain below. Reading and writing are in
`connect.platform.persistence.audit_log`. This module has no database code so application
layers can use `AuditRecord` and the `AuditLog` port.

Detail is for ids and short labels. Never put secrets, tokens or PHI in it.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal, Protocol
from uuid import UUID

ActorKind = Literal["user", "staff", "system"]
DetailValue = str | int | bool | None

GENESIS = bytes(32)
_SEPARATOR = "\x1f"
_ACTION = re.compile(r"^[a-z][a-z0-9_.]{0,95}$")
_DETAIL_LIMIT = 4000


@dataclass(frozen=True, slots=True)
class AuditRecord:
    actor_kind: ActorKind
    actor_id: UUID | None
    action: str
    target_type: str = ""
    target_id: str = ""
    detail: Mapping[str, DetailValue] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not _ACTION.match(self.action):
            raise ValueError(f"audit action {self.action!r} is not a dotted lowercase name")
        if len(self.target_type) > 64 or len(self.target_id) > 128:
            raise ValueError("audit target is too long")
        for key, value in self.detail.items():
            if not isinstance(value, (str, int, bool)) and value is not None:
                raise ValueError(f"audit detail {key!r} must be a short plain value")
        if len(self.detail_json()) > _DETAIL_LIMIT:
            raise ValueError("audit detail is too long")

    def detail_json(self) -> str:
        return json.dumps(dict(self.detail), sort_keys=True)


class AuditLog(Protocol):
    """Adds entries to the organization's audit log, in the caller's transaction."""

    async def record(self, entry: AuditRecord) -> None: ...


def canonical(
    *,
    chain_seq: int,
    occurred_at: datetime,
    actor_kind: str,
    actor_id: UUID | None,
    action: str,
    target_type: str,
    target_id: str,
    detail_text: str,
) -> str:
    """The text that is hashed; the same as `audit_entry_canonical` in t_0004."""
    moment = occurred_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return _SEPARATOR.join(
        (
            str(chain_seq),
            moment,
            actor_kind,
            "" if actor_id is None else str(actor_id),
            action,
            target_type,
            target_id,
            detail_text,
        )
    )


def entry_hash(prev_hash: bytes, canonical_text: str) -> bytes:
    return hashlib.sha256(prev_hash + canonical_text.encode("utf-8")).digest()


@dataclass(frozen=True, slots=True)
class ChainReport:
    entries: int
    head_seq: int
    head_hash: bytes
    # The first entry that does not hold, or None when the whole chain holds.
    broken_at: int | None = None
    reason: str = ""

    @property
    def intact(self) -> bool:
        return self.broken_at is None
