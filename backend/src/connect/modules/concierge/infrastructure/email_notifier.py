"""Email the team about leads and call requests through the email port."""

from uuid import UUID

from connect.integrations.ports import EmailSender
from connect.modules.concierge.application.ports import LeadSource
from connect.modules.concierge.domain.contact import LEAD_DELIVERY_UNAVAILABLE
from connect.modules.concierge.domain.errors import LeadDeliveryError
from connect.modules.concierge.domain.lead import CallDetails, Lead
from connect.modules.concierge.domain.slots import SLOT_MINUTES, Slot
from connect.platform.common.errors import IntegrationNotConfigured


def _one_line(value: str) -> str:
    """Subjects are headers. Collapse whitespace so a value cannot add one."""
    return " ".join(value.split())


def _body(intro: str, reference: UUID, rows: list[tuple[str, str]]) -> str:
    lines = [intro, ""]
    lines.extend(f"{label}: {value}" for label, value in rows if value)
    lines.extend(["", f"Reference: {reference}"])
    return "\n".join(lines)


class EmailLeadNotifier:
    def __init__(self, *, sender: EmailSender, to: str) -> None:
        self._sender = sender
        self._to = to

    def lead_received(self, *, reference: UUID, source: LeadSource, lead: Lead) -> None:
        company = f", {lead.company}" if lead.company else ""
        intro = (
            "Someone asked the website AI guide for a callback."
            if source == "chat"
            else "Someone sent the website contact form."
        )
        self._send(
            subject=_one_line(f"New website lead: {lead.name}{company}"),
            body=_body(
                intro,
                reference,
                [
                    ("Name", lead.name),
                    ("Email", lead.email),
                    ("Phone", lead.phone),
                    ("Company", lead.company),
                    ("Interested in", lead.interest),
                    ("Message", lead.message),
                ],
            ),
        )

    def call_requested(self, *, reference: UUID, slot: Slot, details: CallDetails) -> None:
        self._send(
            subject=_one_line(f"Call requested from the website: {slot.label}, {details.name}"),
            body=_body(
                f"The website AI guide took a request for a {SLOT_MINUTES}-minute call. "
                "Nothing is booked until you confirm it with them by email.",
                reference,
                [
                    ("Time", slot.label),
                    ("Name", details.name),
                    ("Email", details.email),
                    ("Phone", details.phone),
                    ("Company", details.company),
                    ("Topic", details.topic),
                ],
            ),
        )

    def voice_call_requested(self, *, reference: UUID, first_name: str, phone: str) -> None:
        self._send(
            subject=_one_line("Website voice call placed"),
            body=_body(
                "A visitor asked the AI assistant to call them, and the call was placed. "
                "They agreed to the call on the website.",
                reference,
                [("First name", first_name), ("Phone", phone)],
            ),
        )

    def _send(self, *, subject: str, body: str) -> None:
        if not self._to:
            raise LeadDeliveryError(LEAD_DELIVERY_UNAVAILABLE)
        try:
            self._sender.send(to=self._to, subject=subject, body=body)
        except (IntegrationNotConfigured, OSError) as exc:
            raise LeadDeliveryError(LEAD_DELIVERY_UNAVAILABLE) from exc
