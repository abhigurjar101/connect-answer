"""What each resupply route asks of the person (the tenant permission catalog, D35)."""

from typing import Any

from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import (
    MESSAGING_SEND,
    RESUPPLY_CHANGE,
    RESUPPLY_SEE,
    RESUPPLY_SETTINGS_CHANGE,
    Level,
)

SEE = needs(RESUPPLY_SEE, Level.READ)
CHANGE = needs(RESUPPLY_CHANGE, Level.WRITE)
SETTINGS = needs(RESUPPLY_SETTINGS_CHANGE, Level.WRITE)

_SEND = needs(MESSAGING_SEND, Level.WRITE)
BROADCAST: dict[str, Any] = {
    "dependencies": [*CHANGE["dependencies"], *_SEND["dependencies"]],
    "openapi_extra": _SEND["openapi_extra"],
}
"""Writing a broadcast to an audience: resupply's change and messaging's send. A second
person approves the broadcast in messaging before anything goes."""
