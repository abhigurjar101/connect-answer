"""Outbox delivery rules, without PostgreSQL."""

from contextlib import AbstractContextManager, nullcontext
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from connect.hosts.worker.handlers import email_handler
from connect.modules.tenants.tests.fakes import MemoryOutbox
from connect.platform.messaging.contracts import EMAIL_REQUESTED
from connect.platform.messaging.email import parse_email_request, queue_email
from connect.platform.messaging.models import OutboxRow
from connect.platform.messaging.relay import OutboxMessage, deliver_row, retry_delay

NOW = datetime(2026, 11, 16, 15, 0, tzinfo=UTC)


class _Session:
    """Stands in for a session: `deliver_row` only opens a savepoint on it."""

    def __init__(self) -> None:
        self.savepoints = 0

    def begin_nested(self) -> AbstractContextManager[None]:
        self.savepoints += 1
        return nullcontext()


def _session() -> Session:
    return cast(Session, _Session())


def _row(event_type: str = "test.event", *, attempts: int = 0) -> OutboxRow:
    return OutboxRow(
        id=uuid4(),
        tenant_id=None,
        event_type=event_type,
        payload={"to": "person@example.test", "subject": "Hello", "body": "Text"},
        occurred_at=NOW,
        published_at=None,
        attempts=attempts,
        next_attempt_at=None,
        failed_at=None,
    )


class _Sender:
    def __init__(self, *, fail: bool = False) -> None:
        self.sent: list[tuple[str, str, str]] = []
        self._fail = fail

    def send(self, *, to: str, subject: str, body: str) -> str:
        if self._fail:
            raise ConnectionError("mail is down")
        self.sent.append((to, subject, body))
        return subject


def test_a_row_with_no_handler_is_marked_published() -> None:
    row = _row()
    assert deliver_row(_session(), row, now=NOW, handlers={}) is True
    assert row.published_at == NOW
    assert row.attempts == 1


def test_the_handler_receives_the_message_and_the_row_is_published() -> None:
    seen: list[OutboxMessage] = []
    row = _row()
    session = _session()
    delivered = deliver_row(
        session, row, now=NOW, handlers={"test.event": lambda _s, message: seen.append(message)}
    )
    assert delivered is True
    assert row.published_at == NOW
    assert [message.id for message in seen] == [row.id]
    assert seen[0].payload["subject"] == "Hello"
    assert cast(_Session, session).savepoints == 1


def test_a_failed_handler_schedules_a_retry() -> None:
    def fail(_session: Session, _message: OutboxMessage) -> None:
        raise ConnectionError("down")

    row = _row()
    assert deliver_row(_session(), row, now=NOW, handlers={"test.event": fail}) is False
    assert row.published_at is None
    assert row.failed_at is None
    assert row.attempts == 1
    assert row.next_attempt_at == NOW + timedelta(seconds=30)


def test_the_last_attempt_marks_the_row_failed() -> None:
    def fail(_session: Session, _message: OutboxMessage) -> None:
        raise ConnectionError("down")

    row = _row(attempts=2)
    delivered = deliver_row(_session(), row, now=NOW, handlers={"test.event": fail}, max_attempts=3)
    assert delivered is False
    assert row.failed_at == NOW
    assert row.published_at is None
    assert row.next_attempt_at is None


def test_the_retry_delay_doubles_and_stops_at_an_hour() -> None:
    assert retry_delay(1) == timedelta(seconds=30)
    assert retry_delay(2) == timedelta(seconds=60)
    assert retry_delay(4) == timedelta(minutes=4)
    assert retry_delay(30) == timedelta(hours=1)


def test_a_queued_email_is_sent_by_the_email_handler() -> None:
    outbox = MemoryOutbox()
    queue_email(
        outbox,
        tenant_id=None,
        to="person@example.test",
        subject="Your organization was approved",
        body="You can sign in now.",
        occurred_at=NOW,
    )
    tenant_id, event_type, payload = outbox.events[0]
    assert tenant_id is None
    assert event_type == EMAIL_REQUESTED.type

    sender = _Sender()
    row = _row(EMAIL_REQUESTED.type)
    row.payload = payload
    handlers = {EMAIL_REQUESTED.type: email_handler(sender)}
    assert deliver_row(_session(), row, now=NOW, handlers=handlers) is True
    assert sender.sent == [
        ("person@example.test", "Your organization was approved", "You can sign in now.")
    ]


def test_an_email_that_cannot_be_sent_is_retried() -> None:
    row = _row(EMAIL_REQUESTED.type)
    handlers = {EMAIL_REQUESTED.type: email_handler(_Sender(fail=True))}
    assert deliver_row(_session(), row, now=NOW, handlers=handlers) is False
    assert row.next_attempt_at is not None


@pytest.mark.parametrize(
    "payload",
    [{}, {"to": " ", "subject": "s", "body": "b"}, {"to": "a@example.test", "subject": 1}],
)
def test_a_malformed_email_request_is_rejected(payload: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        parse_email_request(payload)


def test_message_ids_are_not_reused() -> None:
    outbox = MemoryOutbox()
    first = queue_email(
        outbox, tenant_id=None, to="a@example.test", subject="s", body="b", occurred_at=NOW
    )
    second = queue_email(
        outbox, tenant_id=None, to="a@example.test", subject="s", body="b", occurred_at=NOW
    )
    assert isinstance(first, UUID)
    assert first != second
