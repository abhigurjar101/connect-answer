"""Remove PHI and secrets from structured log events."""

from collections.abc import Mapping

SENSITIVE_KEYS = frozenset(
    {
        "ssn",
        "social_security_number",
        "dob",
        "date_of_birth",
        "diagnosis",
        "mrn",
        "phone",
        "email",
        "address",
        "password",
        "secret",
        "token",
        "authorization",
        "payload",
    }
)


def redact(value: object) -> object:
    if isinstance(value, Mapping):
        redacted: dict[object, object] = {}
        for key, item in value.items():
            if isinstance(key, str) and key.lower() in SENSITIVE_KEYS:
                redacted[key] = "[redacted]"
            else:
                redacted[key] = redact(item)
        return redacted
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact(item) for item in value)
    return value
