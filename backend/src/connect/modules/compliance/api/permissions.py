"""What each compliance route asks of the person (the tenant permission catalog, D35)."""

from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import (
    COMPLIANCE_CHANGE,
    COMPLIANCE_SEE,
    COMPLIANCE_SETTINGS_CHANGE,
    Level,
)

SEE = needs(COMPLIANCE_SEE, Level.READ)
CHANGE = needs(COMPLIANCE_CHANGE, Level.WRITE)
SETTINGS = needs(COMPLIANCE_SETTINGS_CHANGE, Level.WRITE)
