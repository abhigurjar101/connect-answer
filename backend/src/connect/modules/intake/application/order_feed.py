"""Orders a partner sends, taken like a fax: Parachute Health.

The background pass pulls the client's new orders from the feed when the client switched
Parachute on (`domain/connections.py`). Each order with its document becomes a fax with
source `parachute`, sender "Parachute: <who sent it>" and Parachute's order reference in its
subject, and then goes through the same steps as any fax. Parachute's reference is kept as a
seen key (`parachute:<reference>`), so the same order is never taken twice, also when the
feed hands it out again. The same file that also came by fax is taken once (its hash).

An order the feed saw but could not get the document of is not taken: it is counted as
waiting on the Connections screen, and taken on a later pull once its document comes.

Two feeds fit `OrderFeed`:
- `PartnerOrderFeed`: a `PartnerFeed` connection (Parachute's own API for suppliers, once
  the client has an agreement with Parachute; no adapter for it exists yet).
- `BrowserParachuteFeed` (`application/parachute.py`): the client's approved "Parachute fax
  pull" browser agent with the client's own Parachute login.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, cast
from uuid import UUID

import structlog

from connect.integrations.ports import (
    FaxAttachment,
    OutsideSystemError,
    PartnerFeed,
    PartnerMessage,
)
from connect.modules.intake.application.collector import MAX_BYTES, document_type
from connect.modules.intake.application.engine import Checkpoint, Engine, isolated
from connect.modules.intake.application.ports import (
    ConnectionStore,
    IncomingOrder,
    OrderBatch,
    OrderFeed,
    Store,
)
from connect.modules.intake.domain.connections import PARACHUTE, PARACHUTE_KEY, after_pull
from connect.platform.common.time import utcnow

_log = structlog.get_logger()

MAX_ORDERS = 50
"""Orders taken in one pull."""


def order_key(reference: str) -> str:
    return f"{PARACHUTE_KEY}{' '.join(reference.split()).casefold()}"


def _ref(reference: str) -> str:
    """A short fingerprint of a reference for the log."""
    return hashlib.sha256(reference.encode()).hexdigest()[:12]


@dataclass(frozen=True, slots=True)
class Pulled:
    taken: int = 0
    duplicates: int = 0
    waiting: int = 0
    """Orders without a document yet: not taken."""
    refused: int = 0
    """Orders whose file is not a document Intake reads (or is too large)."""
    problem: str = ""


class OrderPuller:
    def __init__(
        self,
        store: Store,
        engine: Engine,
        connections: ConnectionStore,
        *,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._engine = engine
        self._connections = connections
        self._now = now

    async def pull(
        self, tenant_id: UUID, feed: OrderFeed, *, checkpoint: Checkpoint | None = None
    ) -> Pulled:
        """Take the client's new Parachute orders. Nothing when Parachute is off. A feed
        that cannot answer is kept as the last pull's problem; it never stops the pass."""
        found = await self._connections.connections(tenant_id)
        if not found.parachute_on:
            return Pulled()
        try:
            batch = await feed.pull(tenant_id, after=found.parachute_cursor, limit=MAX_ORDERS)
        except OutsideSystemError as error:
            problem = str(error) or "Parachute did not answer."
            await self._connections.save_connections(
                after_pull(found, cursor="", taken=0, waiting=0, problem=problem, now=self._now())
            )
            _log.warning("intake.parachute_unread", error=type(error).__name__)
            return Pulled(problem=problem)
        result = Pulled()
        opened: list[UUID] = []
        for order in sorted(batch.orders, key=lambda o: o.received_at)[:MAX_ORDERS]:
            if not order.reference.strip():
                continue
            if await self._store.seen(tenant_id, (order_key(order.reference),)):
                result = replace(result, duplicates=result.duplicates + 1)
                continue
            if not order.document:
                result = replace(result, waiting=result.waiting + 1)
                continue

            async def take(order: IncomingOrder = order) -> tuple[str, list[UUID]]:
                return await self._take(tenant_id, order)

            taken = await isolated(checkpoint, "parachute_order", _ref(order.reference), take)
            if taken is None:
                continue
            what, cases = taken
            opened.extend(cases)
            if what == "taken":
                result = replace(result, taken=result.taken + 1)
            elif what == "duplicate":
                result = replace(result, duplicates=result.duplicates + 1)
            else:
                result = replace(result, refused=result.refused + 1)
        current = await self._connections.connections(tenant_id)
        await self._connections.save_connections(
            after_pull(
                current,
                cursor=batch.cursor,
                taken=result.taken,
                waiting=result.waiting,
                problem="",
                now=self._now(),
            )
        )
        for case_id in opened:

            async def run(case_id: UUID = case_id) -> None:
                await self._engine.advance(tenant_id, case_id, checkpoint=checkpoint)

            await isolated(checkpoint, "case", case_id, run)
        return result

    async def _take(self, tenant_id: UUID, order: IncomingOrder) -> tuple[str, list[UUID]]:
        name = "order.txt" if order.content_type == "text/plain" else "order"
        kind = document_type(FaxAttachment("", name, order.content_type, order.document))
        if kind is None or len(order.document) > MAX_BYTES:
            return "refused", []
        keys = (order_key(order.reference), f"h:{hashlib.sha256(order.document).hexdigest()}")
        if await self._store.seen(tenant_id, keys[1:]):
            # The same file came another way (a fax): it is taken once.
            return "duplicate", []
        sender = " ".join(order.sender.split())[:200]
        fax = await self._engine.receive(
            tenant_id,
            data=order.document,
            content_type=kind,
            source="parachute",
            sender=f"{PARACHUTE}: {sender}" if sender else PARACHUTE,
            subject=f"{PARACHUTE} order {order.reference.strip()[:80]}",
            cover_note=order.note,
        )
        await self._store.mark_seen(tenant_id, keys, fax.id)
        cases = [case.id for case in await self._engine.sort(tenant_id, fax.id)]
        return "taken", cases


# ---- a partner feed connection as an order feed -----------------------------------------


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


class PartnerOrderFeed:
    """`OrderFeed` over a `PartnerFeed` connection (Parachute's own API, once there is an
    agreement). A message of kind `order` names its reference, its sender and the reference
    of its document, which the feed's `file` gives. The connection id is
    `<connection>/<tenant id>`, from which the adapter knows the client's secret."""

    def __init__(self, feed: PartnerFeed, connection: str = "parachute") -> None:
        self._feed = feed
        self._connection = connection

    def _for(self, tenant_id: UUID) -> str:
        return f"{self._connection}/{tenant_id}"

    async def pull(self, tenant_id: UUID, *, after: str, limit: int) -> OrderBatch:
        connection = self._for(tenant_id)
        batch = await asyncio.to_thread(
            self._feed.receive, connection=connection, after=after, limit=limit
        )
        orders: list[IncomingOrder] = []
        for message in batch.messages:
            found = await self._order(connection, message)
            if found is not None:
                orders.append(found)
        return OrderBatch(tuple(orders), batch.cursor)

    async def _order(self, connection: str, message: PartnerMessage) -> IncomingOrder | None:
        if message.kind != "order":
            return None
        payload = cast(dict[str, Any], dict(message.payload))
        reference = _text(payload.get("reference")) or message.external_id
        document = _text(payload.get("document"))
        data, kind = b"", ""
        if document:
            file = await asyncio.to_thread(
                self._feed.file, connection=connection, reference=document
            )
            data, kind = file.data, file.content_type
        return IncomingOrder(
            reference=reference,
            received_at=message.at,
            sender=_text(payload.get("sender")),
            document=data,
            content_type=kind,
            note=_text(payload.get("note"))[:2000],
        )
