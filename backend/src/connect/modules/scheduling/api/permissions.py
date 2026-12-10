"""What each scheduling route asks of the person (the tenant permission catalog, D35)."""

from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import (
    SCHEDULING_CHANGE,
    SCHEDULING_FIELD_WORK,
    SCHEDULING_ROUTES_CHANGE,
    SCHEDULING_SEE,
    SCHEDULING_SETTINGS_CHANGE,
    Level,
)

SEE = needs(SCHEDULING_SEE, Level.READ)
CHANGE = needs(SCHEDULING_CHANGE, Level.WRITE)
SETTINGS = needs(SCHEDULING_SETTINGS_CHANGE, Level.WRITE)
ROUTES = needs(SCHEDULING_ROUTES_CHANGE, Level.WRITE)
FIELD = needs(SCHEDULING_FIELD_WORK, Level.WRITE)
