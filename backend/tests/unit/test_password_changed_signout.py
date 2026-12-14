"""A changed password signs the person out of every browser (their BFF sessions), then the
email goes out."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from connect.hosts.continuous_worker import handlers
from connect.platform.messaging.contracts import PASSWORD_CHANGED
from connect.platform.messaging.relay import OutboxMessage


async def test_sessions_end_before_the_email(monkeypatch: pytest.MonkeyPatch) -> None:
    order: list[str] = []
    person = uuid4()

    async def end(platform: Any, user_id: Any) -> int:
        order.append(f"end {user_id}")
        return 2

    async def email(session: Any, message: Any) -> None:
        order.append("email")

    monkeypatch.setattr(handlers, "end_sessions_for", end)
    handle = handlers.signs_out_everywhere(object(), email)  # type: ignore[arg-type]
    message = OutboxMessage(
        id=uuid4(),
        tenant_id=uuid4(),
        event_type=PASSWORD_CHANGED.type,
        payload={"user_id": str(person)},
        occurred_at=datetime(2026, 11, 19, tzinfo=UTC),
    )
    await handle(object(), message)  # type: ignore[arg-type]
    assert order == [f"end {person}", "email"]
