"""What each portal route of the organization's people asks of the person (the tenant
permission catalog, D35). The patient's own routes are public and need a portal session."""

from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import (
    PORTAL_CHANGE,
    PORTAL_SEE,
    PORTAL_SETTINGS_CHANGE,
    Level,
)

SEE = needs(PORTAL_SEE, Level.READ)
CHANGE = needs(PORTAL_CHANGE, Level.WRITE)
SETTINGS = needs(PORTAL_SETTINGS_CHANGE, Level.WRITE)
