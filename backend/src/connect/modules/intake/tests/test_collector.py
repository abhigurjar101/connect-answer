"""Faxes arriving by email, and doctor requests leaving by email-to-fax."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta

from connect.integrations.ports import FaxAttachment, FaxMail, OutsideSystemError
from connect.modules.intake.application.collector import (
    Collected,
    FaxCollector,
    document_type,
    fax_number,
    sender_allowed,
)
from connect.modules.intake.application.engine import Checkpoint
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, TENANT, World

OTHER_FAX = CPAP_FAX.replace("Testa Sampleton", "Riley Fixture").replace("ZZT0001234", "TEST555000")
OTHER_FILES = (("fax.txt", "text/plain", OTHER_FAX.encode()),)


class Mailbox:
    """Lists messages without their files, as Microsoft Graph does; `files` downloads."""

    def __init__(self, mails: Sequence[FaxMail]) -> None:
        self.mails = list(mails)
        self.asked: list[datetime] = []
        self.downloaded: list[str] = []

    def fetch(self, *, after: datetime, limit: int) -> Sequence[FaxMail]:
        self.asked.append(after)
        return [
            replace(mail, attachments=(), ref=mail.message_id)
            for mail in self.mails
            if mail.received_at >= after
        ][:limit]

    def files(self, mail: FaxMail) -> Sequence[FaxAttachment]:
        self.downloaded.append(mail.ref)
        return next(m.attachments for m in self.mails if m.message_id == mail.ref)


MAILBOX = "faxes@clinic.test"
START = NOW - timedelta(hours=1)
"""When the client named the fax mailbox in the tests."""


def _collecting(world: World, **more: object) -> FaxCollector:
    """A client that named its fax mailbox: mail from that moment on is collected."""
    world.set_settings(fax_mailbox=MAILBOX, fax_start_at=START, **more)
    return FaxCollector(world.store, world.engine, now=lambda: world.clock)


def _mail(
    message_id: str,
    *,
    minutes: int = 1,
    sender: str = "fax@faxservice.test",
    subject: str = "Fax from (555) 010-0199",
    files: Sequence[tuple[str, str, bytes]] = (("fax.txt", "text/plain", CPAP_FAX.encode()),),
) -> FaxMail:
    return FaxMail(
        message_id=message_id,
        from_address=sender,
        subject=subject,
        received_at=NOW + timedelta(minutes=minutes),
        attachments=tuple(
            FaxAttachment(f"{message_id}-{index}", name, kind, data)
            for index, (name, kind, data) in enumerate(files)
        ),
    )


async def test_an_emailed_fax_becomes_an_order_and_is_never_taken_twice() -> None:
    world = World()
    collector = _collecting(world)
    mailbox = Mailbox([_mail("m1")])
    first = await collector.collect(TENANT, mailbox)
    assert (first.received, first.duplicates) == (1, 0)
    assert mailbox.downloaded == ["m1"]
    fax = next(iter(world.store.faxes.values()))
    assert (fax.source, fax.sender, fax.state) == (
        "email",
        "5550100199 (fax@faxservice.test)",
        "sorted",
    )
    assert len(world.store.cases) == 1

    # The mailbox is read again from a little before the last message: nothing new, and
    # the message already taken is not downloaded again.
    again = await collector.collect(TENANT, mailbox)
    assert (again.received, again.duplicates) == (0, 1)
    assert mailbox.asked[1] == NOW + timedelta(minutes=1) - timedelta(minutes=10)
    assert mailbox.downloaded == ["m1"]
    # The same document sent again in a new email is recognised by its content.
    mailbox.mails.append(_mail("m2", minutes=3))
    resent = await collector.collect(TENANT, mailbox)
    assert (resent.received, resent.duplicates) == (0, 2)
    assert len(world.store.faxes) == 1


async def test_only_documents_from_allowed_senders_are_taken() -> None:
    world = World()
    collector = _collecting(world, fax_senders=("@faxservice.test", "clinic@example.test"))
    mailbox = Mailbox(
        [
            _mail("spam", sender="someone@elsewhere.test"),
            _mail(
                "mixed",
                minutes=2,
                sender="Clinic@Example.test",
                files=(
                    ("logo.gif", "image/gif", b"GIF89a"),
                    ("empty.pdf", "application/pdf", b""),
                    ("order.TXT", "application/octet-stream", OTHER_FAX.encode()),
                ),
            ),
        ]
    )
    result = await collector.collect(TENANT, mailbox)
    assert (result.received, result.refused, result.ignored) == (1, 1, 2)
    assert world.store.agents[TENANT].inbox_checked_at == NOW + timedelta(minutes=2)


async def test_nothing_is_collected_until_a_fax_mailbox_is_named_and_saved() -> None:
    world = World()
    mailbox = Mailbox([_mail("m1")])
    collector = FaxCollector(world.store, world.engine, now=lambda: world.clock)
    # No fax mailbox: the connected person's own inbox is never read in its place.
    assert await collector.collect(TENANT, mailbox) == Collected()
    # A mailbox saved before the start time was kept: nothing until the settings are saved.
    world.set_settings(fax_mailbox=MAILBOX)
    assert await collector.collect(TENANT, mailbox) == Collected()
    assert mailbox.asked == [] and world.store.faxes == {}


async def test_only_mail_received_after_the_mailbox_was_set_is_collected() -> None:
    world = World()
    collector = _collecting(world)
    agent = world.store.agents[TENANT]
    # Read last long before the mailbox was named: the start time still holds.
    world.store.agents[TENANT] = replace(agent, inbox_checked_at=NOW - timedelta(hours=3))
    mailbox = Mailbox([_mail("old", minutes=-90), _mail("new", minutes=1)])
    result = await collector.collect(TENANT, mailbox)
    assert result.received == 1
    assert mailbox.asked == [START] and mailbox.downloaded == ["new"]


class Database:
    """Counts the commits and rollbacks the collector asks for."""

    def __init__(self) -> None:
        self.keeps = 0
        self.undos = 0

    async def keep(self) -> None:
        self.keeps += 1

    async def undo(self) -> None:
        self.undos += 1


async def test_a_message_that_fails_is_taken_back_alone_and_read_again_next_time() -> None:
    world = World()
    collector = _collecting(world)
    mailbox = Mailbox([_mail("bad", minutes=1), _mail("good", minutes=2, files=OTHER_FILES)])
    real = mailbox.files

    def flaky(mail: FaxMail) -> Sequence[FaxAttachment]:
        if mail.ref == "bad":
            raise RuntimeError("the download broke")
        return real(mail)

    mailbox.files = flaky  # pyright: ignore[reportAttributeAccessIssue]
    database = Database()
    result = await collector.collect(
        TENANT, mailbox, checkpoint=Checkpoint(keep=database.keep, undo=database.undo)
    )
    assert result.received == 1 and database.undos == 1
    # The look is held before the message that failed, so it is read again.
    assert world.store.agents[TENANT].inbox_checked_at is None
    mailbox.files = real  # pyright: ignore[reportAttributeAccessIssue]
    again = await collector.collect(TENANT, mailbox)
    assert (again.received, again.duplicates) == (1, 1)
    assert world.store.agents[TENANT].inbox_checked_at == NOW + timedelta(minutes=2)


def test_what_counts_as_a_fax_document_and_an_allowed_sender() -> None:
    def kind(name: str, content_type: str) -> str | None:
        return document_type(FaxAttachment("a", name, content_type, b"x"))

    assert kind("Fax.PDF", "application/octet-stream") == "application/pdf"
    assert kind("scan", "image/tiff; name=scan") == "image/tiff"
    assert kind("photo.jpeg", "") == "image/jpeg"
    assert kind("logo.gif", "image/gif") is None
    assert sender_allowed("anyone@anywhere.test", ())
    assert sender_allowed("a@fax.test", ("@fax.test",))
    assert not sender_allowed("a@notfax.test.evil", ("@fax.test",))
    assert fax_number("New fax from +1 555-010-0199, 3 pages") == "5550100199"
    assert fax_number("New fax") == ""


class Mailer:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[tuple[str, str, str]] = []
        self.fail = fail

    def send(self, *, to: str, subject: str, body: str) -> str:
        if self.fail:
            raise RuntimeError("the mail server refused the message")
        self.sent.append((to, subject, body))
        return f"mail-{len(self.sent)}"


async def test_a_doctor_request_goes_by_email_to_the_clients_fax_service() -> None:
    world = World()
    mailer = Mailer()
    world.engine._outside = replace(world.outside, email=mailer)  # pyright: ignore[reportPrivateUsage]
    world.set_settings(fax_gateway="@fax.example")
    case = await world.one(CPAP_FAX.split("\f")[0])
    assert (case.stage, case.waiting_for, case.reference) == ("documents", "doctor", "mail-1")
    to, subject, body = mailer.sent[0]
    assert to == "5550100199@fax.example"
    assert subject.startswith("Documents needed for order")
    assert "1. The sleep study" in body
    assert world.outbox.all("fax") == []


async def test_a_failed_email_to_the_fax_service_is_retried_not_lost() -> None:
    world = World()
    world.engine._outside = replace(world.outside, email=Mailer(fail=True))  # pyright: ignore[reportPrivateUsage]
    world.set_settings(fax_gateway="@fax.example")
    case = await world.one(CPAP_FAX.split("\f")[0])
    assert (case.stage, case.state, case.retries) == ("documents", "waiting", 1)
    action = next(iter(world.store.actions.values()))
    assert action.state == "failed" and "refused the message" in action.problem
    assert isinstance(OutsideSystemError("x"), Exception)


async def test_the_emails_subject_and_body_are_kept_as_the_cover_note() -> None:
    world = World()
    collector = _collecting(world)
    mail = replace(_mail("m-note", subject="Fax from (555) 010-0199"), body="Signed CMN attached")
    await collector.collect(TENANT, Mailbox([mail]))
    fax = next(iter(world.store.faxes.values()))
    assert (fax.subject, fax.cover_note) == ("Fax from (555) 010-0199", "Signed CMN attached")
