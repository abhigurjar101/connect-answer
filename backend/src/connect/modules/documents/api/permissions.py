"""What each document route asks of the person (the tenant permission catalog, D35)."""

from typing import Any

from connect.platform.auth.permissions import EXTENSION, needs
from connect.platform.security.catalog import (
    DOCUMENTS_CHANGE,
    DOCUMENTS_ORIGINALS_SEE,
    DOCUMENTS_SEE,
    DOCUMENTS_SEND,
    DOCUMENTS_SETTINGS_CHANGE,
    Level,
)

SEE = needs(DOCUMENTS_SEE, Level.READ)
CHANGE = needs(DOCUMENTS_CHANGE, Level.WRITE)
SEND = needs(DOCUMENTS_SEND, Level.WRITE)
SETTINGS = needs(DOCUMENTS_SETTINGS_CHANGE, Level.WRITE)
SEE_FILE: dict[str, Any] = {
    "dependencies": SEE["dependencies"],
    "openapi_extra": {
        EXTENSION: [
            {"code": DOCUMENTS_SEE, "level": "read"},
            {"code": DOCUMENTS_ORIGINALS_SEE, "level": "read"},
        ]
    },
}
"""A route that returns a version's bytes: `documents.see` always, and for a version from
before a redaction also `documents.originals.see`, which the use case checks."""
