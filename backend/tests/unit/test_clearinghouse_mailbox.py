"""Claims through a clearinghouse's file mailbox (ESolutions or any SFTP clearinghouse), on
the in-memory mailbox and on the SFTP adapter with a stand-in session. Nothing reaches a
network; every value is synthetic."""

from __future__ import annotations

import io
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any

import pytest

from connect.integrations.clearinghouse.fake_mailbox import MemoryMailbox
from connect.integrations.clearinghouse.mailbox import ESOLUTIONS, MailboxClearinghouse
from connect.integrations.clearinghouse.sftp import SftpMailbox, fingerprint
from connect.integrations.ports import (
    ClaimDetails,
    ClaimPaperwork,
    ClaimPerson,
    ClaimStatusChecker,
    ClaimStatusRequest,
    FileMailbox,
    NotConnected,
    OutgoingClaim,
    OutgoingClaimLine,
    PostalAddress,
    ResponseFiles,
)
from connect.integrations.x12 import X12Translator

HOME = PostalAddress("1 Synthetic Way", "Testville", "TX", "75001")
SAM = ClaimPerson("Sample", "Sam", birth_date=date(1970, 1, 1), gender="M", address=HOME)
NOW = datetime(2026, 12, 4, 8, 0, tzinfo=UTC)
FILE_999 = (
    "ISA*00*          *00*          *ZZ*RECEIVER       *ZZ*SUB01          *261204*0800*^*00501*"
    "000000009*0*T*:~GS*FA*RECEIVER*SUB01*20261204*0800*9*X*005010X231A1~"
    "ST*999*0001*005010X231A1~AK1*HC*1*005010X222A1~AK9*A*1*1*1~SE*4*0001~GE*1*9~"
    "IEA*1*000000009~"
)


def _claim(number: str = "CLM-1", **details: Any) -> OutgoingClaim:
    found = ClaimDetails(
        patient=SAM,
        subscriber=SAM,
        billing_address=HOME,
        payer_name="Synthetic Plan",
        submitter_id="SUB01",
        submitter_name="Synthetic DME",
        **details,
    )
    line = OutgoingClaimLine(1, "E0601", 1, date(2026, 11, 1), date(2026, 11, 1), 90000)
    return OutgoingClaim(
        claim_number=number,
        payer_id="SYNPAYER",
        frequency="original",
        billing_name="Synthetic DME",
        billing_npi="1234567893",
        billing_tax_id="123456789",
        member_id="SYN000111",
        patient_reference="contact-1",
        lines=(line,),
        total_cents=90000,
        diagnoses=("G47.33",),
        details=found,
    )


def _house(box: FileMailbox, **more: Any) -> MailboxClearinghouse:
    values: dict[str, Any] = {
        "name": ESOLUTIONS,
        "mailbox": box,
        "submitter_id": "SUB01",
        "receiver_id": "RECEIVER",
        "now": lambda: NOW,
        **more,
    }
    return MailboxClearinghouse(**values)


def test_a_batch_is_put_in_the_send_folder_once() -> None:
    box = MemoryMailbox()
    house = _house(box)
    assert isinstance(house, ResponseFiles)
    assert isinstance(house, ClaimStatusChecker)
    receipt = house.submit(account="t", reference="batch-1", claims=[_claim()])
    assert receipt.accepted
    names = box.names(folder="inbound")
    assert len(names) == 1 and names[0].endswith(".x12")
    text = box.get(folder="inbound", name=names[0]).decode()
    assert "ST*837*" in text and "CLM*CLM-1*900" in text
    again = house.submit(account="t", reference="batch-1", claims=[_claim()])
    assert again is receipt
    assert len(box.names(folder="inbound")) == 1


def test_a_claim_without_details_is_not_put() -> None:
    box = MemoryMailbox()
    receipt = _house(box).submit(
        account="t", reference="b", claims=[replace(_claim(), details=None)]
    )
    assert not receipt.accepted
    assert box.names(folder="inbound") == []


def test_response_files_are_picked_up_and_left_unless_asked() -> None:
    box = MemoryMailbox()
    box.drop("outbound", "ack-1.999", FILE_999)
    box.drop("outbound", ".hidden", "x")
    house = _house(box)
    found = house.responses(account="t", after="")
    assert [f.name for f in found] == ["esolutions-ack-1.999"]
    assert found[0].content == FILE_999
    assert X12Translator().read(found[0].content).kind == "999"
    assert "ack-1.999" in box.names(folder="outbound")
    removing = _house(box, remove_after_pickup=True)
    assert len(removing.responses(account="t", after="")) == 1
    assert "ack-1.999" not in box.names(folder="outbound")


def test_status_requests_go_as_a_276_file() -> None:
    box = MemoryMailbox()
    request = ClaimStatusRequest(
        claim_number="CLM-1",
        payer_id="SYNPAYER",
        billing_name="Synthetic DME",
        billing_npi="1234567893",
        member_id="SYN000111",
        subscriber=SAM,
        total_cents=90000,
        service_from=date(2026, 11, 1),
        service_to=date(2026, 11, 1),
    )
    assert _house(box).request_status(account="t", requests=[request]) == []
    names = box.names(folder="inbound")
    assert len(names) == 1 and "-276-" in names[0]
    assert "ST*276*" in box.get(folder="inbound", name=names[0]).decode()


def test_without_its_details_the_mailbox_is_not_connected() -> None:
    house = _house(MemoryMailbox(), submitter_id="")
    assert not house.configured
    with pytest.raises(NotConnected):
        house.submit(account="t", reference="b", claims=[_claim()])
    sftp = SftpMailbox(host="sftp.example.test", username="u", host_key="")
    assert not sftp.configured
    with pytest.raises(NotConnected):
        sftp.names(folder="outbound")


def test_clinical_answers_go_out_on_the_837() -> None:
    claim = _claim(
        onset_date=date(2026, 10, 1),
        last_seen_date=date(2026, 10, 20),
        paperwork=(ClaimPaperwork("CT", "FX", "ATT123"), ClaimPaperwork("DB", "AA")),
    )
    text = X12Translator().write_claims(
        [claim],
        envelope=_house(MemoryMailbox())._envelope("x"),  # pyright: ignore[reportPrivateUsage]
    )
    assert "DTP*431*D8*20261001~" in text
    assert "DTP*304*D8*20261020~" in text
    assert "PWK*CT*FX***AC*ATT123~" in text
    assert "PWK*DB*AA~" in text


class StandInSftp:
    """What paramiko's SFTP client offers, in memory."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.closed = 0

    def listdir(self, path: str = ".") -> list[str]:
        return [name.split("/", 1)[1] for name in self.files if name.startswith(path + "/")]

    def putfo(self, fl: Any, remotepath: str) -> None:
        self.files[remotepath] = fl.read()

    def getfo(self, remotepath: str, fl: io.BytesIO) -> None:
        fl.write(self.files[remotepath])

    def remove(self, path: str) -> None:
        del self.files[path]

    def close(self) -> None:
        self.closed += 1


def test_the_sftp_mailbox_opens_a_session_per_call_and_keeps_to_its_folders() -> None:
    server = StandInSftp()
    sessions: list[int] = []

    def opener() -> tuple[Any, Any]:
        sessions.append(1)
        return server, server.close

    box = SftpMailbox(
        host="sftp.example.test",
        username="synthetic",
        password="not-a-real-password",
        host_key="SHA256:abc",
        open_client=opener,
    )
    assert box.configured
    box.put(folder="outbound", name="a.x12", content=b"ISA")
    assert box.names(folder="outbound") == ["a.x12"]
    assert box.get(folder="outbound", name="a.x12") == b"ISA"
    box.remove(folder="outbound", name="a.x12")
    assert box.names(folder="outbound") == []
    assert len(sessions) == 5 and server.closed == 5
    with pytest.raises(ValueError):
        box.put(folder="../etc", name="a", content=b"x")
    with pytest.raises(ValueError):
        box.put(folder="outbound", name="../a", content=b"x")


def test_host_key_fingerprint_matches_openssh() -> None:
    assert fingerprint(b"synthetic key").startswith("SHA256:")
    assert "=" not in fingerprint(b"synthetic key")
