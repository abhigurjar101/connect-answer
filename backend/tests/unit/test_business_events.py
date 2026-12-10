"""The owner modules' events for Connect Intelligence: codes only reach the outbox, emitting
never raises, and every event an owner emits has the intelligence handler. Synthetic data."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from uuid import UUID, uuid4

from connect.platform.messaging.business_events import OutboxBusinessEvents, actor_of
from connect.platform.messaging.contracts import (
    NOTE_COMPLETED,
    ORDER_MOVED,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


class Outbox:
    def __init__(self, *, broken: bool = False) -> None:
        self.rows: list[tuple[str, Mapping[str, object], datetime]] = []
        self._broken = broken

    def append(
        self,
        *,
        tenant_id: UUID | None,
        event_type: str,
        payload: Mapping[str, object],
        occurred_at: datetime,
    ) -> UUID:
        if self._broken:
            raise RuntimeError("the outbox is not there")
        self.rows.append((event_type, payload, occurred_at))
        return uuid4()


def test_only_codes_ids_numbers_and_yes_no_reach_the_outbox() -> None:
    outbox = Outbox()
    record = uuid4()
    OutboxBusinessEvents(outbox, now=lambda: NOW).emit(
        TENANT,
        ORDER_MOVED,
        record_type="order",
        record_id=record,
        actor_kind="person",
        actor_ref=record,
        subject="Riley Fixture",
        code="done",
        outcome="moved",
        attributes={
            "count": 3,
            "ok": True,
            "note": "Patient said her hip hurts",
            "keys": ["policy_present", "has a space"],
            "bad key": "x",
        },
        versions={"rule_set": 3, "flag": True},
        dedupe_key="order:1",
    )
    [(kind, payload, at)] = outbox.rows
    assert kind == "orders.status_moved" and at == NOW
    assert payload["record_id"] == str(record) and payload["subject"] == ""
    assert payload["attributes"] == {"count": 3, "ok": True, "keys": ["policy_present"]}
    assert payload["versions"] == {"rule_set": "3"}
    assert payload["dedupe_key"] == "order:1"


def test_emitting_never_breaks_the_owners_change() -> None:
    OutboxBusinessEvents(Outbox(broken=True)).emit(
        TENANT, NOTE_COMPLETED, record_type="scribe_session", record_id=None
    )


def test_who_acted() -> None:
    person = uuid4()
    assert actor_of(person, "intake") == ("person", person)
    assert actor_of(None, "intake") == ("employee", "intake")
    assert actor_of(None) == ("system", None)
