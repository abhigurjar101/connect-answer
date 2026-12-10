"""In-memory parts for the recipient check: the switch and confirmations, a directory, the
"Needs you" items it raises, sends for the preview and the audit log. All data is invented."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from connect.modules.messaging.application.ports import ContactConsent
from connect.modules.messaging.application.recipients import RecipientGate
from connect.modules.messaging.domain.recipients import (
    RecipientSwitch,
    SentRecipient,
    recipient_address,
)
from connect.platform.audit import AuditRecord
from connect.platform.common.time import utcnow


@dataclass
class MemoryRecipientStore:
    switches: dict[UUID, RecipientSwitch] = field(default_factory=dict[UUID, RecipientSwitch])
    confirmed: set[tuple[UUID, str, str]] = field(default_factory=set[tuple[UUID, str, str]])

    async def recipient_switch(self, tenant_id: UUID) -> RecipientSwitch | None:
        return self.switches.get(tenant_id)

    async def save_recipient_switch(self, switch: RecipientSwitch) -> None:
        self.switches[switch.tenant_id] = switch

    async def recipient_confirmed(self, tenant_id: UUID, channel: str, address: str) -> bool:
        return (tenant_id, channel, address) in self.confirmed

    async def confirm_recipient(
        self, tenant_id: UUID, channel: str, address: str, *, by: UUID, at: datetime, note: str
    ) -> None:
        self.confirmed.add((tenant_id, channel, address))


@dataclass
class KnownDirectory:
    held: set[tuple[str, str]] = field(default_factory=set[tuple[str, str]])

    def add(self, channel: str, address: str) -> None:
        self.held.add((channel, recipient_address(channel, address)))

    async def holds(self, tenant_id: UUID, channel: str, address: str) -> bool:
        return (channel, recipient_address(channel, address)) in self.held


@dataclass(frozen=True, slots=True)
class Raised:
    module: str
    record_type: str
    record_id: UUID
    summary: str
    details: dict[str, str]


@dataclass
class RaisedWaits:
    items: list[Raised] = field(default_factory=list[Raised])

    async def raise_wait(
        self,
        tenant_id: UUID,
        *,
        module: str,
        record_type: str,
        record_id: UUID,
        summary: str,
        details: dict[str, str],
    ) -> None:
        self.items.append(Raised(module, record_type, record_id, summary, details))


@dataclass
class ListedSends:
    sends: list[SentRecipient] = field(default_factory=list[SentRecipient])

    async def recent(self, tenant_id: UUID, since: datetime, limit: int) -> list[SentRecipient]:
        return [s for s in self.sends if s.at >= since][:limit]


@dataclass
class AuditLines:
    lines: list[AuditRecord] = field(default_factory=list[AuditRecord])

    async def record(self, entry: AuditRecord) -> None:
        self.lines.append(entry)


@dataclass
class GateRig:
    store: MemoryRecipientStore = field(default_factory=MemoryRecipientStore)
    directory: KnownDirectory = field(default_factory=KnownDirectory)
    waits: RaisedWaits = field(default_factory=RaisedWaits)
    audit: AuditLines = field(default_factory=AuditLines)
    sends: ListedSends = field(default_factory=ListedSends)

    def gate(
        self, *, consent: ContactConsent | None = None, now: datetime | None = None
    ) -> RecipientGate:
        moment = now
        return RecipientGate(
            self.store,
            directory=self.directory,
            consent=consent,
            waits=self.waits,
            sources=(self.sends,),
            audit=self.audit,
            now=(lambda: moment) if moment is not None else utcnow,
        )

    def switch_on(self, tenant_id: UUID) -> None:
        self.store.switches[tenant_id] = RecipientSwitch(tenant_id, on=True)

    def confirm(self, tenant_id: UUID, channel: str, addresses: Iterable[str]) -> None:
        for address in addresses:
            self.store.confirmed.add((tenant_id, channel, recipient_address(channel, address)))
