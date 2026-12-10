"""Local stand-ins for the text provider's webhooks and its phone-number lookup.

Nothing here calls outside. `LocalWebhooks` checks a webhook the way the provider signs
one (`twilio_signature`), with a made-up secret that only a developer's machine uses, so a
test or a developer can post a signed inbound text or delivery report by hand.
`FakePhoneLookup` answers from the number's last digit, so every kind of line can be shown.
"""

from __future__ import annotations

from collections.abc import Mapping

from connect.integrations.messaging.twilio import TwilioWebhooks, twilio_signature
from connect.integrations.ports import PhoneLine, PhoneLineType

LOCAL_SECRET = "local-webhook-secret-not-for-real-use"
"""Made up; a developer's machine only."""


class LocalWebhooks(TwilioWebhooks):
    """The provider's webhooks with a made-up secret, for tests and a developer's
    machine: `sign` makes the signature the provider would."""

    def __init__(self, secret: str = LOCAL_SECRET) -> None:
        super().__init__(secret)
        self._secret = secret

    def sign(self, url: str, params: Mapping[str, str]) -> str:
        return twilio_signature(self._secret, url, params)


_KINDS: dict[str, tuple[PhoneLineType, str]] = {
    **{d: ("mobile", "Example Wireless") for d in "01234"},
    **{d: ("landline", "Example Telephone") for d in "567"},
    "8": ("voip", "Example Internet Phone"),
    "9": ("unknown", ""),
}


class FakePhoneLookup:
    """Implements `PhoneLookup`. A number ending 0 to 4 is a mobile, 5 to 7 a landline, 8
    an internet number and 9 unknown. Fewer than ten digits is not a valid number."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def lookup(self, number: str) -> PhoneLine:
        digits = "".join(c for c in number if c.isdigit())
        if len(digits) == 11 and digits.startswith("1"):
            digits = digits[1:]
        self.asked.append(digits)
        if len(digits) != 10:
            return PhoneLine(number=number.strip()[:20], valid=False)
        kind, carrier = _KINDS[digits[-1]]
        return PhoneLine(number=f"+1{digits}", valid=True, line_type=kind, carrier=carrier)
