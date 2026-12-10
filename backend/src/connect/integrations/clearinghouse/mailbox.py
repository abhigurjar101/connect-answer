"""Claims through a clearinghouse's file mailbox: ABILITY ESolutions, or any clearinghouse
that takes batch X12 files over SFTP.

`MailboxClearinghouse` implements `Clearinghouse`, `ResponseFiles` and `ClaimStatusChecker`
over a `FileMailbox`:

- a batch of claims becomes one 837P or 837I file per claim form (written by the in-house
  X12 translator) put in the send folder, named by its reference, so the same batch sent
  again replaces the same file;
- a status request becomes one 276 file in the same folder; the 277 answers come back as
  response files;
- every file waiting in the pick-up folder (999, 277CA, 277, 835) is handed to billing,
  which keeps and reads each name once. Files are left where they are unless the
  connection says to remove them once picked up.

Where it is a mailbox, `SftpMailbox` (`connect.integrations.clearinghouse.sftp`) is the
real one and `MemoryMailbox` (`connect.integrations.clearinghouse.fake_mailbox`) the local
fake. Not confirmed from public pages (needs the owner's clearinghouse account): the folder
names, the receiver id and the file naming the clearinghouse expects. All are settings.
Patient data is never logged; only file names, kinds and counts.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

import structlog

from connect.integrations.ports import (
    ClaimAcknowledgement,
    ClaimBatchReceipt,
    ClaimStatusAnswer,
    ClaimStatusRequest,
    EdiEnvelope,
    EdiFile,
    EdiTranslator,
    EdiUsage,
    FileMailbox,
    NotConnected,
    OutgoingClaim,
    Remittance,
)
from connect.integrations.x12 import X12Translator

_log = structlog.get_logger()

ESOLUTIONS = "esolutions"
SFTP = "sftp"
_SAFE = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.")


def control_number(reference: str) -> int:
    """1 to 999,999,999 from a reference: the same reference, the same number."""
    digest = hashlib.sha256(reference.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % 999_999_999 + 1


def file_name(prefix: str, reference: str, kind: str) -> str:
    """A file name the same for the same reference: no path, no spaces."""
    tag = hashlib.sha256(reference.encode("utf-8")).hexdigest()[:16]
    clean = "".join(ch for ch in prefix if ch in _SAFE)[:20] or "claims"
    return f"{clean}-{kind}-{tag}.x12"


class MailboxClearinghouse:
    """A clearinghouse reached through its file mailbox."""

    def __init__(
        self,
        *,
        name: str,
        mailbox: FileMailbox,
        submitter_id: str,
        receiver_id: str,
        receiver_name: str = "",
        receiver_qualifier: str = "ZZ",
        sender_qualifier: str = "ZZ",
        usage: EdiUsage = "test",
        send_folder: str = "inbound",
        pickup_folder: str = "outbound",
        file_prefix: str = "",
        remove_after_pickup: bool = False,
        translator: EdiTranslator | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.name = name
        self._mailbox = mailbox
        self._submitter = submitter_id.strip()
        self._receiver = receiver_id.strip()
        self._receiver_name = receiver_name.strip()
        self._receiver_qualifier = receiver_qualifier.strip() or "ZZ"
        self._sender_qualifier = sender_qualifier.strip() or "ZZ"
        self._usage: EdiUsage = usage
        self._send = send_folder.strip() or "inbound"
        self._pickup = pickup_folder.strip() or "outbound"
        self._prefix = file_prefix.strip() or self._submitter or name
        self._remove = remove_after_pickup
        self._translator: EdiTranslator = translator or X12Translator()
        self._now = now
        self._receipts: dict[str, ClaimBatchReceipt] = {}

    @property
    def configured(self) -> bool:
        return bool(self._mailbox.configured and self._submitter and self._receiver)

    def _require(self) -> None:
        if not self.configured:
            raise NotConnected(f"the {self.name} mailbox is not set up yet")

    def _envelope(self, reference: str) -> EdiEnvelope:
        return EdiEnvelope(
            sender_id=self._submitter,
            receiver_id=self._receiver,
            control_number=control_number(reference),
            created_at=self._now(),
            usage=self._usage,
            sender_qualifier=self._sender_qualifier,
            receiver_qualifier=self._receiver_qualifier,
            receiver_name=self._receiver_name,
        )

    def submit(
        self, *, account: str, reference: str, claims: Sequence[OutgoingClaim]
    ) -> ClaimBatchReceipt:
        """One 837 file per claim form. The same reference gives back the same receipt."""
        known = self._receipts.get(reference)
        if known is not None:
            return known
        self._require()
        missing = [claim.claim_number for claim in claims if claim.details is None]
        if missing:
            return ClaimBatchReceipt(
                reference=reference,
                accepted=False,
                message=f"Not sent: the details of {', '.join(missing)} are missing"[:300],
            )
        forms = sorted({claim.details.form for claim in claims if claim.details is not None})
        written: list[tuple[str, str]] = []
        refused: list[str] = []
        for form in forms:
            group = [c for c in claims if c.details is not None and c.details.form == form]
            key = f"{reference}:{form}"
            try:
                text = self._translator.write_claims(group, envelope=self._envelope(key))
            except ValueError as exc:
                refused.append(str(exc))
                continue
            written.append((file_name(self._prefix, key, "837"), text))
        if refused:
            return ClaimBatchReceipt(
                reference=reference, accepted=False, message="; ".join(refused)[:300]
            )
        for name, text in written:
            self._mailbox.put(folder=self._send, name=name, content=text.encode("utf-8"))
        _log.info("mailbox.claims_put", house=self.name, files=len(written), claims=len(claims))
        receipt = ClaimBatchReceipt(
            reference=reference,
            accepted=True,
            sent_file="\n".join(text for _name, text in written),
        )
        self._receipts[reference] = receipt
        return receipt

    def acknowledgements(self, *, account: str) -> Sequence[ClaimAcknowledgement]:
        """Read through `responses` (999 and 277CA files) instead."""
        return []

    def remittances(self, *, account: str, after: str) -> Sequence[Remittance]:
        """Read through `responses` (835 files) instead."""
        return []

    def responses(self, *, account: str, after: str) -> Sequence[EdiFile]:
        """Every file waiting in the pick-up folder. Billing keeps each name once, so a
        file left in the mailbox is not read twice; `after` is not needed."""
        self._require()
        found: list[EdiFile] = []
        for remote in sorted(self._mailbox.names(folder=self._pickup)):
            if not remote or remote.startswith("."):
                continue
            content = self._mailbox.get(folder=self._pickup, name=remote)
            found.append(
                EdiFile(
                    name=f"{self.name}-{remote}"[:120],
                    content=content.decode("utf-8", errors="replace"),
                    received_at=self._now(),
                )
            )
            if self._remove:
                self._mailbox.remove(folder=self._pickup, name=remote)
        _log.info("mailbox.files_picked_up", house=self.name, files=len(found))
        return found

    def request_status(
        self, *, account: str, requests: Sequence[ClaimStatusRequest]
    ) -> Sequence[ClaimStatusAnswer]:
        """One 276 file; the 277 answers come back later as response files."""
        if not requests:
            return []
        self._require()
        reference = "276:" + ",".join(sorted(request.claim_number for request in requests))
        reference += ":" + self._now().strftime("%Y%m%d%H%M")
        text = self._translator.write_status_requests(requests, envelope=self._envelope(reference))
        self._mailbox.put(
            folder=self._send,
            name=file_name(self._prefix, reference, "276"),
            content=text.encode("utf-8"),
        )
        _log.info("mailbox.status_put", house=self.name, requests=len(requests))
        return []
