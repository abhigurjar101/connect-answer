"""What each inventory route asks of the person (the tenant permission catalog, D35)."""

from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import (
    INVENTORY_ADJUST,
    INVENTORY_CHANGE,
    INVENTORY_SEE,
    INVENTORY_SETTINGS_CHANGE,
    Level,
)

SEE = needs(INVENTORY_SEE, Level.READ)
CHANGE = needs(INVENTORY_CHANGE, Level.WRITE)
ADJUST = needs(INVENTORY_ADJUST, Level.WRITE)
SETTINGS = needs(INVENTORY_SETTINGS_CHANGE, Level.WRITE)
