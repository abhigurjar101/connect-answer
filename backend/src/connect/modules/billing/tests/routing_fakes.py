"""In-memory stand-ins for the claim routing matrix's ports (t_0095). Invented data only."""

from __future__ import annotations

import builtins
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any
from uuid import UUID, uuid4

from connect.modules.billing.application.routing import MatrixVersion, RouteRecord, RouteSend
from connect.modules.billing.domain.contracts import Contract, ReadinessPayer
from connect.modules.billing.domain.routing import RouteLabel, clean_routing_rules
from connect.modules.billing.tests.fakes import NOW
from connect.platform.common.errors import ConflictError


@dataclass
class MemoryRoutingRules:
    """The rule kind `claim_routing` as `rules` would keep it: drafts, and approved versions
    current from their day."""

    kept: list[MatrixVersion] = field(default_factory=list[MatrixVersion])

    async def current(self, tenant_id: UUID, day: date) -> MatrixVersion | None:
        found = [
            v
            for v in self.kept
            if v.state == "approved" and (v.effective_from is None or v.effective_from <= day)
        ]
        return max(found, key=lambda v: (v.effective_from or date.min, v.version), default=None)

    async def versions(self, tenant_id: UUID) -> builtins.list[MatrixVersion]:
        return sorted(self.kept, key=lambda v: v.version, reverse=True)

    async def draft(
        self,
        tenant_id: UUID,
        by: UUID,
        body: Mapping[str, Any],
        *,
        effective_from: date | None,
        note: str,
    ) -> MatrixVersion:
        made = MatrixVersion(
            id=uuid4(),
            version=len(self.kept) + 1,
            state="draft",
            body=clean_routing_rules(body),
            created_at=NOW,
            effective_from=effective_from,
            note=note,
        )
        self.kept.append(made)
        return made

    def approve(self, version_id: UUID, effective_from: date | None = None) -> None:
        self.kept = [
            replace(v, state="approved", effective_from=effective_from, approved_at=NOW)
            if v.id == version_id
            else v
            for v in self.kept
        ]

    def approved(self, rows: list[dict[str, Any]], effective_from: date | None = None) -> None:
        made = MatrixVersion(
            id=uuid4(),
            version=len(self.kept) + 1,
            state="approved",
            body=clean_routing_rules({"rows": rows}),
            created_at=NOW,
            effective_from=effective_from,
            approved_at=NOW,
        )
        self.kept.append(made)


@dataclass
class MemoryRouteStore:
    labels_by_id: dict[UUID, RouteLabel] = field(default_factory=dict[UUID, RouteLabel])
    records: list[RouteRecord] = field(default_factory=list[RouteRecord])
    sent: dict[UUID, RouteSend] = field(default_factory=dict[UUID, RouteSend])

    async def labels(self, tenant_id: UUID) -> builtins.list[RouteLabel]:
        return [x for x in self.labels_by_id.values() if x.tenant_id == tenant_id]

    async def get_label(self, tenant_id: UUID, label_id: UUID) -> RouteLabel | None:
        found = self.labels_by_id.get(label_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def add_label(self, label: RouteLabel) -> None:
        if any(x.key == label.key for x in self.labels_by_id.values()):
            raise ConflictError("that label is already in the list")
        self.labels_by_id[label.id] = label

    async def save_label(self, label: RouteLabel) -> None:
        self.labels_by_id[label.id] = label

    async def add_decision(self, record: RouteRecord) -> None:
        self.records.append(record)

    async def decisions(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[RouteRecord]:
        return [r for r in reversed(self.records) if r.claim_id == claim_id]

    async def send_of(self, tenant_id: UUID, key: str) -> RouteSend | None:
        return next(
            (
                s
                for s in self.sent.values()
                if s.tenant_id == tenant_id and s.idempotency_key == key
            ),
            None,
        )

    async def save_send(self, send: RouteSend) -> None:
        self.sent[send.id] = send

    async def sends(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[RouteSend]:
        found = [s for s in self.sent.values() if s.claim_id == claim_id]
        return sorted(found, key=lambda s: s.last_at, reverse=True)


@dataclass
class MemoryContractStore:
    kept: dict[UUID, Contract] = field(default_factory=dict[UUID, Contract])

    async def contracts(
        self, tenant_id: UUID, *, payer_id: str | None = None
    ) -> builtins.list[Contract]:
        return [
            c
            for c in self.kept.values()
            if c.tenant_id == tenant_id and (payer_id is None or c.payer_id == payer_id)
        ]

    async def get(self, tenant_id: UUID, contract_id: UUID) -> Contract | None:
        found = self.kept.get(contract_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def add(self, contract: Contract) -> None:
        self.kept[contract.id] = contract

    async def save(self, contract: Contract) -> None:
        self.kept[contract.id] = contract


@dataclass
class KnownReadinessPayers:
    payers_kept: list[ReadinessPayer] = field(default_factory=list[ReadinessPayer])

    async def payers(self, tenant_id: UUID) -> builtins.list[ReadinessPayer]:
        return list(self.payers_kept)

    async def exists(self, tenant_id: UUID, payer_id: str) -> bool:
        return any(p.payer_id == payer_id for p in self.payers_kept)


@dataclass
class KnownOpenOrders:
    ids: list[UUID] = field(default_factory=list[UUID])

    async def recent_open(self, tenant_id: UUID, *, limit: int) -> builtins.list[UUID]:
        return self.ids[:limit]


@dataclass
class KnownChannels:
    every_payer: bool = False

    async def organization_route(self, tenant_id: UUID) -> bool:
        return self.every_payer
