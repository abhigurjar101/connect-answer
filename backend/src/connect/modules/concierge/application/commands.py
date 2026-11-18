"""Commands accepted by concierge use cases."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ChatCommand:
    """`messages` are `(role, content)` pairs. `client_key` identifies the caller for limits."""

    messages: tuple[tuple[str, str], ...]
    client_key: str


@dataclass(frozen=True, slots=True)
class RequestVoiceCallCommand:
    """`consent` is the ticked box. `consent_version` names the wording the visitor saw."""

    name: str
    phone: str
    consent: bool
    consent_version: str
    website: str
    client_key: str


@dataclass(frozen=True, slots=True)
class SubmitLeadCommand:
    """`website` is a hidden form field that only bots fill in."""

    name: str
    email: str
    company: str
    message: str
    website: str
    client_key: str
